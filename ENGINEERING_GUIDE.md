# Engineering Guide

Engineering guide for this repository. Read this
first. It defines what the project is, how it is built, the engineering standards
we hold code to, and the Definition of Done every change must meet before it is
considered complete.

> The management system for this repo is three files:
> - **ENGINEERING_GUIDE.md** (this file) — standing rules, architecture, commands, DoD.
> - **TODO.md** — the prioritized backlog. Source of truth for "what's next".
> - **WORKLOG.md** — append-only journal of what was done, when, and why.
>
> Keep all three current. When you finish a unit of work: update TODO.md (check
> items off / add follow-ups) and append a WORKLOG.md entry.

---

## 1. What this project is

**FinSight AI** — a multi-agent financial due-diligence platform. A user enters a
US public company name; a LangGraph-orchestrated pipeline of four agents retrieves
SEC EDGAR filings and financials, assesses risk, and synthesizes a structured
`DueDiligenceReport` (executive summary, financial snapshot, risk factors,
investment signal, confidence score) returned as JSON via FastAPI or a PDF via the
Streamlit UI.

- **Language/runtime:** Python 3.11
- **Deploy target:** single Docker container (FastAPI :8000 + Streamlit :7860) on
  HuggingFace Spaces.
- **Cost model:** free-tier everything (EDGAR, OpenRouter free models, local
  embeddings, Langfuse free tier).

## 2. Architecture (ground truth — verified against source)

```
POST /analyze  ──►  LangGraph workflow (src/graph/workflow.py)
                     research ──► filing ──► risk ──┬─(score>=0.7 & web pages & searches left & 100 s left)─► research ─► risk (once)
                                                    └─(else)────────────────► synthesis ──► END
```

- **research_agent** (`src/agents/research_agent.py`) — optional Tavily web search
  (`src/utils/web_search.py`: basic, 2 per pass, 4 per report, cached for a day) read by
  `src/agents/web_reader.py` into `web_facts` (on the page, not verified; at most 30 s per pass), + financial metrics from **SEC EDGAR** (via `get_stock_info` → EDGAR XBRL, *not*
  yfinance despite the stale docstring). Emits `iterations: 1`.
- **filing_agent** (`src/agents/filing_agent.py`) — on-demand SEC 10-K ingestion
  into ChromaDB (Items 1, 1A, 1C, 7 and 7A in full, `src/rag/sections.py`), then multi-query
  retrieval (k=8): exact search by meaning fused with BM25 keywords (WORKLOG 2026-12-30).
  The report step gets the best passages of all four searches in turn (`retrieved_context`), the
  risk step those of the risk search (`risk_context`). Each prompt holds 4,000 characters of them.
  The risk step also gets 2 passages from Item 7 about what got worse (`discussion_context`, 2,000
  characters).
- **risk_agent** (`src/agents/risk_agent.py`) — LLM extracts 3–6 risks, derives a
  0–1 `risk_score` from a severity-weighted average.
- **synthesis_agent** (`src/agents/synthesis_agent.py`) — `structured_chat`
  produces a schema-validated `DueDiligenceReport`, stamped with the real 10-K
  filing date. The code then adds `web_facts`, a list apart from the filing's risks and
  developments; each item carries "Reported by <site>, not verified" and its link. **Never put web text, or what a model
  wrote from it, into the risk or report prompt**: planted pages moved the signal in 4 of 5 reports.
  `tests/test_web_isolation.py` compares those prompts character for character. No filter makes a web claim
  true: planted orders and false claims still reach the web section (`evaluation/results/web_pages.md`).

Supporting modules: `src/graph/state.py` (TypedDict + `Annotated[int, add]`
reducer on `iterations`), `src/models/schemas.py` (Pydantic v2 report schema),
`src/utils/` (config, EDGAR data fetchers, OpenRouter client with the free-model
fallback chain, daily model check, report deadline, saved reports, PDF), `src/rag/`
(ingestion, retriever, local sentence-transformers embeddings),
`src/observability/tracer.py` (Langfuse over OTLP/HTTP — see §6), `src/api/`
(FastAPI app + routes), `src/ui/app.py` (Streamlit), `src/evaluation/ragas_eval.py`
(RAGAS quality gate), `src/evaluation/benchmark.py` (retrieval + RAG benchmark →
`evaluation/results/`) and `src/evaluation/trust_eval.py` (50-question 10-K trust
set: RAGAS ×4, evidence retrieval, Langfuse cost/latency/tokens, failure causes,
baseline regression gate run by `.github/workflows/eval.yml`).

## 3. Commands

```bash
# Environment. The committed .venv is Python 3.12 and works for all gates via
# `python -m` (its mypy/black console-script shebangs are stale — invoke through
# python -m, as below). python3.11 is not installed here; recreation is optional.
pip install -r requirements.txt   # into .venv
export PYTHONPATH=$(pwd)

# Run
make run-api        # uvicorn src.api.main:app --reload --port 8000
make run-ui         # streamlit run src/ui/app.py
bash start.sh       # both, as in the container

# Quality gates (must all pass — this is the DoD gate)
make lint           # ruff check src tests && black --check src tests && mypy src
make test           # pytest tests/ -v
make eval           # RAGAS quality gate → evaluation/results/latest.json (pass/fail)
make benchmark      # full retrieval+RAG benchmark → evaluation/results/{json,md}
make trust-eval     # 50-question 10-K trust eval (~650 free requests) → trust_eval_latest.{json,md}
make retrieval-bench # every retrieval version on the 50 questions, no model calls
make trust-gate     # offline: re-verify the trust set + latest vs accepted baseline

# Prefer invoking tools via the venv python if console-script shebangs are broken:
.venv/bin/python -m pytest
.venv/bin/ruff check src
.venv/bin/python -m mypy src
```

### Evaluation & benchmark provider (OpenRouter primary)

- **OpenRouter is the primary evaluation provider.** Judge defaults to
  `nvidia/nemotron-3-ultra-550b-a55b:free` (`RAGAS_JUDGE_PROVIDER=openrouter`,
  `RAGAS_JUDGE_MODEL=...`); `openai/gpt-oss-20b:free` was withdrawn from
  OpenRouter's free list by 2026-12. The account allows **1,000 free requests/day
  and 20/minute**, and the live demo uses the same account.
- **Tests use at most 600 model requests a day (UTC), and every one is counted.** Close to 600, stop and
  go on the next day. On 2026-12-30 test runs used up all 1,000, and the demo could only show its saved
  sample until midnight UTC. A script that asks models must count its requests and stop by itself. A full
  `make trust-eval` costs ~650, so it no longer fits in one day: split it over two.
  `trust_eval` paces itself (3.5 s between live calls, LangChain rate limiter on
  the judge) because a 429 inside RAGAS silently becomes a NaN score.
- **Validate a judge before trusting it:** `trust_eval judge-check` scores answers
  of known quality. As of 2026-12-10 no free judge passes the 0.9 bar (Nemotron
  Ultra: 0.75 grounded-vs-fabricated, 0.33 false alarms), so judged metrics are
  indicative and the deterministic evidence metrics are the signal to trust.
- **Ollama is an optional offline fallback only** (`RAGAS_JUDGE_PROVIDER=ollama`,
  via the OpenAI-compatible `/v1` endpoint — RAGAS 0.2.6 does not parse the native
  `ChatOllama` path). Measured on an M4/16 GB: `qwen3.5:9b` takes ~15 s per call
  with thinking off, so a 600-call run is 4+ hours. Use it only when rate-limited.
- Deterministic benchmark metrics (retrieval precision@k, recall, latency,
  success rate) need **no** LLM and always run; RAGAS metrics need a judge.
- `context_precision` is RAGAS's most parse-fragile metric on free judges and may
  report `null` — that means "not scored", not zero.

## 4. Engineering standards

> No explicit standards/DoD were supplied when this file was created, so the
> following industry-standard set was adopted. Adjust to taste and re-baseline.

1. **Style & format:** ruff (`E,W,F,I`) and black, line length 100. Code must be
   ruff-clean and black-formatted before commit.
2. **Types:** mypy on `src/` must pass. New public functions get type hints.
3. **Tests:** every behavioral change ships with a test. Pure logic (parsing,
   scoring, normalization, config) gets unit tests that do not hit the network.
   Network/LLM calls are mocked in tests.
4. **Config over constants:** read settings from `src/utils/config.py`. Do not
   hardcode paths, model names, thresholds, or URLs in modules (see the
   `retriever.py` hardcoded-path bug in TODO).
5. **Graceful degradation:** external calls (EDGAR, Tavily, LLM, Langfuse) must
   fail soft with logging, never crash the pipeline — match the existing pattern.
6. **Secrets:** only via `.env` (gitignored). Never commit keys. `.env.example`
   documents required vars.
7. **Single source of truth for schemas:** request/response and domain models live
   in `src/models/schemas.py`; routes import them (do not redefine).
8. **Docs stay honest:** if you change structure, behavior, or the report shape,
   update the README and this file in the same change.
9. **CI is the contract:** `.github/workflows/ci.yml` (ruff, mypy, pytest, docker
   build) must be green on `main`. A red pipeline is a P0.

## 5. Definition of Done

A change is **Done** only when all of the following hold:

- [ ] Code compiles/imports and the feature works when exercised end-to-end.
- [ ] `ruff check src` is clean.
- [ ] `black --check src` is clean.
- [ ] `mypy src` passes.
- [ ] `pytest` passes, and new/changed behavior has tests.
- [ ] No secrets, keys, or large binaries added to git.
- [ ] Config/paths/models read from `config.py`, not hardcoded.
- [ ] README and ENGINEERING_GUIDE.md updated if behavior/structure/contract changed.
- [ ] TODO.md updated (item checked off or follow-ups added).
- [ ] A WORKLOG.md entry appended describing what changed and why.
- [ ] CI is expected to pass (the same gates run there).
- [ ] If retrieval/eval behavior changed: rerun `make benchmark` and confirm the
      objective metrics did not regress (revert changes that don't measurably help).
- [ ] If the Dockerfile/deps/entrypoint changed: `docker build --no-cache` succeeds and the
      container serves `/health` (verified for v1.0.0 — see WORKLOG 2026-07-15).

## 6. Known landmines (see TODO.md for full backlog)

Resolved (kept here as history — all verified fixed):
- ~~`retriever.py` hardcoded `./data/chroma`~~ → now reads `CHROMA_PERSIST_DIR`.
- ~~`Dockerfile` HEALTHCHECK probed `/api/v1/health`~~ → now `/health`.
- ~~CI red on `ruff`~~ → clean; CI also runs `black --check` + `mypy` + tests.
- ~~Test coverage ≈ zero~~ → 42 network-free tests.
- ~~RAGAS returned all-NaN~~ → root-caused (dependency drift, judge path, silent
  NaN) and fixed; `langchain-core` now pinned `>=0.3.15,<0.4` to prevent drift.
  Local RAGAS judge goes through Ollama `/v1` (ChatOpenAI), not `ChatOllama`.
- ~~Retrieval used MMR (k=6)~~ → benchmark-tuned to similarity k=8 + 150k ingestion.

Still live:
- **Langfuse Cloud removed its legacy ingestion and v3 read APIs on 2026-11-16.**
  The pinned `langfuse==2.57.0` SDK silently recorded nothing after that date.
  `tracer.py` now posts OTLP/JSON spans to `/api/public/otel/v1/traces` with
  `requests` and reads back via `GET /api/public/v2/observations`. The SDK pin was
  removed on 2026-12-10 (image build verified).
- **Free models vanish, refuse and stall.** The report steps use the tested lists in
  `config.py` (`docs/model-selection.md`); change them only after `model_bench`. The three
  leading models share one provider (NVIDIA). `RAGAS_JUDGE_MODEL` (Nemotron 3 Ultra) answered
  404 at every try on 2026-12-29 although it is still listed: check it before a judged run.
- **An HTTP client timeout does not bound a model call.** OpenRouter sends whitespace while a
  model works. Use `call_with_limit` (`src/utils/deadline.py`) for anything that may stall.
- **The Space has no persistent storage** (HF API, 2026-12-29), so `/data` is empty after each
  restart: Chroma re-ingests and saved reports fall back to `src/samples`.
- **Some 10-Ks do not split into sections** (Citigroup, Wells Fargo, GE). They log "could not be
  split fully" and also keep the first 150,000 characters of the rest. When what is stored changes,
  use a new `CHROMA_PERSIST_DIR`: a company already in the index is never stored again.
- **Storing a big filing takes time on a small processor.** JPMorgan is 655 chunks; the Space did 15
  to 31 chunks per second. If the deadline passes, the visitor gets a labelled sample and the filing
  is kept, so the next try is fast.
- **Changing a Space setting can rebuild the image from scratch**, not just restart it. On
  2026-12-29 that took the demo down, because a loose indirect package had moved on. The image
  and CI therefore install `requirements.lock` (all packages) with `--no-deps`. Edit
  `requirements.txt`, then run `make lock` and commit both. Rollback steps: README, Deployment.
- **The embedding model is fixed to one revision** (`EMBEDDING_REVISION` in `src/utils/config.py`)
  and read only from the image (`HF_HOME=/opt/huggingface`, `HF_HUB_OFFLINE=1`). The Docker build
  fails if `appuser` cannot load it offline. Changing it means rebuilding the image and every index.
- **Direct dependencies are pinned exactly** (`requirements.txt`) and held on the
  LangChain 0.3 / RAGAS 0.2.6 line; 26 pip-audit advisories remain, all needing
  major migrations and none reachable today (TODO P2-8, P2-21, P2-22). Dependabot opens weekly
  PRs, which stay red until `make lock` is run on them. Torch is the CPU-only build.
- `.venv` mypy/black console-script shebangs are stale (built at an old
  space-containing path). Harmless: invoke via `.venv/bin/python -m <tool>`.
- The two ChromaDB access patterns are not yet unified (TODO P2-3, deferred).
- The judged RAGAS run is local (`make trust-eval`, ~650 free requests); CI gates
  committed scores vs baseline and recomputes deterministic retrieval live (P1-5b).
- `get_company_cik` is cached per-process via `_get_edgar_tickers` — if a
  long-running server must pick up daily SEC ticker updates, restart it (or add
  TTL). Reference data changes slowly, so this is acceptable today.

## 7. Conventions

- The EDGAR migration is intentional — do not re-add yfinance. Financial figures
  come from EDGAR XBRL (`get_financials_from_edgar`), not the 10-K text; RAG
  retrieval is for qualitative content only.
- EPS is stored as `basic EPS` or `diluted EPS`, after its label (`EPS_NAMES`); plain `eps` only means "not available".
  `other_eps` travels in `financial_metrics` for the wrong-name filter and never reaches a report or a prompt.
- **Scope since 2026-12-31 (owner):** a wrong key figure, a crash or a leaked key gets fixed. Anything else goes on TODO.
- Every figure belongs to the newest 10-K and its fiscal year, else it is "not available"; revenue
  follows the rule in `_revenue_concept`. After a change there, run
  `python -m src.evaluation.figures_check` on all three lists (SEC data only). Pass mark: 0 wrong.
- When touching the graph state, remember `iterations` uses an `add` reducer:
  return `{"iterations": 1}` to increment, never a running total.
- Evaluations name one model (`EVAL_MODEL`, or `pin_model`) and never fall back, so every
  score belongs to a known model.
- Company resolution goes through `resolve_company` only; reports are cached by CIK. A
  degraded report (including one missing its filing text or its EDGAR figures) is held in
  memory for ten minutes and never saved.
- Keep the four-agent contract intact: each node returns a partial state dict.
- `research_agent` replaces `company_name` in state with the SEC's registered
  title for the resolved CIK, and rejects a `company_ticker` whose CIK differs
  from the name's. Downstream nodes must read `state["company_name"]`, never the
  request, so caller text never reaches a prompt, a Chroma label or a lookup.
- API spend controls (src/api/routes/analyze.py): per-visitor rate limit keyed on
  the UI's `x-finsight-visitor` header (trusted only from loopback) and a daily
  budget of uncached runs (`MAX_ANALYSES_PER_DAY`). Request bodies > 4 KB → 413.
  Input charset/length rules live in `src/models/schemas.py`; the prompt-injection
  set is `src/evaluation/injection_set.json` (tested by `tests/test_security.py`).
