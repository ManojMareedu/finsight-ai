# Which free models write the reports

Measured on 2026-12-29 with `src/evaluation/model_bench.py`: five models, both model steps,
the same saved inputs for five companies (Apple, JPMorgan, Pfizer, Coca-Cola, Ford), three
runs each. 150 requests, one try per call, no fallback.

| Step | Model | Valid | Quotes found in the filing | Median time | Slowest valid | Within limit | Failures |
|---|---|---|---|---|---|---|---|
| risk | `nvidia/nemotron-3.5-super-vl:free` | 15/15 | 54/56 (96%) | 5 s | 13 s | 15/15 | none |
| risk | `nvidia/nemotron-3.5-lightning:free` | 15/15 | 47/58 (81%) | 6 s | 15 s | 15/15 | none |
| risk | `google/gemma-4-26b-a4b-it:free` | 0/15 | none | n/a | n/a | 0/15 | RateLimitError x15 |
| risk | `nvidia/nemotron-3-nano-omni-30b-a3b-reasoning:free` | 15/15 | 52/57 (91%) | 7 s | 16 s | 15/15 | none |
| risk | `google/gemma-4-31b-it:free` | 1/15 | 3/3 (100%) | 7 s | 7 s | 1/15 | RateLimitError x14 |
| synthesis | `nvidia/nemotron-3.5-super-vl:free` | 15/15 | 54/54 (100%) | 14 s | 25 s | 15/15 | none |
| synthesis | `google/gemma-4-26b-a4b-it:free` | 1/15 | 3/3 (100%) | 18 s | 18 s | 1/15 | RateLimitError x14 |
| synthesis | `google/gemma-4-31b-it:free` | 1/15 | 3/3 (100%) | 22 s | 22 s | 1/15 | RateLimitError x14 |
| synthesis | `nvidia/nemotron-3-nano-omni-30b-a3b-reasoning:free` | 15/15 | 54/54 (100%) | 15 s | 24 s | 15/15 | none |
| synthesis | `nvidia/nemotron-3.5-lightning:free` | 9/15 | 31/31 (100%) | 20 s | 48 s | 8/15 | ValidationError x6 |

- **Valid** means complete JSON in the shape the step needs.
- **Quotes found** means eight words in a row of the citation stand in the filing text the
  model was given. In synthesis the model only has to copy citations it receives.
- **Within limit** counts valid answers inside the 40 s the app allows one model.

## The order, and why

- **Risk:** Super VL, Nano Omni, Lightning, Gemma 31B. The first three were always valid and are
  ordered by real quotes (96%, 91%, 81%).
- **Synthesis:** Super VL, Nano Omni, Gemma 31B, Gemma 26B, Lightning. Lightning broke the report
  format in 6 of 15 runs, so it goes last.
- **Gemma** was refused by its provider in 57 of 60 calls (429). It stays as a backup because a
  refusal takes under a second and it is the only provider here other than NVIDIA.
- **Evaluations** use Super VL alone (`EVAL_MODEL`), with no fallback.

## Hidden reasoning is off

One real risk prompt per model, 8,192 tokens allowed:

| Model | Default | Low effort | Off |
|---|---|---|---|
| Super VL | 57 s | 44 s | 6 s, 4/4 quotes real |
| Nano Omni | over 70 s | over 60 s | 9 s, 5/5 |
| Lightning | over 70 s | over 60 s | 14 s, 3/3 |

Models that do not allow it off (Flint 1.1, GLM 5.3, Intellect 4) were left out.

## Not tested

- Particle 1 was refused (429) at each try. Nemotron 3 Ultra answered 404 at each try, although
  the model list still shows it. ToolCall and LFM 1.7B were not tried: one is built for
  tool calls, the other is very small.

## Limits

- One evening, five companies. Free capacity changes by the hour, so the Gemma rows describe
  that evening, not the models.
- The saved risks that synthesis starts from were written by Super VL, which may favour it a
  little there.
- Ford's saved prompt said net income $5.88B, the figure of 2024; the runs above were made with it. It was corrected to
  $-8.18B on 2026-12-31 and the runs were not repeated. No column of the table depends on that figure.
- Writing quality was not scored, and no free judge model has passed our calibration. One thing
  seen by eye: Lightning gave Pfizer a fiscal year ending 30 November; it ends 31 December.
- The three leading models share one provider. If NVIDIA's free tier stops, the app depends on
  Gemma, `openrouter/free` and saved samples.

## Repeat it

```bash
python -m src.evaluation.model_bench capture     # new inputs (about 5 requests)
python -m src.evaluation.model_bench run --runs 3 --models <a:free>,<b:free>
python -m src.evaluation.model_bench table
```

A new model goes into `src/utils/config.py` only after this test. The daily list check can
remove a model but never adds one.
