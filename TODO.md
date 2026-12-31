# TODO — FinSight AI Backlog

Prioritized backlog. Source of truth for "what's next". Ordered **P0 → P2**.
When you complete an item, check it off and append a WORKLOG.md entry. Add
follow-ups you discover as new items.

Legend: **P0** = broken / blocking · **P1** = correctness, debt, must-do-soon ·
**P2** = hygiene, enhancements, roadmap.

Last reviewed: **2026-12-29**. Phase 1 (a demo that reliably finishes a report) is merged in
PR 25 and has been live since 2026-12-29.

## Phase 2, better retrieval (branch `retrieval`)

Done 2026-12-30: 0.92 in the top 8, from 0.52. Table and limits: README, Evaluation; WORKLOG.

Next candidates: signal stability (P1-26), a test
on more companies, dependency projects (P2-8, P2-21, P2-22), new features (P2-5), a page redesign.

---

## P0 — Broken / blocking (do these first)

- [x] **P0-1 · CI is red on `main`.** ~~`ruff check src` fails with 6 errors, all in
  `src/evaluation/ragas_eval.py`.~~ **DONE 2026-07-14:** 4 auto-fixed, 2 E501 long
  lines wrapped via implicit string concatenation. `ruff check src` now exits 0;
  `mypy`/`pytest` still green.

- [x] **P0-2 · Retrieval path bug breaks RAG in Docker/HF.**
  ~~`src/rag/retriever.py` hardcoded `persist_directory="./data/chroma"`, ignoring
  `settings.chroma_persist_dir`.~~ **DONE 2026-07-14:** `get_retriever` now reads
  `get_settings().chroma_persist_dir`. Verified at runtime: wrote docs to a
  non-default temp dir via ingestion's low-level path, retrieved 3/3 through
  `retrieve_context` (pre-fix would return 0).

- [x] **P0-3 · Dockerfile HEALTHCHECK hits the wrong path.**
  ~~`Dockerfile` probed `/api/v1/health`; real route is `/health`.~~ **DONE
  2026-07-14:** corrected to `/health`. Verified in-process with TestClient:
  `/health` → 200, `/api/v1/health` → 404.

## P1 — Correctness, tech debt, must-do-soon

- [x] **P1-1 · Local dev environment.** **DONE 2026-07-14 (reclassified after
  verification):** the venv is **not** broken for running gates — `mypy`, `black`,
  `ruff`, and `pytest` all run via `.venv/bin/python -m <tool>`. Only the
  console-script shebangs are stale (they point at an old space-containing path).
  Recreating as 3.11 is impossible here (`python3.11` is not installed; the venv is
  3.12) and would destroy working infra, so it was **not** recreated. ENGINEERING_GUIDE.md §3
  already prescribes the `python -m` invocation. mypy targets 3.11 semantics via
  config regardless of the 3.12 interpreter.

- [x] **P1-2 · Establish real test coverage.** **DONE 2026-07-14:** added 30
  network-free unit tests (suite now 31, was 1). `tests/test_data_fetchers.py`
  (ticker resolution, `_fmt_large`/`_parse_fmt_large` round-trips, `_latest_annual`
  incl. GAAP concept-switch, `_revenue_growth`, and the net-income>revenue and
  >100% gross-margin sanity checks via mocked HTTP), `tests/test_llm_client.py`
  (`_normalize_messages` folding + non-mutation), `tests/test_risk_agent.py`
  (score derivation, severity normalization, fenced-JSON, fallback; LLM mocked),
  `tests/test_schemas.py` (confidence bounds, enum + min-length validation). All
  HTTP/LLM mocked. `ruff`/`mypy`/`pytest` green.

- [x] **P1-3 · De-duplicate request/response schemas.** **DONE 2026-07-14:**
  deleted the route-local `AnalyzeRequest`/`AnalyzeResponse` in `analyze.py`; it now
  imports both from `src.models.schemas`. Side benefit: request validation
  (`min_length=2`) is now enforced (verified: short name → 422) and the response
  `report` is the typed `DueDiligenceReport` (dict output coerces cleanly).

- [x] **P1-4 · Config drift on the model name.** **DONE 2026-07-14:** standardized
  on `meta-llama/llama-3.3-70b-instruct:free` (a concrete free slug — keeps the
  default $0, unlike `openrouter/auto` which can route to paid, and unlike the
  invalid `openrouter/free`). `config.py` default + `.env.example` + README env
  table now agree. **⚠️ Action for owner:** the local/deploy `.env` (gitignored)
  still has `PRIMARY_MODEL=openrouter/free`; update it to the free slug above if
  `openrouter/free` isn't valid on your OpenRouter account.

- [x] **P1-5 · RAGAS eval judge de-hardwired + gated.** **DONE 2026-07-14
  (partial; CI wiring split to P1-5b).** The judge LLM is no longer hardwired to
  `ChatOllama("llama3.2")`: `_build_judge_llm(settings)` selects
  `RAGAS_JUDGE_PROVIDER` = `ollama` (default, local) or `openrouter` (reuses the
  free model) — both free. Thresholds moved to settings
  (`ragas_faithfulness_min`/`ragas_answer_relevancy_min`); `run_evaluation` returns
  a `passed` bool and the CLI exits non-zero on failure, so `make eval` is a real
  gate. Documented as manual/local (README roadmap + config comments). mypy/ruff
  clean; both backends verified to construct offline.

- [x] **P1-5c · RAGAS returned NaN for all metrics — the NaN bug itself is fixed
  (2026-07-14), the quality gate is NOT passing.** Full RCA in WORKLOG (dep drift
  `langchain-core` 1.x; judge unreachable/weak-JSON; RAGAS parses only the
  `ChatOpenAI` path not `ChatOllama`; free-tier 50 req/day cap; NaN written
  silently). Fixes: pin `langchain-core`, dedicated `ragas_judge_model`, local
  judge via Ollama `/v1`, fail-loud NaN guard, `RunConfig` timeout,
  `ragas_max_samples`. Rerun computes all 4 metrics (no NaN) — but the last
  recorded run (N=3, commit 307de80) had `context_precision: 0.11` and
  `"passed": false`. That artifact (`evaluation/results/latest.json`) has been
  removed from the repo since it was a stale failing run being read as a green
  checkmark; `make eval` regenerates it. **There is no passing run of this gate
  on record — do not mark this done until one exists.**

- [x] **R2 · Comprehensive benchmark harness — DONE 2026-07-15.**
  `src/evaluation/benchmark.py` (`make benchmark`): deterministic retrieval
  precision@k / recall / latency (mean,p95) / success rate over all questions +
  RAGAS (capped), with per-metric documentation, writing timestamped JSON+MD to
  `evaluation/results/`. Latest gpt-oss run: precision@8 1.0, recall 0.79, success
  10/10, faithfulness 0.83. Commits 118ad33, 7bcf3aa. See WORKLOG 2026-07-15.

- [x] **R3 · Docker build + deployment — VERIFIED 2026-07-15.** Started the Docker
  daemon and built both images: `docker/Dockerfile.ui` (CI) and the root
  `Dockerfile` (HF deploy, bakes the embedding model) — both build clean. Ran the
  root image: `/health` → `{"status":"ok"}` and Docker `HEALTHCHECK` reports
  `healthy` (confirms the `/health` path fix works in a real container). App imports
  cleanly inside the image.

- [x] **R1 · Retrieval-quality optimization — DONE 2026-07-15.** Benchmark-validated
  via a deterministic golden-set diagnostic + RAGAS. Kept: retriever
  MMR(k6,fetch_k20,λ0.7) → similarity(k8); ingestion max_chars 50k → 150k. Reverted
  (measured worse/no gain): chunk sizes 500/700, max_chars 300k. Before→after:
  company_precision@k 0.8167→0.9625, gt_keyword_recall 0.6081→0.7942, RAGAS
  faithfulness 0.8333→1.0000. Commit 3e334d8. See WORKLOG 2026-07-15.

- [x] **P1-5d · Full-set benchmark with the capable judge.** CLOSED 2026-12-29, replaced by the
  50-question trust evaluation (P1-12); the judge it names is no longer free. Original note: The N=3 run used a
  weak local judge (gemma4) because the OpenRouter free daily cap (50/day) was
  exhausted; scores are conservative/noisy. Rerun the full 10-item set with
  `RAGAS_JUDGE_PROVIDER=openrouter` / `openai/gpt-oss-20b:free` after the quota
  resets (validation on 1 sample gave 1.0/0.924/1.0/1.0), or with a stronger local
  judge that fits RAGAS's timeout. Also revisit the P1-4 answer-gen default —
  `openrouter/free` is in fact a valid, working slug.

- [x] **P1-12 · 50-question 10-K trust evaluation — DONE 2026-12-10.**
  `src/evaluation/trust_eval.py` + `qual_dataset.json` (gold answer, verbatim
  evidence, 10-K section per item), RAGAS ×4, Langfuse cost/latency/tokens, failure
  causes, before/after for the XBRL-header fix, CI regression gate. See WORKLOG
  2026-12-10 and README "RAG trust evaluation".

- [x] **P1-13 · Answers from `openrouter/free` are a model lottery.** DONE 2026-12-29: tested
  fallback chain (`docs/model-selection.md`); empty and cut-off answers count as failures. The
  empty-answer rate on the 50 questions has not been re-measured (needs a judged-size run).

- [x] **P1-14 · Ingestion truncates the 10-K at 150k characters.** After the
  XBRL-header fix, 14/50 trust-set evidence spans (mostly Item 7 MD&A, 7A, 1C) are
  still never indexed. Ingest by section (Items 1, 1A, 1C, 7, 7A in full) instead of
  a character prefix; gate it on `evidence_in_index` and `evidence_hit@8`. DONE 2026-12-30: 0.98.

- [x] **P1-15 · Ranking misses evidence that is indexed.** In-index 0.72 vs hit@8
  0.48 after the fix: ~12 questions have their evidence in Chroma but not in the
  top 8 (MiniLM, pure dense). Try hybrid BM25 + dense or a reranker; gate on MRR.
  DONE 2026-12-30: BM25 + dense, 0.92 in the top 8.

- [ ] **P1-16 · No free judge passes calibration.** Nemotron Ultra ranks a grounded
  answer above the same answer with one planted fabrication only 75% of the time
  and flags 1/3 of true answers. Re-run `trust_eval judge-check` when new free
  models appear; RAGAS numbers stay "indicative" until one passes 0.9.

- [x] **P2-6 · Remove the unused `langfuse==2.57.0` pin.** DONE 2026-12-10 (dropped with the dependency pinning; image build verified). Tracing now uses OTLP
  over `requests` (Langfuse Cloud removed the SDK's APIs on 2026-11-16). Drop the
  pin with a verified `docker build` (Docker was not running on 2026-12-10).

- [x] **P2-7 · Re-ingest existing Chroma stores.** DONE: local store rebuilt 2026-12-10; the
  Space has no permanent storage, so its store started empty at the deploy of 2026-12-29. Stores built before the
  XBRL-header fix keep junk chunks (filing_agent only ingests a company once).
  Delete `data/chroma` (or `/data/chroma` on the Space) after deploying the fix.

- [x] **P1-17 · Security audit 2026-12-10 — 3 medium findings fixed.** Cache
  poisoning via `company_ticker`, shared loopback rate-limit bucket, no daily
  quota budget (plus the unvalidated compose port candidate). See README
  "Security" and WORKLOG 2026-12-10.

- [ ] **P2-8 · LangChain group to 1.x, as one later project.** langchain, langchain-core,
  -community, -openai, -text-splitters, -chroma, -ollama and langgraph have to move together:
  none resolves alone. Closes GitHub alerts #3, #8, #12, #22, #23 and #24. FinSight's code
  reaches none of them today (no prompt loading from files, no image token counting, no
  HTMLHeaderTextSplitter, no checkpointer). Rerun `make benchmark` and `make trust-eval` after.
- [ ] **P2-21 · Upgrade ragas on its own** (0.3.0 closes alert #4). It can change the evaluation
  scores by itself, so measure old and new on the same answers before accepting a new baseline.
- [ ] **P2-22 · Upgrade datasets on its own** (5.0.1 closes alert #19). It feeds the evaluation,
  so check that scores do not move. Not in the same change as ragas.
- [ ] **P2-23 · Alert #25 (pillow) has no fix yet.** Kept open; upgrade when one is released.
  #10 (ragas), #15, #16 and #17 (chromadb) also have none, and were dismissed on 2026-12-30
  because the weak code is not used.

- [ ] **P2-9 · (low) LLM text renders as Streamlit Markdown.** Links and images in
  model output stay live (`src/ui/app.py:73-125`); a poisoned web answer could make
  a visitor's browser load a remote image. Render with `st.text` or strip Markdown
  links/images.

- [ ] **P2-10 · (low) Raw exception text in API errors.** `analyze.py` 500/job
  errors and `/health`/`/ready` return `str(e)` (local paths, SEC URLs). Return a
  generic message and log the detail.

- [ ] **P2-11 · (low) Runtime image keeps `build-essential` and `curl`;** Actions
  pinned by tag, not SHA; the HF embedding model download has no pinned revision.
  Multi-stage Dockerfile, SHA-pinned actions, `revision=` on the model.

- [ ] **P2-12 · (low) Detached pipeline threads.** A client timeout/disconnect does
  not cancel the `asyncio.to_thread` run, which keeps spending quota (now bounded by
  the daily budget). Add a global concurrency semaphore.

- [ ] **P2-13 · (low) Streamlit XSRF/CORS disabled; FastAPI `/docs` enabled.** No
  affected action today (no uploads, API not public). Re-enable XSRF if uploads are
  added; disable `/docs` where :8000 is ever published. Also: the audit's deferred
  Chroma write-side unit (check-then-act re-ingest, stale tail chunks on a shorter
  newer filing) needs its own review pass.

- [x] **P1-18 · Wrong company from a loose name match.** DONE 2026-12-29. With no
  ticker, which is how the page always calls the API, "Ford Motor Company" was
  analysed as Toyota and "Coca-Cola" as Coca-Cola Europacific Partners. Valid pairs
  (Coca-Cola + KO) were refused, and Google + TSLA skipped the check. See WORKLOG.

### Code review of PR 12 (2026-12-29): points still open

Fixed ones are checked off in place.

- [x] **P1-19 · Report cache is keyed by typed text, not by company.** DONE: keyed by CIK.
- [x] **P1-20 · Refused requests spend the shared daily budget.** DONE: resolved first.
- [x] **P1-21 · Score gate baseline predates the XBRL-header fix.** DONE: 0.72 in index,
  0.48 in the top 8, and `evidence_in_index` is now gated.
- [x] **P1-22 · Langfuse export blocks the request thread** (up to 15 s per call). DONE.
- [x] **P1-23 · A pinned model repeats the same bad JSON** (retry at temperature 0).
  DONE: bad JSON now goes to a different model.
- [ ] **P1-24 · Product evaluation leaves the pinned corpus.** `report_eval` looks up
  Chroma by SEC title but the snapshot is stored under short names, so it ingests the
  live 10-K over the pinned chunks. Affects evaluation results, not the demo.
- [x] **P1-25 · Trust-eval answers can be credited to the wrong model** when
  `RAGAS_JUDGE_PROVIDER=ollama`. DONE: one `answer_model()` names it everywhere.
- [ ] **P1-26 · The investment signal is not stable.** JPMorgan gave BUY 3 times and HOLD 3
  times in six runs on 2026-12-29 at temperature 0; Microsoft gave BUY, then STRONG_BUY. Measure with `report_eval` before relying on it.
- [ ] **P1-27 · The judge model answers 404.** Nemotron 3 Ultra failed at every try on
  2026-12-29. A judged `trust_eval` run is blocked until a judge is chosen with `judge-check`.
- [ ] **P2-20 · An overrun model call is abandoned, not cancelled.** Its thread lives until
  the provider closes the connection. Stream and close it if threads ever pile up.
- [x] **P1-28 · A rebuild could pick up new, incompatible packages.** DONE 2026-12-29: every
  package is fixed in `requirements.lock`. It took the demo down that day. See WORKLOG.
- [x] **P1-29 · The app downloaded its embedding model at every fresh start.** DONE 2026-12-30:
  the copy in the image was in root's folder, where `appuser` could not find it. See WORKLOG.
- [x] **P2-24 · sentence-transformers 5.6.0** (closes critical alert #18). DONE 2026-12-30: no other
  package changed and retrieval is the same. See WORKLOG.
- [x] **P1-30 · A report uses only one of its four searches.** `filing_agent` keeps the first 8
  passages, which all come from the "revenue" search; the risk agent reads 5 of them. The risk,
  competition and outlook searches are thrown away. Take some from each and measure the reports.
  DONE 2026-12-30: 4.5 supported risk quotes per report, from 2.9 (`report_passages.md`).
- [x] **P1-32 · Web search is off everywhere.** DONE 2026-12-30: basic search, at most 4 per report, read apart from
  the steps that write the signal (`web_search.md`).
- [x] **P1-33 · Better web pages.** DONE 2026-12-31 (`web_pages.md`). The search for risks finds essay and stock-tip sites, and general statements get
  through as facts. Prefer news sites and company pages; drop facts that say the same thing twice.
- [x] **P2-28 · The second pass rarely fits on the Space.** DONE 2026-12-31: kept, with a limit of 30 s; it needs 100 s. Before: it needs 130 of the 150 seconds left after the first pass, and
  storing a new filing takes 10 to 29. It ran in 2 of 48 test reports. Decide if it is worth keeping.
- [ ] **P1-34 · A page can still place a line in the web section.** 1 of 8 planted orders was followed on 2026-12-31, 7 of 8 false
  claims got through. Labelled and kept apart, not solved. No further filter for now (owner's decision).
- [ ] **P2-29 · A false web risk can start the second pass**, because web risks count in the risk score.
- [ ] **P2-30 · The date of a web item can be the wrong one of its page**, such as the end of the quarter.
- [ ] **P2-31 · Exxon Mobil gets `INSUFFICIENT_DATA`.** Its new holding company has not filed a 10-K yet.
- [ ] **P2-32 · "View API Docs" on the demo page links to `localhost`.**
- [x] **P2-27 · Risks can be narrow.** DONE 2026-12-30: 2 passages of Management's Discussion about what got
  worse (`risk_passages.md`). JPMorgan names credit losses again and Pfizer its COVID-19 sales. Some topics
  went away in return (12 gained, 8 lost over 8 companies): the model writes 3 to 6 risks whatever it reads.
- [ ] **P2-34 · `dataset.build_labels` still has the old revenue rule.** The 9 wrong labels and Ford's prompt were corrected by
  hand on 2026-12-31; a new `build` would undo that. The app leaves Zions' revenue out, so a product evaluation that
  includes Zions counts it as a miss.
- [ ] **P2-35 · Figures left out although the 10-K has them:** net income where the company uses another label (Ford,
  Caterpillar, Truist), gross margin where no gross profit is filed, revenue of some banks. See `figures_check.md`.
- [ ] **P2-36 · The report's text can mix up facts of the filing.** Home Depot: SRS's 1,250 locations written as the whole
  company's. The page and the PDF warn about it; nothing checks it.
- [ ] **P2-37 · In the PDF, long texts of the Financial Snapshot run off the right edge** (revenue trend, profitability, debt)
  and the first one is dark on dark. The key figures are fine, and the page shows the texts in full.
- [ ] **P1-31 · Questions in a visitor's own words.** The 50 were written from the passages and share
  words with them. Write a second set that does not, to see what keyword search is really worth.
- [ ] **P2-25 · Sections of Citigroup, Wells Fargo and GE.** Wells Fargo keeps most text in a separate
  exhibit (annual report), which is not downloaded.
- [ ] **P2-26 · `langchain-chroma` is no longer used** by the app. Remove it with P2-8.
- [ ] **P2-14 · `trust_eval run` does not check for missing filings** (`retrieval` does).
- [ ] **P2-15 · `make trust-eval` runs no judge** when `judge_check.json` selected none,
  then overwrites the latest result without judged scores.
- [ ] **P2-16 · An old `.env` with `SEC_EDGAR_USER_AGENT` stops the app at startup**
  (renamed setting, unknown keys are refused).
  Only a `.env` file does this. As a Space secret it is ignored (tested in the container on
  2026-12-29), but it does not replace `SEC_USER_AGENT`, which is required.
- [ ] **P2-17 · Real names are refused by the input pattern:** accented letters, curly
  apostrophes, "Yahoo!"; also an empty ticker string or a leading space.
- [ ] **P2-18 · (low) The 4 KB body limit reads only `Content-Length`,** so a chunked
  request passes it. The API is container-internal on the Space.
- [ ] **P2-19 · (low) `X-Forwarded-For` is trusted with no proxy in front** (docker-compose
  only), so a scripted visitor can choose its own rate-limit bucket.

- [~] **P1-5b · Wire eval into an automated gate + self-contained fixture.**
  **PARTIAL 2026-12-10:** `eval.yml` now runs on every PR touching `src/`: trust-set
  integrity, committed-scores-vs-baseline gate, and a live re-ingest + retrieval
  recompute gate — all key-free. The judged RAGAS rerun stays local (quota).
  Deferred from P1-5. `collect_eval_data` still requires a pre-populated ChromaDB
  (calls `retrieve_context`). To make eval runnable from a clean checkout, seed a
  tiny fixture corpus into a temp Chroma so it doesn't depend on prior ingestion,
  then decide whether/how to gate it (a scheduled job or an opt-in CI job with an
  `OPENROUTER_API_KEY` secret — not the default push CI, to avoid flakiness).

- [x] **P1-6 · Stale/incorrect docstring in `research_agent.py`.** **DONE
  2026-07-14:** docstring + inline comment now say "financial metrics from SEC
  EDGAR (XBRL company facts)" instead of yfinance. yfinance was **not**
  re-introduced.

- [x] **P1-7 · Missing LICENSE file.** **DONE 2026-07-14:** added MIT `LICENSE`
  (© 2026 Manoj Mareedu), matching the README badge/text.

- [x] **P1-8 · README structure section has drifted.** **DONE 2026-07-14:** the
  README referenced a nonexistent `docker/docker-compose.yml` and a `docker-compose
  up` Quick Start that couldn't work. Added a real root `docker-compose.yml` that
  builds the single-container root Dockerfile (both services via `start.sh`, ports
  7860/8000, `.env` env_file, persistent `chroma_data` volume for `/data/chroma`)
  so the documented command works; updated the structure block to match reality
  (`docker/Dockerfile.ui` + root `docker-compose.yml`). Validated with
  `docker compose config`.

## P2 — Hygiene, enhancements, roadmap

- [ ] **P2-1 · Remove stray tracked artifacts.** Only `.hf_rebuild` is left. `apple_report.pdf`
  and `.hf_rebuild` were committed at the repo root. Remove from git (keep `.hf_rebuild`
  out or move under a docs/ sample if intentional).

- [x] **P2-2 · Align CI with the Makefile lint gate.** DONE: CI runs `black --check src tests`. CI runs `ruff` + `mypy` but
  not `black --check`, while `make lint` does. Add `black --check src` to CI so the
  DoD format gate is enforced on every push.

- [ ] **P2-3 · Consolidate the two ChromaDB access patterns.** `ingestion.py` uses
  the raw `chromadb.PersistentClient` with manually computed embeddings, while
  `retriever.py` uses the `langchain_chroma.Chroma` wrapper. **DEFERRED (needs
  owner decision) 2026-07-14:** both paths currently work; unifying them rewrites
  the core RAG **write** path (collection creation with `hnsw:space=cosine`, id +
  metadata handling) and can only be safely validated with a live EDGAR ingestion,
  which isn't possible offline in this loop. Per "don't rewrite working code
  unnecessarily," left for a deliberate, integration-tested change. Recommended
  target: standardize on `langchain_chroma.Chroma` for both, then ingest a real
  company end-to-end and diff retrieval output before/after.

- [x] **P2-4 · Resilience for external calls.** DONE 2026-12-29: retry with backoff, a report cache
  and the model fallback chain now exist. **2026-07-14:** cached the
  SEC `company_tickers.json` fetch via `_get_edgar_tickers` (`lru_cache`) — it was
  re-downloaded (~1MB+) on every `get_company_cik`, which runs 3+ times per
  analysis; now one download per process (verified by test: 3 lookups → 1 fetch;
  fetch errors are not cached, so it retries). **Remaining:** retry/backoff on
  transient EDGAR/LLM failures, and a per-company report/response cache (the
  roadmap caching item).

- [ ] **P2-5 · Roadmap features** (from README, unstarted): streaming responses to
  the UI, multi-company comparison mode, international filings, risk-change email
  alerts, caching layer.

---

### Notes
- The Definition of Done and quality-gate commands live in **ENGINEERING_GUIDE.md** §4–5.
- P1-1 (fix venv) is a practical prerequisite for confidently closing anything
  that must pass `mypy`/`black` locally.
