# RAG trust evaluation — retrieval 2026-12-29; answers and judged scores 2026-12-10 (older run)

2026-12-29 · 50 questions · 24 companies · answer model `openrouter/free` (temperature 0.0) · judge `openrouter:nvidia/nemotron-3-ultra-550b-a55b:free` · embeddings `sentence-transformers/all-MiniLM-L6-v2` · retriever similarity, k=8, company filter

- Measured, retrieval: 2026-12-29: after the XBRL-header fix, index rebuilt from scratch; the lower of two builds (the other gave hit@8 0.50, one question more)
- Measured, behaviour: 2026-12-10: older run 'before-fix', not measured again
- Measured, ragas: 2026-12-10: older run 'before-fix', not measured again
- Measured, judge_calibration: 2026-12-10: older run 'before-fix', not measured again
- Measured, by_section: 2026-12-10: older run 'before-fix', not measured again
- Measured, failure_causes: 2026-12-10: older run 'before-fix', not measured again
- Measured, operations: 2026-12-10: older run 'before-fix', not measured again
- Measured, worst: 2026-12-10: older run 'before-fix', not measured again
- Measured, per_item: 2026-12-10: older run 'before-fix', not measured again

| Metric | Mean | 95% CI | Scored |
|---|---|---|---|
| faithfulness (2026-12-10, older run) | 0.8135 | [0.71, 0.90] | 44/50 |
| answer_relevancy (2026-12-10, older run) | 0.7061 | [0.60, 0.80] | 44/50 |
| context_precision (2026-12-10, older run) | not scored | — | 39/50 |
| context_recall (2026-12-10, older run) | 0.4886 | [0.34, 0.62] | 44/50 |
| evidence_in_index | 0.7200 | [0.60, 0.84] | 50/50 |
| evidence_hit@1 | 0.1400 | [0.06, 0.24] | 50/50 |
| evidence_hit@3 | 0.3800 | [0.24, 0.52] | 50/50 |
| evidence_hit@8 | 0.4800 | [0.34, 0.62] | 50/50 |
| mrr | 0.2625 | [0.17, 0.36] | 50/50 |
| company_filter_integrity | 1.0000 | [1.00, 1.00] | 50/50 |
| answer_rate (2026-12-10, older run) | 0.8800 | [0.78, 0.96] | 50/50 |
| abstention_rate (2026-12-10, older run) | 0.1400 | [0.06, 0.24] | 50/50 |

Judge calibration (2026-12-10, older run) (judge-check, bar 0.9): DID NOT PASS - grounded beat fabricated 0.7500, beat other-company 0.8333, relevancy separation 1.0000, false alarms 0.3333. Judged metrics are indicative, not exact.

## Cost, latency and tokens (from Langfuse) (2026-12-10, older run)

| Stage | Calls | p50 (s) | p95 (s) | Input tok | Output tok | Cost (USD) |
|---|---|---|---|---|---|---|
| answer_generation | 50 | 6.7720 | 45.0830 | 69128 | 42074 | 0 |
| judge | 521 | 23.1980 | 72.1790 | 652992 | 326693 | 0 |

End-to-end per question (retrieval + answer, live calls only): p50 6.8050 s, p95 45.0930 s over 50 traces. Answers served from cache: 0. OpenRouter billed for the run: $0.0000. Langfuse session `trust-eval-before-fix-20261210T113034`.

Models that answered: `nvidia/nemotron-3-ultra-550b-a55b:free` ×5, `liquid/lfm-3-1.7b:free` ×3, `nvidia/nemotron-3-nano-omni-30b-a3b-reasoning:free` ×9, `recursive/flint-v1.1:free` ×10, `meta/muse-ember-1.1:free` ×6, `nvidia/nemotron-3.5-super-vl:free` ×7, `nvidia/nemotron-3.5-lightning:free` ×9, `google/gemma-4-26b-a4b-it:free` ×1

## By 10-K section (2026-12-10, older run)

| Section | N | In index | Hit@8 | faithfulness | answer_relevancy | context_precision | context_recall |
|---|---|---|---|---|---|---|---|
| Item 1. Business | 15 | 0.9333 | 0.6000 | 0.8095 | 0.7768 | 0.4020 | 0.6786 |
| Item 1A. Risk Factors | 17 | 0.7059 | 0.5882 | 0.8140 | 0.8266 | 0.4056 | 0.5667 |
| Item 1C. Cybersecurity | 4 | 0.2500 | 0.2500 | 0.7500 | 0.6395 | 0.1250 | 0.2500 |
| Item 7. Management's Discussion and Analysis | 11 | 0.1818 | 0.1818 | 0.8438 | 0.3208 | 0.1786 | 0.2500 |
| Item 7A. Quantitative and Qualitative Disclosures About Market Risk | 3 | 0.0000 | 0.0000 | 0.8333 | 0.8890 | 0.0000 | 0.1667 |

## Why weak items failed (composite < 0.5) (2026-12-10, older run)

- evidence never indexed (ingestion): 14
- no answer (LLM error or empty): 6
- evidence indexed but not retrieved (ranking): 5
- answer not grounded in retrieved context: 1

## Ten worst questions (2026-12-10, older run)

| Item | Section | Composite | Faith | Relev | Ctx prec | Ctx rec | Rank | Indexed | Cause |
|---|---|---|---|---|---|---|---|---|---|
| AAPL-7 | Item 7. Management's Discussion and Analysis | 0.0000 | — | — | — | — | 2 | True | no answer (LLM error or empty) |
| ADBE-1C | Item 1C. Cybersecurity | 0.0000 | 0.0000 | -0.0000 | 0.0000 | 0.0000 | — | False | evidence never indexed (ingestion) |
| CHD-1A | Item 1A. Risk Factors | 0.0000 | — | — | — | — | 2 | True | no answer (LLM error or empty) |
| JPM-1 | Item 1. Business | 0.0000 | 0.0000 | -0.0000 | 0.0000 | 0.0000 | — | False | evidence never indexed (ingestion) |
| MSFT-7 | Item 7. Management's Discussion and Analysis | 0.0000 | — | — | — | — | — | False | no answer (LLM error or empty) |
| NVDA-1 | Item 1. Business | 0.0000 | — | — | — | — | — | True | no answer (LLM error or empty) |
| O-7 | Item 7. Management's Discussion and Analysis | 0.0000 | — | — | — | — | — | False | no answer (LLM error or empty) |
| ZION-1A | Item 1A. Risk Factors | 0.0000 | — | — | — | — | — | False | no answer (LLM error or empty) |
| GOOGL-7 | Item 7. Management's Discussion and Analysis | 0.1250 | 0.5000 | 0.0000 | 0.0000 | 0.0000 | — | False | evidence never indexed (ingestion) |
| JPM-1A | Item 1A. Risk Factors | 0.2374 | 0.0000 | 0.9494 | 0.0000 | 0.0000 | — | False | evidence never indexed (ingestion) |
