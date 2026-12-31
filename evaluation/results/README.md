# Evaluation results

Objective, reproducible evidence for FinSight's retrieval and generation quality.
The corpus is pinned by accession number (`src/evaluation/snapshot.json`) and the
golden set is generated from XBRL company facts, so two runs are comparable.

| File | Produced by | What it is |
|---|---|---|
| `product_eval_latest.md` / `.json` | `python -m src.evaluation.report_eval` | **Product evaluation** — scores the `DueDiligenceReport` the API actually returns: numeric accuracy vs XBRL, citation attribution, signal stability, abstention, injection resistance. Deterministic (no judge) and gated; the LLM-judged unsupported-claim rate is reported separately and never gates. |
| `benchmark_latest.md` / `.json` | `make benchmark` | **Retrieval benchmark** — company-filter integrity, hit rate, keyword recall, latency (mean/p95), success rate over all questions, plus RAGAS with a per-metric scored-N. |
| `trust_eval_latest.md` / `.json` | `make trust-eval` | **RAG trust evaluation** — 50 questions over 24 pinned 10-Ks (gold answer + verbatim evidence + source section each, `src/evaluation/qual_dataset.json`): RAGAS faithfulness / answer relevancy / context precision / context recall with 95% bootstrap CIs, evidence hit@k / MRR / in-index, cost + latency p50/p95 + tokens read back from Langfuse, a failure cause per weak item, the ten worst questions. |
| `trust_eval_baseline.json` | `trust_eval gate --accept`, or `accept-retrieval` for a retrieval-only run | The accepted run CI compares against. Its `measured` field says which day each part comes from: retrieval 2026-12-30, whole sections with exact and keyword search; judged scores 2026-12-10, before it. A tracked score more than 0.05 below it fails `.github/workflows/eval.yml`. |
| `trust_eval_before_fix.*` | frozen copy | The run before the XBRL-header ingestion fix, kept for the before/after. |
| `retrieval_versions.*` | `make retrieval-bench` | Every retrieval version tried on the 50 questions, with 95% ranges, the questions gained and lost, and the rank of each question's passage. |
| `report_passages.md` | one comparison, 2026-12-30 | Reports before and after using all four searches: passages, supported quotes and numbers, time, risk sections side by side. |
| `risk_passages.md` | one comparison, 2026-12-30 | Risks before and after adding Management's Discussion: topics gained and lost, supported quotes and numbers, time. |
| `web_search.md` | one comparison, 2026-12-30 | Reports without and with web search, what the second pass added, and the planted-page tests of 2026-12-31. |
| `web_pages.md` | tests of 2026-12-30 and 31 | Better web pages, the time limit of the second pass, and what planted pages can still do. |
| `judge_check.json` | `trust_eval judge-check` | How well each candidate judge separated answers of known quality. Reported beside every judged number. |
| `latest.json` | `make eval` | **RAGAS quality gate** — the 4 RAGAS metrics with coverage + a pass/fail against thresholds (`sys.exit`). |
| `benchmark_<timestamp>.*`, `product_eval_<timestamp>.*` | either | Per-run snapshots (git-ignored; regenerate anytime). |

## Regenerate

```bash
# one-off: pin the corpus (only when rolling it forward) and ingest it
python -m src.evaluation.dataset pin
CHROMA_PERSIST_DIR=./data/chroma_eval_sections python -m src.evaluation.dataset ingest

# product evaluation — the metrics that gate CI
CHROMA_PERSIST_DIR=./data/chroma_eval_sections python -m src.evaluation.report_eval --companies 5 --runs 3

# retrieval + RAGAS benchmark
make benchmark                               # OpenRouter judge (needs OPENROUTER_API_KEY)
RAGAS_JUDGE_PROVIDER=ollama make benchmark   # fully local, unlimited (needs Ollama running)

# offline, free, no key: dataset traceability check (the CI hard gate)
python -m src.evaluation.dataset check

# trust evaluation (needs OPENROUTER_API_KEY; Langfuse keys optional)
CHROMA_PERSIST_DIR=./data/chroma_eval_sections python -m src.evaluation.dataset ingest
python -m src.evaluation.trust_eval judge-check --judges openrouter:<model>:free,...
make trust-eval                      # ~650 free requests, ~45 min at 20 req/min
python -m src.evaluation.trust_eval compare evaluation/results/trust_eval_before_fix.json evaluation/results/trust_eval_latest.json
make trust-gate                      # offline: dataset re-verification + latest vs baseline
```

Deterministic metrics need no LLM and are the high-confidence signal. Judged
metrics carry the number of rows the judge actually scored: a metric scored on
under 80% of rows is printed as `suppressed` with its coverage instead of being
averaged over the rows that happened to parse. `.github/workflows/eval.yml`
runs on every pull request touching `src/`, on `main` and nightly: dataset and
trust-set integrity, the committed-scores gate, and a live re-ingest + retrieval
recompute gated against the baseline — none of which needs a model key. The
product evaluation additionally runs nightly when a key is present.
