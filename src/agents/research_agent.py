import logging
import re
import time
from functools import partial

from src.agents.web_reader import read_pages
from src.graph.state import DueDiligenceState
from src.utils.config import get_settings
from src.utils.data_fetchers import get_financials_from_edgar, resolve_company
from src.utils.deadline import call_with_limit, remaining, report_deadline
from src.utils.web_search import search

logger = logging.getLogger(__name__)


# Asking for "risks and challenges" finds essays; events are in the news.
EVENTS = "lawsuit investigation recall job cuts"

_SEVERITIES = ("CRITICAL", "HIGH", "MEDIUM", "LOW")


def _build_queries(company: str, identified_risks: list) -> list:
    """
    The two web searches of this pass.

    On the first pass there is nothing to target yet, so they are general. On a
    second pass (risk_agent routed back with high risk) they are about the two worst
    risks just found, or it would only get the same pages back.
    """
    worst = sorted(
        (r for r in identified_risks if r.get("category")),
        key=lambda r: _SEVERITIES.index(r.get("severity", "MEDIUM")),
    )
    categories = list(dict.fromkeys(r["category"] for r in worst))[:2]
    if categories:
        topics = [re.sub(r"\W*\brisks?$", "", c, flags=re.I) for c in categories]
        return [f"{company} {topic} risk recent developments" for topic in topics]
    return [f"{company} latest news earnings", f"{company} {EVENTS}"]


def _all_risks(state: DueDiligenceState) -> list[dict]:
    from_web = [fact for fact in state.get("web_facts") or [] if fact["risk"]]
    return list(state.get("identified_risks") or []) + from_web


def _web_pages(company: str, state: DueDiligenceState) -> tuple[list[dict], int]:
    """Earlier pages plus this pass's new ones, numbered, and the searches made. Never
    raises: without a key, credits or an answer the report goes on without them."""
    pages = list(state.get("web_search_results") or [])
    settings = get_settings()
    left = settings.web_searches_per_report - state.get("web_searches", 0)
    asked = 0
    if not settings.tavily_api_key:
        logger.info("Tavily API key not set — skipping web search")
        return pages, asked
    for query in _build_queries(company, _all_risks(state))[: max(left, 0)]:
        asked += 1
        try:
            limit = min(settings.web_search_timeout_s, remaining())
            found = call_with_limit(partial(search, query, company), limit)
        except Exception as e:
            # The type only: the message could repeat the request and its key. The next
            # search would most likely fail the same way.
            logger.warning(f"Web search failed ({type(e).__name__}), going on without it")
            break
        known = {page["url"] for page in pages}
        for page in found:
            if page["url"] not in known:
                new = {"n": len(pages) + 1, "pass": state.get("iterations", 0) + 1}
                pages.append({**page, **new})
    logger.info(f"Web search: {asked} searches, {len(pages)} pages for {company}")
    return pages, asked


def research_agent(state: DueDiligenceState) -> dict:
    """
    Agent 1: Web Research + Financial Metrics.

    Fetches financial metrics from SEC EDGAR (XBRL company facts) via
    get_financials_from_edgar. Web search is optional: without a key or credits the
    report is written from the filing alone.
    """
    provided_ticker = state.get("company_ticker", "")
    if provided_ticker is None:
        raise ValueError("Ticker must not be None")

    # Fail closed: resolve_company refuses rather than guess, and rejects a
    # ticker that belongs to a different issuer than the name. From here on the
    # company is the SEC's registered title, not the caller's text: every later
    # prompt, Chroma label and lookup sees "Apple Inc.", never whatever else was
    # typed around the name.
    cik, company, ticker = resolve_company(state["company_name"], provided_ticker)

    logger.info(f"Research agent running for {company} (ticker: {ticker}, CIK: {cik})")

    before = len(state.get("web_search_results") or [])
    facts = list(state.get("web_facts") or [])
    started = time.monotonic()
    with report_deadline(min(remaining(), get_settings().web_pass_s)):
        pages, asked = _web_pages(company, state)
        facts += read_pages(company, pages[before:], known=facts)
    second_pass = state.get("iterations", 0) > 0
    logger.info(
        f"Web part of pass {2 if second_pass else 1}: {time.monotonic() - started:.1f}s, "
        f"{len(facts)} facts, {remaining():.0f}s left for {company}"
    )

    # --- EDGAR financial metrics (no API key needed; a second pass has them already) ---
    # This dict is authoritative — synthesis_agent overwrites the LLM's
    # key_metrics with it rather than trusting a free model to re-extract
    # numbers from prose (see synthesis_agent.py).
    if second_pass:
        financial_metrics = state.get("financial_metrics") or {}
    else:
        financial_metrics = get_financials_from_edgar(cik)
    if financial_metrics:
        logger.info(f"EDGAR metrics for {ticker} (CIK {cik}): {financial_metrics}")
    else:
        logger.warning(f"No EDGAR financial metrics returned for CIK {cik}")

    return {
        "web_search_results": pages,
        "web_facts": facts,
        "web_searches": asked,
        "financial_metrics": financial_metrics,
        "company_name": company,
        "iterations": 1,
    }
