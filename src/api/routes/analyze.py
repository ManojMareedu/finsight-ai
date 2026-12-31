import asyncio
import base64
import collections
import logging
import os
import secrets
import threading
import time
from datetime import datetime, timedelta, timezone
from typing import Any

from fastapi import APIRouter, Depends, Header, HTTPException, Request

from src.graph.workflow import build_workflow
from src.models.schemas import AnalyzeRequest, AnalyzeResponse
from src.utils import report_store
from src.utils.config import get_settings
from src.utils.data_fetchers import (
    CompanyLookupUnavailableError,
    CompanyNotResolvedError,
    changed_10k_since,
    get_latest_10k_date,
    resolve_company,
)
from src.utils.deadline import report_deadline
from src.utils.llm_client import AllModelsFailedError
from src.utils.pdf_generator import generate_pdf

logger = logging.getLogger(__name__)
router = APIRouter()

# Build once at startup - not per request
workflow = build_workflow()

# --- Auth ---------------------------------------------------------------
_API_KEY = os.getenv("FINSIGHT_API_KEY", "")
if not _API_KEY:
    # Fail-open is deliberate: the deployed HF Space exposes only the Streamlit
    # UI (port 7860), so this API is container-internal there and in local dev.
    # Set FINSIGHT_API_KEY to require it once this is exposed directly.
    logger.warning("FINSIGHT_API_KEY not set — /analyze auth is DISABLED (fail-open)")


def _verify_api_key(x_api_key: str = Header(default="")) -> None:
    # Compare as bytes: compare_digest raises TypeError on non-ASCII str,
    # which would surface as a 500 instead of a 401.
    if _API_KEY and not secrets.compare_digest(x_api_key.encode(), _API_KEY.encode()):
        raise HTTPException(status_code=401, detail="Invalid or missing API key")


# --- Rate limiting --------------------------------------------------------
# A per-IP fixed window in a plain dict: single-process, resets on restart, and
# one bucket per replica if this is ever scaled out. That ceiling is fine for a
# single container; a shared store or a gateway-level limiter is the answer if
# it is ever hit.
_RATE_LIMIT = 10
_RATE_WINDOW_SECONDS = 60.0
_MAX_TRACKED_IPS = 10_000
_request_times: dict[str, list[float]] = collections.defaultdict(list)


# The public Streamlit UI calls this API from inside the container, so every
# visitor arrives from loopback. The UI forwards an opaque per-visitor key in
# this header; it is honoured only from a loopback peer, so a direct caller
# cannot pick its own bucket.
_VISITOR_HEADER = "x-finsight-visitor"
_LOOPBACK = {"127.0.0.1", "::1", "localhost"}


def _rate_key(request: Request) -> str:
    peer = request.client.host if request.client else "unknown"
    visitor = request.headers.get(_VISITOR_HEADER, "")[:64]
    return f"ui:{visitor}" if peer in _LOOPBACK and visitor else peer


def _check_rate_limit(request: Request) -> None:
    # F-7: behind a reverse proxy, request.client.host is the proxy's address,
    # not the caller's — every caller shares one bucket unless the proxy is
    # configured to forward the real client IP (e.g. via X-Forwarded-For) and
    # something upstream of this trusts/parses that header. Not done here:
    # trusting a client-supplied header without a trusted-proxy allowlist is
    # its own vulnerability, and this deployment has no proxy in front of it.
    ip = _rate_key(request)
    now = time.monotonic()
    if len(_request_times) > _MAX_TRACKED_IPS:
        # An O(n) sweep, but only once the dict passes the cap. Without it
        # every IP ever seen keeps a key forever.
        for stale in [
            k for k, v in _request_times.items() if not v or now - v[-1] >= _RATE_WINDOW_SECONDS
        ]:
            del _request_times[stale]
        if len(_request_times) > _MAX_TRACKED_IPS:
            # Still over cap: a burst of distinct live IPs sweeps nothing
            # (none are stale yet), so the cap above is a trigger, not a
            # bound. Evict the least-recently-seen IPs to make it a real one
            # — worst case a busy IP gets a fresh window early, which is a
            # far cheaper failure than an unbounded dict.
            by_age = sorted(_request_times.items(), key=lambda kv: kv[1][-1])
            for stale_ip, _ in by_age[: len(_request_times) - _MAX_TRACKED_IPS]:
                del _request_times[stale_ip]
    hits = [t for t in _request_times[ip] if now - t < _RATE_WINDOW_SECONDS]
    if len(hits) >= _RATE_LIMIT:
        retry_after = int(_RATE_WINDOW_SECONDS - (now - hits[0])) + 1
        raise HTTPException(
            status_code=429,
            detail="Rate limit exceeded",
            headers={"Retry-After": str(retry_after)},
        )
    hits.append(now)
    _request_times[ip] = hits


# --- Per-company response cache --------------------------------------------
# A plain dict per process, backed by one file per company on disk
# (src/utils/report_store.py) so a restart does not throw finished reports away.
#
# TTL is not wall-clock: a 10-K is filed annually, so a clock-based expiry is
# either wrong (too short, recomputes an unchanged report) or wrong the other
# way (too long, serves a stale one after a new filing). Instead the cache is
# keyed on the filing date synthesis_agent already stamps onto report_date,
# and a cache hit re-checks that date against EDGAR (no LLM call) before
# serving.
#
# Entries are keyed by the resolved CIK, never by what the caller typed, so one
# company's report cannot be served under another's name.
_MAX_CACHE_ENTRIES = 500
_report_cache: dict[str, tuple[str, dict]] = {}

# Degraded reports are held briefly and never saved. Long enough that repeated
# requests for a company without a 10-K do not use up everyone's daily runs, short
# enough that a report spoiled by an outage gets a new try.
_DEGRADED_TTL_S = 600.0
_degraded_reports: dict[str, tuple[float, dict]] = {}
_now = time.monotonic


def _cached_report(cik: str) -> dict | None:
    held_at, held = _degraded_reports.get(cik, (0.0, None))
    if held and _now() - held_at < _DEGRADED_TTL_S:
        return held
    cached = _report_cache.get(cik)
    if cached is None:
        saved = report_store.load(cik)
        if saved is None:
            return None
        cached = (saved.get("report_date", ""), saved)
    cached_date, report = cached
    try:
        latest_date = get_latest_10k_date(cik)
    except Exception as e:
        logger.warning(f"Cache freshness check failed for CIK {cik}, recomputing: {e}")
        return None
    if latest_date and latest_date != cached_date:
        logger.info(f"New 10-K filed for CIK {cik} ({cached_date} -> {latest_date}), cache stale")
        _report_cache.pop(cik, None)
        return None
    # A report without its date is of unknown age: any change counts.
    if changed_10k_since(cik, report.get("generated_on", "")):
        logger.info(f"The 10-K of CIK {cik} was changed since the report, writing it again")
        _report_cache.pop(cik, None)
        return None
    if report.get("web_facts"):
        # News ages faster than a filing.
        oldest = datetime.now(timezone.utc).date() - timedelta(days=get_settings().web_report_days)
        if report.get("generated_on", "") < oldest.isoformat():
            logger.info(f"Report for CIK {cik} rests on old web pages, writing it again")
            _report_cache.pop(cik, None)
            return None
    _report_cache[cik] = cached
    return report


def _store_report(cik: str, report: dict) -> None:
    if report.get("degraded"):
        _degraded_reports[cik] = (_now(), report)
        return
    _degraded_reports.pop(cik, None)
    report_store.save(cik, report)
    if len(_report_cache) >= _MAX_CACHE_ENTRIES:
        _report_cache.pop(next(iter(_report_cache)))  # evict oldest inserted
    _report_cache[cik] = (report.get("report_date", ""), report)


# --- Daily budget -------------------------------------------------------------
# Per-visitor limits do not protect the shared provider quota (OpenRouter free
# tier: 1,000 requests/day for the whole Space): a visitor can rotate sessions,
# and many visitors add up. Cap uncached pipeline runs per UTC day; cache hits
# cost no LLM call and stay free. Same single-process ceiling as the limiter.
class DailyBudgetExceeded(Exception):
    pass


_budget_lock = threading.Lock()
_budget: dict[str, Any] = {"day": "", "runs": 0}


def _spend_daily_budget() -> None:
    today = time.strftime("%Y-%m-%d", time.gmtime())
    with _budget_lock:
        if _budget["day"] != today:
            _budget.update(day=today, runs=0)
        if _budget["runs"] >= get_settings().max_analyses_per_day:
            raise DailyBudgetExceeded(
                "Daily analysis budget reached; cached reports are still served. "
                "Try again after 00:00 UTC."
            )
        _budget["runs"] += 1


def _refund_daily_budget() -> None:
    """Give back a run no model answered: an outage must not use up the day."""
    with _budget_lock:
        _budget["runs"] = max(_budget["runs"] - 1, 0)


def _run_pipeline(company: str, ticker: str):
    """Resolve + cache check + workflow.invoke, all inside one deadline. Runs on a
    worker thread — see asyncio.to_thread calls below — so it must not touch the
    event loop."""
    with report_deadline(get_settings().report_deadline_s):
        return _resolve_and_run(company, ticker)


def _resolve_and_run(company: str, ticker: str):
    # Resolve first: a name that is refused here has cost no model call, so it
    # must not use up a run everyone shares (the per-visitor limit still counts it).
    cik, company, ticker = resolve_company(company, ticker)
    cached = _cached_report(cik)
    if cached is not None:
        logger.info(f"Cache hit for {company} — skipping workflow")
        return cached
    _spend_daily_budget()

    state = {
        "company_name": company,
        "company_ticker": ticker,
        "iterations": 0,
        "research_complete": False,
        "error_messages": [],
        "web_search_results": [],
        "financial_metrics": {},
        "filing_chunks": [],
        "retrieved_context": [],
        "identified_risks": [],
        "risk_score": 0.0,
        "degraded": False,
        "final_report": None,
    }
    try:
        result = workflow.invoke(state)
    except AllModelsFailedError:
        _refund_daily_budget()
        raise
    report = result.get("final_report")
    if report:
        _store_report(cik, report)
    return report


# Extra seconds after report_deadline_s before a run is given up on from outside.
# The deadline stops model calls and retries; this stops anything else that hangs.
GRACE_S = 10.0


class ReportTimeoutError(Exception):
    pass


async def _run_within_limit(company: str, ticker: str):
    """_run_pipeline, or ReportTimeoutError: always over before the page gives up.
    The worker thread cannot be killed; if it finishes late its report is cached."""
    limit = get_settings().report_deadline_s + GRACE_S
    try:
        return await asyncio.wait_for(
            asyncio.to_thread(_run_pipeline, company, ticker), timeout=limit
        )
    except asyncio.TimeoutError:
        raise ReportTimeoutError(
            "The report took too long and was stopped. Please try again in a few minutes."
        ) from None


# --- Background jobs --------------------------------------------------------
# An in-process dict: lost on restart, per-replica, invisible across workers.
# start.sh runs a single uvicorn worker, so none of that is a regression today
# (see main._check_single_worker, which turns a drift off that loud). A shared
# queue is what this needs to survive a restart or run with more than one
# worker.
#
# Trust model (T2-2): there are no user accounts, so a job id can't be scoped
# to "the caller that created it" any more precisely than to "whoever holds
# the one shared API key" — binding to the key would add a check, not a
# boundary. So: when FINSIGHT_API_KEY is set, only key holders can submit or
# poll at all; when it isn't (the fail-open HF deployment), the id itself —
# 256 bits from secrets.token_urlsafe, not a guessable uuid1 or counter — is
# the entire capability, same as a bearer token.
_MAX_JOBS = 1000
_JOB_TTL_SECONDS = 3600.0
_jobs: dict[str, dict] = {}


def _sweep_jobs(now: float) -> None:
    if len(_jobs) <= _MAX_JOBS:
        return
    for job_id, job in list(_jobs.items()):
        if now - job["created"] >= _JOB_TTL_SECONDS:
            del _jobs[job_id]


async def _run_job(job_id: str, company: str, ticker: str) -> None:
    try:
        report = await _run_within_limit(company, ticker)
        if not report:
            _jobs[job_id]["status"] = "error"
            _jobs[job_id]["error"] = "Workflow completed but no report was generated."
        else:
            _jobs[job_id]["status"] = "done"
            _jobs[job_id]["report"] = report
    except (CompanyNotResolvedError, CompanyLookupUnavailableError, DailyBudgetExceeded) as e:
        _jobs[job_id]["status"] = "error"
        _jobs[job_id]["error"] = str(e)
    except Exception as e:
        logger.error(f"Job {job_id} failed for {company}: {e}", exc_info=True)
        _jobs[job_id]["status"] = "error"
        _jobs[job_id]["error"] = f"Workflow error: {e}"


@router.post(
    "/analyze",
    response_model=AnalyzeResponse,
    dependencies=[Depends(_verify_api_key), Depends(_check_rate_limit)],
)
async def analyze(request: AnalyzeRequest):
    """
    Run the full multi-agent due diligence pipeline for a company.
    Set include_pdf=true to receive a base64-encoded PDF in the response.

    This blocks until the pipeline finishes (at most about 160s) — same contract as
    before. The blocking work now runs in a worker thread (asyncio.to_thread)
    so it no longer holds up the event loop for other requests; a client that
    can't wait that long should use POST /analyze/jobs instead.
    """
    start = time.time()
    company = request.company_name.strip()

    if not company:
        raise HTTPException(status_code=422, detail="company_name cannot be empty")

    logger.info(f"Starting analysis for: {company}")

    ticker = request.company_ticker or ""
    saved_from: str | None = None
    same_company = True
    try:
        report = await _run_within_limit(company, ticker)
    except (AllModelsFailedError, ReportTimeoutError) as e:
        logger.error(f"No live report for {company}: {e}")
        cik = resolve_company(company, ticker).cik
        report = report_store.sample_for(cik)
        if report is None:
            timed_out = isinstance(e, ReportTimeoutError)
            raise HTTPException(
                status_code=504 if timed_out else 503,
                detail=(
                    str(e)
                    if timed_out
                    else "None of the free models could write a report just now. "
                    "Please try again in a few minutes."
                ),
                headers={"Retry-After": "300"},
            )
        saved_from = report.get("generated_on", "")
        same_company = report["company_name"] == resolve_company(company, ticker).title
    except CompanyNotResolvedError as e:
        logger.warning(f"Company resolution failed for {company}: {e}")
        raise HTTPException(status_code=422, detail=str(e))
    except CompanyLookupUnavailableError as e:
        logger.error(f"Company lookup unavailable: {e.__cause__}")
        raise HTTPException(status_code=503, detail=str(e), headers={"Retry-After": "60"})
    except DailyBudgetExceeded as e:
        raise HTTPException(status_code=429, detail=str(e), headers={"Retry-After": "3600"})
    except Exception as e:
        logger.error(f"Workflow failed for {company}: {e}", exc_info=True)
        raise HTTPException(status_code=500, detail=f"Workflow error: {str(e)}")

    if not report:
        raise HTTPException(
            status_code=500,
            detail="Workflow completed but no report was generated. "
            "Check that your OPENROUTER_API_KEY is set and the model name is valid.",
        )

    # Generate PDF only if requested
    pdf_b64 = None
    if request.include_pdf:
        try:
            from src.models.schemas import DueDiligenceReport

            report_obj = DueDiligenceReport(**report)
            pdf_bytes = generate_pdf(report_obj, saved_from=saved_from)
            pdf_b64 = base64.b64encode(pdf_bytes).decode("utf-8")
            logger.info(f"PDF generated for {company}: {len(pdf_bytes):,} bytes")
        except Exception as e:
            # PDF failure should not kill the whole response
            logger.warning(f"PDF generation failed for {company}: {e}")

    return AnalyzeResponse(
        company=report.get("company_name") or company,
        report=report,
        pdf_base64=pdf_b64,
        saved_sample_from=saved_from,
        sample_is_same_company=same_company,
        processing_time_seconds=round(time.time() - start, 2),
    )


@router.post(
    "/analyze/jobs",
    dependencies=[Depends(_verify_api_key), Depends(_check_rate_limit)],
)
async def submit_analyze_job(request: AnalyzeRequest):
    """Submit a pipeline run and return immediately with a job id — for a
    client that can't hold a connection open for the 45-135s /analyze can
    take. Poll GET /analyze/jobs/{job_id} for the result."""
    company = request.company_name.strip()
    if not company:
        raise HTTPException(status_code=422, detail="company_name cannot be empty")

    now = time.time()
    _sweep_jobs(now)
    if len(_jobs) >= _MAX_JOBS:
        # A real bound, not just a sweep trigger: the sweep above only clears
        # jobs past the TTL, so a burst of live jobs would otherwise grow
        # this dict without limit. Shed load instead.
        raise HTTPException(
            status_code=503,
            detail="Too many jobs in flight, try again shortly",
            headers={"Retry-After": "30"},
        )
    job_id = secrets.token_urlsafe(32)
    _jobs[job_id] = {"status": "pending", "created": now, "company": company}
    asyncio.create_task(_run_job(job_id, company, request.company_ticker or ""))
    return {"job_id": job_id, "status": "pending"}


@router.get("/analyze/jobs/{job_id}", dependencies=[Depends(_verify_api_key)])
def get_analyze_job(job_id: str):
    job = _jobs.get(job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="Unknown or expired job id")
    body = {"job_id": job_id, "status": job["status"]}
    if "report" in job:
        body["report"] = job["report"]
    if "error" in job:
        body["error"] = job["error"]
    return body
