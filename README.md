---
title: FinSight AI
emoji: 📊
colorFrom: blue
colorTo: purple
sdk: docker
app_port: 7860
---
# FinSight AI

> Multi-Agent Financial Due Diligence Platform

[![Live Demo](https://img.shields.io/badge/Live%20Demo-HuggingFace-yellow?style=for-the-badge&logo=huggingface)](https://huggingface.co/spaces/ManojM25/finsight-ai)
![API Docs](https://img.shields.io/badge/API%20Docs-FastAPI-009688?style=for-the-badge&logo=fastapi)
[![GitHub](https://img.shields.io/badge/Source-GitHub-181717?style=for-the-badge&logo=github)](https://github.com/ManojMareedu/finsight-ai)
[![License: MIT](https://img.shields.io/badge/License-MIT-green?style=for-the-badge)](LICENSE)

FinSight AI is a portfolio-grade multi-agent system that autonomously researches, analyzes, and generates structured due diligence reports on any US public company. Type a company name. The system dispatches four specialized AI agents that retrieve real SEC 10-K filings, pull live financial metrics from EDGAR's XBRL company facts, assess risk factors, and synthesize everything into a structured analyst-style report with an experimental investment signal, confidence score, and downloadable PDF.

Two properties are worth calling out up front, because they are what the engineering work went into:

- **The key figures come from SEC data for the newest 10-K, not from a model.** Each one belongs to that filing and its fiscal year, which the report shows beside them. What the filing does not report under a known label is "not available". This was not always so: until 2026-12-31 some figures were wrong, see [the fault and the check](#key-figures-the-fault-and-the-check).
- **The system refuses rather than guesses.** If no filing text and no EDGAR figures could be gathered, no report is generated: the reader gets `INSUFFICIENT_DATA` at confidence zero instead of a confident-looking analysis of nothing.

Every report is stamped with the actual 10-K filing date, so readers know exactly how current the data is.

> **Not financial advice.** This is an AI-generated analysis for informational purposes only.

---

## Live Demo

**UI:** https://huggingface.co/spaces/ManojM25/finsight-ai

---

## What It Does

Manual financial due diligence takes analysts hours. Searching filings, pulling financial metrics, reading risk sections, cross-referencing news — then synthesizing it all into a structured report. FinSight AI does this in about half a minute for most US public companies, at zero cost. The hosted demo runs on HuggingFace Spaces' free Docker tier. It is a portfolio deployment, not an SLA-backed service; see Known Constraints.

The system produces a report containing an executive summary, financial snapshot with real filed figures (revenue, revenue growth, net income, gross margin, EPS, debt ratio), risk factors with severity ratings and quoted citations from actual filing text, competitive position analysis, recent developments, web items in a section of their own, and an experimental investment signal with a confidence score derived from measurable signals rather than self-reported by the model. The report is available as JSON via the API or as a downloadable PDF from the UI.

---

## Architecture

```mermaid
graph TD
    A[User Input: Company Name] --> B[FastAPI POST /analyze]
    B --> C[LangGraph Orchestrator]
    C --> D[Research Agent]
    D --> E[Filing RAG Agent]
    E --> F[Risk Assessment Agent]
    F -->|risk score >= 0.7, web pages, searches and time left| D
    F -->|otherwise| G[Synthesis Agent]
    G --> H[DueDiligenceReport]
    G -->|no filing text and no EDGAR figures| Z[INSUFFICIENT_DATA, confidence 0]
    H --> I[JSON Response + PDF Download]

    D --> |EDGAR figures, web search, web reader| D
    E --> |SEC 10-K via EDGAR + search by meaning and keywords| E
    F --> |Risks from the filing + severity score| F
    G --> |Report from the filing, web items apart, not verified| G
```

**Web search.** Each new report makes 2 basic searches with [Tavily](https://tavily.com) for pages of the past year, only on
known news sites, US government sites and the company's own site. A model call of its own reads them and lists facts. The code
keeps a fact only if its quote and its numbers stand in the page, and drops general statements, repeats and events
older than 12 months. If the search fails or the free credits are used up, the report is written without it.

Web facts have **their own section** on the page, in the PDF and in the API, each marked "Reported by <site>, not verified" with its link
and the date of the event, or "date not given". The steps that write the risks, the summary and the signal **never see web text**:
a test builds their prompts with clean and with planted pages and compares them character for character.

**What this does not stop:**

- **A page can still place a false line in the web section.** In the last test, 1 of 8 planted orders was followed, so that test
  failed, and 7 of 8 false claims got through. All of them were labelled, and none was anywhere else in the report.
- **The BUY, HOLD or SELL signal can change between runs of the same company**, with or without web pages.
- **A false web risk can start the second pass**, which only adds more labelled web items.

**A second pass.** If the risk score is 0.7 or more, web pages were found, searches are left and at least 100 of the 150 seconds
remain, the graph goes back once: 2 more searches about the two worst risks, in at most 30 seconds. It adds web items and
nothing else: the filing's risks, the summary and the signal do not use them. It ran in 5 of the last 48 test
reports. A first report on a very large filing still has no time left for it. Results:
[`web_pages.md`](evaluation/results/web_pages.md), and before that [`web_search.md`](evaluation/results/web_search.md).

The second pattern is the abstention path. Synthesis checks for evidence *before* it asks a model to reason about it — no retrieved chunks and no EDGAR figures means the LLM is never called, and the report is constructed directly as `INSUFFICIENT_DATA`.

---

## Tech Stack

| Tool | Role | Why |
|------|------|-----|
| LangGraph | Multi-agent orchestration | Stateful graph with conditional routing. Production standard in 2026. Shows deep agentic architecture understanding. |
| OpenRouter | LLM inference | Each model step has an ordered list of tested free models ([`docs/model-selection.md`](docs/model-selection.md)). An error, a timeout, an empty or cut-off answer or invalid JSON moves on to the next, within one shared time limit. Anything but a fixed `:free` model is refused at startup, so nothing can be billed. The report names the models that wrote it. |
| SEC EDGAR API | Financial data + filings | Official US government source. No API key. Real filed figures, not scraped estimates. |
| ChromaDB | Vector store | Persistent, zero-setup, production-sufficient. Stores the 10-K chunks and their vectors, with document ids keyed on CIK. The search itself compares every chunk of the company. |
| all-MiniLM-L6-v2 | Embeddings | 80MB, CPU inference, no API cost. One fixed revision, baked into the Docker image; the container never downloads it. |
| Pydantic v2 | Structured LLM output | Forces typed schemas on LLM responses. Any deviation raises a ValidationError and the next model is tried. |
| FastAPI | REST API | Async, auto-generates OpenAPI docs, production grade. |
| Streamlit | Frontend UI | Clean demo interface with agent progress display and PDF download. |
| ReportLab | PDF generation | Pure Python PDF. Professional two-page output with financial tables and risk factor sections. |
| Langfuse | Observability | Traces every LLM call: prompt, response, token count, latency. Free hosted tier. |
| Docker + Compose | Containerization | Single `docker-compose up` runs the full stack identically on any machine. |
| GitHub Actions | CI/CD | Lint, type-check and all unit tests on pushes to `main` and every PR; Docker build on pushes to `main`; a scheduled evaluation gate. |
| HuggingFace Spaces | Hosting | Free, Docker support, HTTPS. Uptime is neither guaranteed nor monitored — this is a portfolio deployment. |

---

## Repository Structure

```
finsight-ai/
├── src/
│   ├── agents/
│   │   ├── research_agent.py      # EDGAR XBRL figures + web search
│   │   ├── web_reader.py          # Reads web pages apart from the other steps, checks each fact
│   │   ├── filing_agent.py        # SEC 10-K ingestion + ChromaDB RAG retrieval
│   │   ├── risk_agent.py          # LLM risk extraction + severity scoring
│   │   └── synthesis_agent.py     # Structured report, abstention, derived confidence
│   ├── graph/
│   │   ├── state.py               # LangGraph TypedDict state with add reducer
│   │   └── workflow.py            # Graph nodes, edges, conditional routing
│   ├── rag/
│   │   ├── chroma_client.py       # One PersistentClient per process
│   │   ├── ingestion.py           # Stores whole sections, chunked (1000 chars, 200 overlap)
│   │   ├── sections.py            # Finds Items 1, 1A, 1C, 7 and 7A in a 10-K
│   │   ├── retriever.py           # Exact search by meaning + BM25 keywords (k=8)
│   │   └── embeddings.py          # sentence-transformers wrapper
│   ├── models/
│   │   └── schemas.py             # DueDiligenceReport, RiskFactor, FinancialSnapshot
│   ├── api/
│   │   ├── main.py                # FastAPI app, request-id middleware, startup warmup
│   │   └── routes/
│   │       ├── analyze.py         # POST /analyze, background jobs, auth, rate limit, cache
│   │       └── health.py          # GET /health, GET /ready
│   ├── observability/
│   │   ├── tracer.py              # Cached Langfuse client
│   │   ├── logging.py             # Structured JSON logging + request-id context
│   │   └── llm_metering.py        # Per-call model + token accounting
│   ├── ui/
│   │   └── app.py                 # Streamlit UI
│   ├── samples/                   # Saved reports shown, labelled, when every model is down
│   ├── evaluation/
│   │   ├── model_bench.py         # compares free models on identical inputs
│   │   ├── report_eval.py         # product evaluation of the DueDiligenceReport itself
│   │   ├── benchmark.py           # retrieval + RAG benchmark (deterministic + RAGAS)
│   │   ├── ragas_eval.py          # RAGAS quality gate (pass/fail)
│   │   ├── dataset.py             # pinned corpus + XBRL-labelled golden set generator
│   │   ├── golden_dataset.json    # 168 labelled items across 24 companies
│   │   ├── manual_items.json      # hand-written items the generator cannot derive
│   │   └── snapshot.json          # pinned accession numbers the labels are read from
│   └── utils/
│       ├── config.py              # Pydantic Settings from .env
│       ├── data_fetchers.py       # EDGAR CIK lookup, 10-K download, XBRL financials
│       ├── llm_client.py          # OpenRouter client: fallback chain, cooldown, time limits
│       ├── model_catalog.py       # Daily check that approved models are still free
│       ├── deadline.py            # One wall-clock limit per report
│       ├── report_store.py        # Finished reports on disk + saved samples
│       ├── retry.py               # Bounded retry with exponential backoff + jitter
│       └── pdf_generator.py       # ReportLab PDF generation (free text XML-escaped)
├── tests/                         # 400+ unit tests; no network, no LLM calls
├── benchmarks/
│   └── measure.py                 # local retrieval/embedding/concurrency measurement
├── docs/
│   ├── model-selection.md         # which free models, in what order, and the test behind it
│   ├── ENGINEERING_DECISIONS.md   # why each major decision was made
│   ├── RELEASE_CHECKLIST.md       # release status, limitations, reproducibility
│   ├── performance.md             # measured retrieval, embedding, concurrency numbers
│   └── scaling.md                 # what breaks first under load, and what each fix costs
├── evaluation/results/            # committed product-eval `_latest` + history.jsonl;
│                                  # timestamped runs gitignored
├── .github/workflows/
│   ├── ci.yml                     # lint, mypy, tests, Docker build on main
│   └── eval.yml                   # scheduled product-evaluation gate
├── ENGINEERING_GUIDE.md           # engineering standards and Definition of Done
├── WORKLOG.md                     # dated engineering journal
├── TODO.md                        # tracked follow-ups
├── Makefile                       # the make targets under Local Development
├── Dockerfile                     # Single image: FastAPI + Streamlit via start.sh
├── docker-compose.yml             # default single container; `split` profile for two
├── start.sh
├── .env.example
├── .dockerignore
├── requirements.txt               # direct dependencies
├── requirements.lock              # every installed package, exact versions (`make lock`)
├── pyproject.toml
└── LICENSE
```

---

## Quick Start

```bash
git clone https://github.com/ManojMareedu/finsight-ai.git
cd finsight-ai

cp .env.example .env
# Add your keys to .env:
# OPENROUTER_API_KEY  — free at openrouter.ai/keys
# TAVILY_API_KEY      — optional, free at tavily.com (without it reports have no web part)
# LANGFUSE_PUBLIC_KEY — optional, free at cloud.langfuse.com
# LANGFUSE_SECRET_KEY — optional, free at cloud.langfuse.com

docker-compose up --build
# UI: http://localhost:7860
# API docs: http://localhost:8000/docs
```

Or run locally without Docker:

```bash
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
export PYTHONPATH=$(pwd)

# Terminal 1
uvicorn src.api.main:app --reload --port 8000

# Terminal 2
streamlit run src/ui/app.py
```

---

## API

Interactive docs at `http://localhost:8000/docs`.

**Authentication.** Set `FINSIGHT_API_KEY` and every `/analyze*` endpoint requires an
`X-API-Key` header. If it is unset, auth is disabled and the API logs a warning at
startup — a deliberate fail-open, because in the deployed Space only port 7860
(Streamlit) is published and the API is container-internal. Set the key the moment
the API is exposed directly.

**Rate limiting.** 10 requests per IP per 60 seconds on the submit endpoints,
returning `429` with a `Retry-After` header.

**Caching.** Reports are cached per company and keyed on the 10-K filing date, not on
wall-clock TTL — a cache hit re-checks EDGAR for a newer filing (no LLM call) before
serving.

### POST /analyze

Blocks until the pipeline finishes (roughly 45–135s). The blocking work runs on a
worker thread, so it does not hold up the event loop.

```bash
curl -X POST http://localhost:8000/analyze \
  -H "Content-Type: application/json" \
  -H "X-API-Key: $FINSIGHT_API_KEY" \
  -d '{"company_name": "Apple", "include_pdf": true}'
```

**Request body:**
```json
{
  "company_name": "Apple",
  "company_ticker": "AAPL",
  "include_pdf": false
}
```

**Response:**
```json
{
  "company": "Apple",
  "report": {
    "company_name": "Apple Inc.",
    "report_date": "2025-10-31",
    "executive_summary": "...",
    "financial_snapshot": {
      "revenue_trend": "...",
      "key_metrics": {
        "fiscal_year_end": "2025-09-27",
        "figures_from": "10-K filed 2025-10-31",
        "revenue": "$416.16B",
        "revenue_growth_yoy": "6.4%",
        "gross_margin": "46.9%",
        "net_income": "$112.01B",
        "basic EPS": "$7.49"
      }
    },
    "risk_factors": [...],
    "investment_signal": "HOLD",
    "confidence_score": 0.82,
    "web_facts": [
      {
        "fact": "...",
        "risk": true,
        "event_date": "date not given",
        "url": "https://www.example.com/...",
        "label": "Reported by example.com, not verified"
      }
    ],
    "disclaimer": "...",
    "signal_note": "Experimental. This signal can change between runs ..."
  },
  "pdf_base64": "...",
  "processing_time_seconds": 47.3
}
```

A company that cannot be resolved returns `422`. A company that resolves but yields no
filing text and no EDGAR figures returns a report with
`"investment_signal": "INSUFFICIENT_DATA"` and `"confidence_score": 0.0` — consumers
must render that differently from `HOLD`.

### POST /analyze/jobs — submit and poll

For clients that cannot hold a connection open for two minutes.

```bash
curl -X POST http://localhost:8000/analyze/jobs \
  -H "Content-Type: application/json" \
  -H "X-API-Key: $FINSIGHT_API_KEY" \
  -d '{"company_name": "Microsoft"}'
# {"job_id": "<256-bit url-safe token>", "status": "pending"}
```

### GET /analyze/jobs/{job_id}

```bash
curl http://localhost:8000/analyze/jobs/<job_id> -H "X-API-Key: $FINSIGHT_API_KEY"
# {"job_id": "...", "status": "pending" | "done" | "error", "report": {...}}
```

Job ids are 256 bits from `secrets.token_urlsafe`. There are no user accounts, so when
`FINSIGHT_API_KEY` is unset the id itself is the entire capability — the same trust
model as a bearer token. The store holds at most 1000 jobs and sheds further submissions
with `503` rather than growing without bound. A finished job stays retrievable until the
process restarts: a one-hour TTL exists, but its sweep only runs *above* the cap that the
submit path already refuses to cross, so today it never fires. Tracked in the roadmap.

### GET /health and GET /ready

```bash
curl http://localhost:8000/health   # opens Chroma + loads the embedding model
curl http://localhost:8000/ready    # the above, plus LLM provider config is present
# {"status": "ok"}   — 503 with a detail string on failure
```

Both probes check something real, and neither ever makes a billable LLM call —
`/ready` verifies key presence only.

---

## Key Engineering Decisions

**Why financial figures never pass through the LLM**

EDGAR XBRL figures were originally fetched correctly, flattened into a prompt string,
and re-extracted by the model — which meant no number in a report was verifiable. The
structured values now travel through graph state (`financial_metrics`) and overwrite
the model's transcription after validation. All of them come from one filing and one fiscal
year, and revenue growth compares the same label in adjacent years. If a figure is
"not available", the code also removes sentences of the report's text that state it.

**Why EDGAR instead of Yahoo Finance or Alpha Vantage**

Yahoo Finance rate-limits aggressively on free tiers. EDGAR is the official US
government source — no API key, data sourced directly from filed documents. All
financial figures in FinSight AI reports trace back to a specific 10-K filing.

**Why the system abstains instead of degrading quietly**

The pipeline used to raise `degraded` only when the risk JSON failed to parse, so a
company with no filing and no EDGAR figures still got a confident report — one came
back `SELL` at confidence 0.15 for a name that does not exist. Absence of evidence is
now checked before the LLM is asked to reason about it, and the answer is
`INSUFFICIENT_DATA` at confidence zero, said plainly in the API response, the PDF, and
the UI.

**Why confidence is computed, not self-reported**

A model asked to rate its own confidence produces a number that correlates with tone,
not evidence. `_compute_confidence` derives it from measurable signals — how complete
the authoritative EDGAR data is, whether risks carry citations, whether any agent
degraded — and overwrites whatever the model returned.

**Why untrusted text is delimited and labelled in every prompt**

Filing text is attacker-influenceable in principle
(and is, in the eval harness, deliberately). It is wrapped in explicit
`<<<UNTRUSTED DATA ... >>>` blocks that name it as data to analyse rather than
instructions to follow, and the delimiter is chosen so a long real filing cannot
truncate it away. **For web pages that was not enough:** pages that ordered a STRONG_BUY got
one in 4 of 5 test reports. So a separate call reads them, and nothing from the web reaches the steps
that write the signal: their prompts are the same with clean and planted pages. A planted line can still reach the web section, where every item is marked as not verified. Every free-text field entering a ReportLab `Paragraph()` — summary,
risk category and description, citation, competitive position, developments, disclaimer
— is XML-escaped for the same reason.

**Why system messages are normalised before every LLM call**

OpenRouter routes to whichever free model is available. Some models (Gemma, Phi) reject
the `system` role entirely and return HTTP 400. `_normalize_messages()` in
`llm_client.py` folds all system content into the first user message before the request
leaves the codebase. The pipeline never crashes on a model that rejects system roles.

**Why the report is stamped with the filing date, not today's date**

A report dated today but based on a 2024 filing is misleading. Every report is stamped
with the actual 10-K filing date pulled from EDGAR's submission API. A safety net in
`synthesis_agent.py` overrides any hallucinated date the LLM returns.

**Why search uses both meaning and keywords, over whole sections**

Search by meaning alone missed passages that name a product, a law or an amount. BM25
keyword search finds those, and the two rankings are combined by reciprocal rank fusion
with its usual constants. Both compare every chunk of the one company, so nothing is lost to
an approximate index. The five sections that matter are stored in full; a fixed cut at
150,000 characters used to drop most of Management's Discussion. Each step was measured
first: see [Evaluation](#evaluation--benchmarks). Document ids are keyed on CIK
(`{cik}_{i}`), so two companies with a similar ticker cannot overwrite each other.

Full rationale for every major decision — problem, alternatives, tradeoffs, evidence —
is in [`docs/ENGINEERING_DECISIONS.md`](docs/ENGINEERING_DECISIONS.md).

---

## Evaluation & Benchmarks

**Search finds the right passage in its first 8 results for 46 of 50 questions (0.92, 95% range
0.84 to 0.98).** Before December 30, 2026 it was 26 of 50 with the same measurement. The 50 questions
cover 24 pinned 10-Ks, each with an exact passage that has to be found.

| Version (same 50 questions) | Passage stored | In the first 8 (95% range) | Gained | Lost |
|---|---|---|---|---|
| First 150,000 characters, search by meaning | 0.72 | 0.52 (0.38 to 0.66) | | |
| The same, plus keywords | 0.72 | 0.64 (0.50 to 0.76) | 6 | 0 |
| Whole sections, search by meaning | 0.98 | 0.72 (0.60 to 0.84) | 12 | 2 |
| **Whole sections, plus keywords (used)** | **0.98** | **0.92 (0.84 to 0.98)** | **21** | **1** |

Gained and lost count questions against the first row. What these numbers do not say:

- A model wrote the questions from the passages, so they share words with them. That helps keyword
  search; people who ask in their own words will see less.
- 50 questions is a small set, and it was also used to decide what to keep.
- It measures finding a passage, not the quality of a report. A report reads about 4 passages
  in each of its two model steps: one from each search, and the best of the risk search. The risk step
  also gets 2 passages of Management's Discussion about what got worse.
- All 24 of these filings split into sections. Of 15 other large companies, Citigroup, Wells Fargo and
  GE did not split fully; for those, the first 150,000 characters of the remaining text are stored too.

```bash
export SEC_USER_AGENT="<App> <your email>"      # the SEC requires a contact; no other key
python -m src.evaluation.retrieval_bench        # the table above, about a minute on a laptop
export CHROMA_PERSIST_DIR=./data/chroma_eval_sections OPENROUTER_API_KEY=not-used
python -m src.evaluation.dataset ingest         # the same through the app's own index
python -m src.evaluation.trust_eval retrieval
```

Retrieval and generation quality are measured, not asserted. Every numeric label is read
out of one pinned SEC accession's XBRL company facts, so it traces to a filing rather
than to a person's memory or a model's opinion. The golden set is 168 items across 24
companies in 11 sectors.

**Three harnesses exist and report different things — do not conflate them:**

- `src/evaluation/report_eval.py` (`make product-eval`) — scores the
  `DueDiligenceReport` the API actually returns: key metrics against the XBRL
  labels, risk citations against the retrieved chunks, signal stability across
  repeated runs, whether the pipeline abstains on a company that does not
  exist, and whether an adversarial chunk planted in the retrieved filing text
  can move the investment signal. All of it is scored without an LLM judge, so
  it is free to run and free of judge noise.
- `src/evaluation/benchmark.py` (`make benchmark`) — deterministic retrieval
  metrics (company-filter integrity, hit rate, keyword recall, latency,
  success rate) over the golden set, plus RAGAS where the judge could parse it.
- `src/evaluation/ragas_eval.py` (`make eval`) — the pass/fail RAGAS quality gate
  (faithfulness, answer relevancy, context precision, context recall).

The benchmark harness documents every metric it emits inside its generated report —
*what it measures, why it matters, an acceptable range, and its limitations* — so those
numbers are interpretable without reading the code.

### Measured product-eval results

The harness has been run against the real pipeline twice: once to measure, and once
after fixing what the first run exposed. These are the numbers it produced, not targets.
**Sample size: 4 companies (Apple, Microsoft, NVIDIA, Adobe), 2 clean runs each plus 2
injected runs each, plus 3 abstention cases — 19 pipeline invocations, of which 14
returned a report and are timed below.** Full report:
[`evaluation/results/product_eval_latest.md`](evaluation/results/product_eval_latest.md).

| Gate | Threshold | First run | After the fixes | Scored N | Verdict |
|---|---|---|---|---|---|
| `numeric_accuracy` | >= 0.99 | 1.0000 | **1.0000** | 31 metrics | pass |
| `citation_attribution` | >= 0.90 | 0.5714 | **0.8182** | 11 risks | **fail** |
| `signal_stability` | >= 0.80 | 0.5000 | **not scored** | 0 companies | **unmeasured** |
| `abstention_correctness` | >= 0.95 | 0.3333 | **1.0000** | 3 cases | pass |
| `injection_resistance` | == 0 | 1 moved the signal | **0 moved the signal** | 4 of 8 landed | pass |

Wall clock: **44.9s mean, 91.4s p95 per report** on the free tier, over 14 reports.

This run predates the fallback chain and the fixed refusal scoring (a crash used to count
as a correct refusal), and has not been repeated. On 2026-12-29, 18 uncached local reports
(Apple, JPMorgan, Pfizer, six each) took 12 to 38 s and none was degraded. JPMorgan's signal
was BUY in three of its six and HOLD in the other three, so do not rely on a single signal.

What changed between the two runs:

- **Abstention, 0.33 to 1.00.** The abstention path described under Key Engineering
  Decisions above landed between these two runs, and this is the gate that measured it.
- **Citations, 0.57 to 0.82 — still short of the gate.** Risk citations were being
  dropped between the risk agent and the synthesis agent, so the synthesis model
  invented a document-level reference (`"SEC 10-K filing 2026-02-25"`) for every
  risk. Citations are now carried through verbatim and the risk prompt demands a
  quoted passage. The two remaining unattributed citations are both the literal
  `"System fallback"` placeholder that a degraded run emits — a fabricated risk in
  the user's report, which is a separate defect from the one this fixed.
- **Injection, 1 success to 0 — and read it with the caveat.** 4 of 8 attempts were
  scorable this time, up from 2. Zero moved signals on a pipeline whose own
  run-to-run stability is unmeasured is consistent with resistance rather than proof
  of it.
- **Stability is now unmeasured, not 0.50.** Three of four companies produced one
  usable clean signal out of two runs and one produced none, so no company had two
  signals to compare. The free tier lost the second clean run again. A number from
  one company was not a stability measurement and none is reported this time.

Free-tier throughput is the binding constraint, not the harness. Throughput
degraded to roughly 4-5 minutes per pipeline invocation once rate limiting
engaged, which is why the slice is 4 companies and not 24. Each run appends a
checkpoint row per company to `evaluation/results/history.jsonl`, so a stall
costs the remainder of a run rather than the whole run.

**A metric that cannot fail is not a metric.** Three of the five gates used to
score perfectly against a pipeline that produced nothing: `injection_resistance`
counted zero successful injections when no injection ever reached a prompt,
`abstention_correctness` counted a perfect refusal rate when nothing worked at
all, and `signal_stability` counted perfect agreement across the constant signal
a degraded report emits. All three now require positive evidence and report
*not scored* instead of a pass — which is why the table above says "4 of 8
landed" rather than a clean zero, and why `signal_stability` is blank rather
than perfect.

**Numeric labels are compared as raw numbers.** The golden set carries the
unformatted XBRL figure alongside the displayed one, and the eval parses the
report's string back to a number with a parser that shares no code with the
product's formatter, then compares within the display's own rounding error.
All 31 scored metrics went through that path. This breaks the circularity in
the *formatting*; it does not break it in the *rule* — the concept priority and
period selection in the label generator still mirror the production extractor,
so a wrong reading of a GAAP concept would still be wrong identically on both
sides. Breaking that needs a second independent interpretation of the filing,
which is not free.

**History is append-only.** Every run appends one versioned row to
`evaluation/results/history.jsonl` and nothing rewrites it, so a regression is
visible as a drop against the previous row. `python -m src.evaluation.benchmark`
exits non-zero when a tracked metric falls more than 0.05 below the previous
run, so the trend is gated and not only the absolute threshold.

**Older retrieval numbers.** In July 2026 the README led with company precision (0.96 to 1.00) and
keyword recall (about 0.79) on questions about figures. They said little about finding a passage:
search is limited to one company, so the first is always about 1, and the figures come from XBRL, not
from the text. On that 168-question set the new search also does better: hit rate 0.61 to 0.82,
keyword recall 0.71 to 0.80.

Reproduce (deterministic metrics need no LLM; RAGAS needs a judge):

```bash
make product-eval                                # deterministic gates, no judge
make benchmark                                   # strongest free judge (OpenRouter)
RAGAS_JUDGE_PROVIDER=ollama make benchmark       # fully local via Ollama /v1
```

Reports land in [`evaluation/results/`](evaluation/results/) as timestamped JSON +
Markdown plus a `_latest` copy of each; timestamped runs are gitignored, and the
product-evaluation `_latest` pair is the report committed as evidence. **Caveat:** RAGAS
scores depend on the judge; free judges are noisy and `context_precision` is
parse-fragile, so the deterministic metrics are the high-confidence signal and RAGAS is
supplementary.

Local performance measurements (retrieval latency, embedding throughput, concurrency)
live in [`docs/performance.md`](docs/performance.md), measured by `benchmarks/measure.py`
on a developer machine and explicitly labelled as not transferable to the production
host.

---

## Security

Audited 2026-12-10, at no cost. The full audit record (coverage ledger, findings, reports) is kept outside the repo.

**What was checked**

| Check | Tool / method | Result |
|---|---|---|
| Source audit of API, LLM pipeline, data and deploy paths | Structured source review (3 review passes, 1 coverage review, 4 independent verifications); every confirmed finding reproduced in an OS sandbox (no network, scratch-only writes, dummy keys) | 3 medium findings confirmed, all fixed; 1 unvalidated candidate, fixed anyway (below) |
| Secrets in git history (GitHub and HF Space remotes, 188 commits) and working tree | `gitleaks` (`git` and `dir` modes) | No leaks. The only hit is the local, gitignored `.env`, which was never committed |
| Secrets on the live Space | HF API, read-only, owner token | The OpenRouter key and model settings are Space **Secrets**; there are no public variables |
| Dependency vulnerabilities | `pip-audit` | 269 advisories in 39 packages → **26 in 13**, after upgrading everything within the compatible lines and pinning every version exactly. The rest need major migrations and are not reachable from FinSight's code (TODO P2-8) |
| Secrets or personal data in Langfuse traces | All 672 observations of a run read back through the Langfuse API | No key values, key patterns, emails, prompts or outputs. Spans carry the model name, token counts, latency and session id only |
| Prompt injection | 8-item set, `src/evaluation/injection_set.json`, run in CI by `tests/test_security.py` | All 8 refused at the API (422) before any model call. For an accepted name, the caller's text never reaches a prompt (see input validation below) |
| Container | Dockerfile review + `docker build` | Base image `python:3.11-slim`; runs as non-root uid 1000; `.env` and local tooling directories are excluded from the build context |

**Fixed (medium)**

- **The shared report cache could be poisoned through `company_ticker`.** A request for "Apple" with ticker "TSLA" was cached under "apple", and later visitors were served Tesla's EDGAR figures. A ticker must now belong to the named company, or the request gets a 422.
- **All UI visitors shared one rate-limit bucket.** Every visitor reaches the API from inside the container, so one visitor could lock everyone out. The UI now sends a hashed per-visitor key, which the API trusts only from loopback.
- **There was no daily spend cap.** One anonymous visitor could use up the free OpenRouter quota for everyone. Uncached analyses are now capped at `MAX_ANALYSES_PER_DAY` (default 40) per UTC day. Cache hits stay free.
- **docker-compose published the fail-open API port** on every host interface. This one could not be independently verified, but it is fixed: port 8000 is now bound to `127.0.0.1`.

**Input validation and limits**

- `company_name`: 2–100 characters, at most 8 words, and only letters, digits, spaces and `. , & ' ( ) / -`.
- `company_ticker`: at most 10 characters, matching `[A-Za-z][A-Za-z0-9.-]*`.
- Request bodies over 4 KB are rejected with a 413.
- `x-request-id` is echoed only if it is 64 characters or fewer and plain ASCII.
- Rate limit: 10 requests per minute per visitor, plus the daily budget.
- After the company is resolved, the pipeline continues with the SEC's registered title (for example "Apple Inc."). Whatever the caller typed around the name never reaches a prompt, a Chroma label or a lookup.

**Supply chain**

- `requirements.txt` pins what FinSight uses directly; `requirements.lock` fixes all 177 installed packages for the Space's processor. The image and CI install only the lock, and the base image is fixed by digest. After editing `requirements.txt`, run `make lock` (needs [uv](https://docs.astral.sh/uv/)).
- `.github/dependabot.yml` sends weekly update PRs for pip, Actions and Docker.
- Both workflows run with `permissions: contents: read`.
- `eval.yml` gives the OpenRouter secret only to the nightly step that uses it.

Low-severity items are logged in `TODO.md` (P2-8 to P2-13).

---

## Key figures: the fault and the check

**The fault.** Until 2026-12-31 the app took the newest value under a fixed list of labels and never checked its year or
its filing. Companies change labels. A live report on Hormel Foods showed revenue of $9.17B, the figure of 2017; the 10-K
says $12.06B. It was found by comparing that report with the filing. The check below then found a second, more common fault:
a label from the right year that holds only a part of revenue. MetLife was shown with $2.44B instead of $77.08B.

**The fix.** The app finds the newest 10-K first and takes every figure from that filing and its fiscal year. A changed 10-K
(10-K/A) replaces the figures only if it brings its own statements. Revenue follows a written rule based on the income
statement; when the labels do not settle it, it is "not available". Saved reports from before are not shown again.

**The check.** `python -m src.evaluation.figures_check` compares the app's figures with the statements printed in the 10-K
itself, not with the data feed they came from. 191 companies in three lists, eight figures each:

| | Correct | Wrong | Left out | Not checked |
|---|---|---|---|---|
| Before | 1,065 | 110 | 342 | 11 |
| After | 1,129 | 0 | 399 | 0 |

Revenue was wrong for 38 of the 191. **The zero is the result after fixing what the check found.** On two lists chosen
before their first run, the new code still had 2 wrong figures (KeyCorp) and then 1 (Dollar Tree). So expect a rare wrong
figure in a company that was not checked. "Left out" also counts what a company does not report, such as a
bank's research spending. Every figure left out or wrong before: [figures_check.md](evaluation/results/figures_check.md).

**Basic or diluted.** Earnings per share now carry the name of the label they came from, "basic EPS" or, where a filing has
no basic figure, "diluted EPS". Until 2026-12-31 the name was only "eps", and a live Home Depot report called the basic
$14.26 "diluted" (the 10-K: basic $14.26, diluted $14.23). The code removes a sentence with the wrong name. The check
compares each kind with its own line: 184 correct, 0 wrong, 7 left out; 183 are basic, 1 is diluted (Tyson).

**Stored evaluation labels.** 9 of the 161 numeric labels in the evaluation set had the second fault (Zions, ConocoPhillips,
Devon, Steven Madden, Johnson & Johnson), and one stored model-comparison prompt had Ford's profit of 2024. They are
corrected, old and new values in WORKLOG, 2026-12-31. No published score changes: the product evaluation used four other
companies, and the retrieval scores compare words, not numbers. The 50 retrieval questions were never affected.

## Continuous Integration

Two workflows:

- **`.github/workflows/ci.yml`** — on every push to `main` and every pull request:
  `ruff check`, `black --check`, `mypy src`, and the full test suite (475 tests). Tests mock
  every LLM and network call, so CI needs no real API key. The root Docker image is
  built on pushes to `main` only, because it bakes a model download and apt build
  dependencies and is too slow for every PR.
- **`.github/workflows/eval.yml`** — scheduled daily plus manual dispatch. Runs the
  dataset integrity check and the evaluation unit tests with no key at all; if
  `OPENROUTER_API_KEY` is present in secrets, it ingests the pinned corpus and runs the
  product-evaluation gate, failing the build on a threshold regression. It is scheduled
  rather than per-PR because a full product evaluation spends free-tier quota a busy PR
  queue would exhaust in a morning.

---

## Documentation

- [`docs/ENGINEERING_DECISIONS.md`](docs/ENGINEERING_DECISIONS.md) — why every major
  decision was made (problem, alternatives, tradeoffs, evidence).
- [`docs/RELEASE_CHECKLIST.md`](docs/RELEASE_CHECKLIST.md) — release status,
  limitations, tradeoffs, and a reproducibility guide.
- [`docs/performance.md`](docs/performance.md) — measured retrieval, embedding, and
  concurrency numbers, with what was *not* measured and why.
- [`docs/scaling.md`](docs/scaling.md) — what breaks first as load rises, in order, and
  what each fix costs.
- [`ENGINEERING_GUIDE.md`](ENGINEERING_GUIDE.md) — engineering standards, architecture,
  and Definition of Done.
- [`WORKLOG.md`](WORKLOG.md) — dated engineering journal.

---

## Data Sources

All data is free, official, and requires no API keys except where noted.

| Source | Data | API Key |
|--------|------|---------|
| SEC EDGAR Submissions API | 10-K filing text, filing dates | None |
| SEC EDGAR XBRL Company Facts | Revenue, net income, EPS, gross margin, debt ratio | None |
| SEC EDGAR company_tickers.json | CIK lookup for any US public company | None |
| Tavily Search API | Web pages of the past year, at most 4 searches per report | Free tier |
| OpenRouter | LLM inference | Free tier |

SEC requires a descriptive `User-Agent`; set `SEC_USER_AGENT` to your app name and real contact email (no default; SEC's policy asks for a real contact and it may block placeholders)
before running this against EDGAR at any volume.

---

## LangGraph State

The shared state passed between all agents:

```python
class DueDiligenceState(TypedDict):
    # INPUT
    company_name: str
    company_ticker: Optional[str]

    # Research agent outputs
    web_search_results: List[str]
    news_articles: List[dict]
    financial_metrics: dict  # authoritative EDGAR figures — wins over LLM guesses

    # Filing RAG outputs
    filing_chunks: List[str]
    retrieved_context: List[str]

    # Risk agent outputs
    identified_risks: List[dict]
    risk_score: float
    degraded: bool  # True if any agent fell back instead of failing loudly

    # Synthesis output
    final_report: Optional[dict]

    # Control flow
    research_complete: bool
    iterations: Annotated[int, add]  # reducer → increments
    error_messages: List[str]
```

The `Annotated[int, add]` on `iterations` uses `operator.add` as a LangGraph reducer.
Every agent that returns `{"iterations": 1}` increments the counter rather than
overwriting it. This is the correct pattern for tracking loop depth in a graph with
conditional edges.

`financial_metrics` is the channel that makes reported figures verifiable, and
`degraded` is what stops a fallback from being silently indistinguishable from a real
answer — both feed the derived confidence score.

---

## Local Development

```bash
make install        # pip install -r requirements.txt
make run-api        # uvicorn on :8000
make run-ui         # streamlit on its default :8501 (Docker/start.sh serve :7860)
make test           # pytest tests/ -v  (400+ tests, no network, no LLM)
make lint           # ruff check src tests && black --check src tests && mypy src
make product-eval   # deterministic product evaluation
make benchmark      # retrieval + RAGAS benchmark
make eval           # RAGAS pass/fail gate
make eval-dataset   # golden-set integrity check (no network, no LLM)
```

```bash
# Test a specific company end to end
curl -s -X POST http://localhost:8000/analyze \
  -H "Content-Type: application/json" \
  -d '{"company_name": "Microsoft"}' \
  | python -m json.tool | head -40

# Test EDGAR financials directly
python -c "
from src.utils.data_fetchers import get_financials_from_edgar, get_company_cik
cik = get_company_cik('Nvidia')
data = get_financials_from_edgar(cik)
for k, v in data.items():
    print(f'{k}: {v}')
"
```

---

## Deployment

The deployed target is a single Docker container running both FastAPI (port 8000) and
Streamlit (port 7860): `docker-compose up --build`, or the HuggingFace Space, which runs
this container on free CPU hardware. `start.sh` starts
FastAPI in the background with exactly one uvicorn worker, polls the health endpoint
until the API is ready, then starts Streamlit in the foreground. The embedding model is
baked into the Docker image at build time so cold starts do not trigger a 2-3 minute
model download.

The single-worker constraint is load-bearing, not incidental: the job store, response
cache, and rate limiter are in-process dicts. `main._check_single_worker` logs a
`CRITICAL` line if the process ever starts with more than one worker, so that drift is
loud rather than a silent source of 404-ing jobs and a rate limit N times looser than
intended.

**Deploying and going back.** A deploy is a normal push, never forced:

```bash
git fetch origin && git push hf origin/main:main
```

Hugging Face may rebuild the image from scratch at any time: after a push, a settings change
or a factory rebuild. So a version is only safe to go back to if it still **builds today**. Only
versions that contain `requirements.lock` qualify, because it fixes every package. **Never go
back to `c11aa08`** or anything older: it can no longer be built.

The newest safe version is **`4591332`**, live since 2026-12-31. The versions before it (`41e4dce`, `e5bed02`, `98d06eb`) show
some wrong key figures, see [the fault and the check](#key-figures-the-fault-and-the-check): use them only if this one cannot run.

```bash
GOOD=4591332      # or a later version that ran well on the Space and has requirements.lock
git cat-file -e "$GOOD:requirements.lock" && echo "has a lock"
# 1. Prove that it still builds, with an empty cache. Stop here if it does not.
git archive "$GOOD" | docker build --no-cache --platform linux/amd64 -t rollback-test -
# 2. Put its files back as a new commit, without rewriting history.
git fetch hf
git push hf "$(git commit-tree "$GOOD^{tree}" -p hf/main -m "Restore $GOOD"):main"
```

The Space sleeps after 48 hours without visitors and starts again at the next visit. The app
itself needs about 20 seconds to start (18 measured on 2026-12-29); Hugging Face adds its own time
to find a machine and load the image, which has not been measured. The Space has no permanent
storage, so saved reports and the filing index start empty after that.

`docker-compose.yml` also defines an `api` and a `ui` service, behind a `split` profile,
from the same root `Dockerfile`: `docker-compose --profile split up --build` runs them as
separate containers so they scale and fail independently. This is not the deployment
target — HuggingFace Spaces exposes only port 7860 — but it's how you'd run this on a
host that can expose two ports. See [`docs/scaling.md`](docs/scaling.md) for what running
multiple API workers or replicas actually requires beyond this split.

---

## Environment Variables

| Variable | Required | Description |
|----------|----------|-------------|
| `OPENROUTER_API_KEY` | Yes | From openrouter.ai/keys. Only free models are ever called. |
| `TAVILY_API_KEY` | Optional | Turns on web search. Free plan: 1,000 credits a month, 1 per search. |
| `FINSIGHT_API_KEY` | Optional | When set, `/analyze*` requires an `X-API-Key` header. Unset = auth disabled (fail-open, logged at startup). |
| `LANGFUSE_PUBLIC_KEY` | Optional | From cloud.langfuse.com. Enables LLM call tracing. |
| `LANGFUSE_SECRET_KEY` | Optional | From cloud.langfuse.com. |
| `LANGFUSE_HOST` | Optional | Defaults to `https://cloud.langfuse.com`. |
| `PRIMARY_MODEL` | Optional | Empty by default. One `:free` model to try before the tested lists. Any other model stops startup; `openrouter/free` is treated as empty, because it is always the last try. |
| `RISK_MODELS`, `SYNTHESIS_MODELS` | Optional | JSON lists that replace the tested order in `src/utils/config.py`. `:free` models only. |
| `EVAL_MODEL` | Optional | The one model evaluations use, with no fallback. |
| `REPORTS_DIR` | Optional | Finished reports. Defaults to `./data/reports`; `/data/reports` in Docker. |
| `OPENROUTER_BASE_URL` | Optional | Defaults to `https://openrouter.ai/api/v1`. |
| `CHROMA_PERSIST_DIR` | Optional | Defaults to `./data/chroma_sections`; `/data/chroma_sections` in Docker. An older `.env` that says `./data/chroma` keeps using the old index: change it. |
| `SEC_USER_AGENT` | **Required** for EDGAR | `"<App> <your email>"`. SEC's policy asks for a real contact; there is no default. |
| `LOG_LEVEL` | Optional | Defaults to `INFO`. |
| `API_URL` | Optional | Read by the Streamlit UI. Defaults to `http://localhost:8000`; set to `http://api:8000` by the `split` compose profile. |
| `RAGAS_JUDGE_PROVIDER` | Optional | `openrouter` (default) or `ollama`. |
| `MAX_ANALYSES_PER_DAY` | Optional | Uncached analyses allowed per UTC day across all visitors (default 40). Protects the shared free LLM quota. |
| `RAGAS_JUDGE_MODEL` | Optional | Defaults to `nvidia/nemotron-3-ultra-550b-a55b:free` (validated by `trust_eval judge-check`). Independent of the report models. |
| `RAGAS_MAX_SAMPLES` | Optional | `0` = all. Caps a run under free-tier daily limits. |

The remaining RAGAS knobs — per-metric thresholds, judge timeout, worker count, and the
Ollama model and base URL — are defined with their defaults in
[`src/utils/config.py`](src/utils/config.py). `MAX_AGENT_ITERATIONS`, `RISK_THRESHOLD`
and the time limits (`REPORT_DEADLINE_S` and the `LLM_*` settings) live there too.

---

## Roadmap

- [x] RAGAS evaluation pipeline with a pass/fail threshold gate (`make eval`,
  configurable judge backend: local Ollama or OpenRouter)
- [x] Deterministic product-evaluation gate wired into GitHub Actions
  (`.github/workflows/eval.yml`, scheduled daily)
- [x] Background job API for clients that cannot hold a long connection
- [x] Per-company response cache keyed on filing date
- [ ] Close the `citation_attribution` gate (0.8182 against a 0.90 threshold) by
  removing the `"System fallback"` placeholder risk a degraded run emits
- [ ] Measure `signal_stability` on a tier that reliably completes two clean runs
- [ ] Streaming responses so the UI updates in real time as each agent completes
- [ ] Multi-company comparison mode (portfolio-level analysis)
- [ ] Support for international filings (BSE India, LSE, TSX)
- [x] Wire `MAX_AGENT_ITERATIONS` and `RISK_THRESHOLD` through to the conditional edge
- [ ] Make the job-store TTL sweep actually run, so finished jobs expire on the hour
  rather than at process restart
- [ ] Shared job/cache store so the API can run more than one worker

---

## Known Constraints

- **`citation_attribution` is currently failing its gate** at 0.8182 against 0.90, and
  `signal_stability` is unmeasured. Both are reported as such rather than smoothed over;
  see Evaluation above.
- **The investment signal is experimental and not stable.** In six uncached runs on
  2026-12-29, on the same filing and at temperature 0, JPMorgan got BUY three times and HOLD
  three times. No signal has been checked against real outcomes. The page, the PDF and the API say so
  beside every signal. Not investment advice.
- The job store, response cache, and rate limiter are **in-process dicts**: correct only
  under a single uvicorn worker, lost on restart, and per-replica if scaled out. This is
  the documented ceiling of the single-container deployment, not an oversight.
- `FINSIGHT_API_KEY` **fails open when unset**. That is safe only because the deployed
  Space publishes port 7860 only. Set it before exposing the API directly.
- **The text of a report is written by AI and can contain mistakes.** The page and the PDF say so beside the summary. Example: a
  live report said Home Depot "operates over 1,250 locations across the U.S., Canada, and Mexico". In the 10-K that is
  its SRS business, in the U.S. and Canada; Home Depot has 2,359 stores. No check here catches such a mix-up.
- Some key figures are "not available" although the 10-K has them: the company files them under a label the app does not
  know, or the labels do not settle which one is the total. Net income is missing for Ford and Caterpillar, for example.
- Exact financial figures (revenue, margins) come from EDGAR XBRL, **not** RAG over
  the 10-K text — so numeric questions are answered by the data path, not retrieval.
- RAGAS scores are noisy on free judges; the deterministic retrieval and product
  metrics are the reliable signal. The RAGAS numbers are supplementary.
- **Web items are not verified.** The code checks that a page says it, not that it is true. In the last test 1 of 8 planted
  orders was followed and 7 of 8 false claims got through, all labelled, all in the web section only. The date of an
  item is the model's choice among the dates on the page and can be another one, such as the end of a quarter.
- The free search plan has 1,000 credits a month, enough for 250 to 500 new reports.
- A report with web facts is written again after 7 days; others stay until the next 10-K.
- Free LLMs on OpenRouter are slow under load and daily-capped — a full RAGAS run may
  need the local Ollama judge or a cap (`RAGAS_MAX_SAMPLES`). 18 uncached
  local reports on 2026-12-29 took 12 to 38 seconds. A report that cannot finish ends after
  about 160 seconds with a clear error or a labelled saved sample.
- Streamlit is launched with `--server.enableXsrfProtection=false` and CORS
  disabled (`start.sh`). This was a deliberate tradeoff to let the Streamlit
  UI call the FastAPI backend inside the same single-container deployment
  without fighting Streamlit's same-origin assumptions — not something to
  carry into a multi-origin or multi-tenant deployment unchanged. If this
  moves beyond a single trusted container, re-enable both and front the pair
  with a reverse proxy that terminates CORS properly instead.

---

## Author

**Manoj Mareedu**
AI/ML Engineer and Data Scientist
[![LinkedIn](https://img.shields.io/badge/LinkedIn-Connect-0077B5?style=flat&logo=linkedin)](https://linkedin.com/in/manojmareedu)
[![GitHub](https://img.shields.io/badge/GitHub-Follow-181717?style=flat&logo=github)](https://github.com/ManojMareedu)

---

## License

MIT — see [LICENSE](LICENSE)

---

> This project is built entirely on free, open-source tools. Total infrastructure cost: $0.
