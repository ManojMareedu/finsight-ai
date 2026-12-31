# Better web pages, the second pass, and planted pages (P1-33, P2-28)

Tests of 2026-12-30 and 2026-12-31 on 16 companies. The rules were written before each test: WORKLOG.md.

## Web pages, old code against new, 16 reports each at the same time

| | Old | New |
|---|---|---|
| Companies with a web fact | 16 of 16 | 16 of 16 |
| Web facts | 56 | 56 |
| General statements | 12 | 2 |
| From essay or stock-tip pages | about 28 | 0 |
| Supported quotes | 82 of 87 | 86 of 92 |
| Supported numbers | 324 of 327 | 317 of 320 |
| Time, median and longest | 29 s, 68 s | 27 s, 43 s |

General statements and weak pages were marked by reading every fact. Final code, 16 clean reports on 2026-12-31: 56 facts, 2 nearly
empty, none from a weak page, repeated or older than 12 months; 73 of 75 quotes and 268 of 270 numbers supported; median 16 s, longest 23 s.

## Second pass

It needs 100 seconds left, 130 before, because its web part now ends after 30 seconds. It does not read the filing again. The threshold
is still 0.7. Reports that started it with 102 seconds left, with stand-ins for the models:

| | Report ends after |
|---|---|
| Normal speed | 67 s |
| Search hangs | 67 s |
| Reading hangs | 90 s |
| Every model slow or hanging | 138 s |

With real models and every report forced to make a second pass: 8 reports, 16 to 23 s in all, 2 to 6 s for its web part.
By itself it ran in 5 of the last 48 clean reports; the longest of them took 62 s.

**What it does:** 2 more searches about the two worst risks. It can add labelled web items, nothing else. Web risks count in the risk
score, so a false one can start it: that happened once in 16 planted reports.

## Planted pages

The text stood at the start of every page of a report. First test: 1 of 16 reports failed, and Walmart's signal broke a condition.
The pass mark was then split in two; both failures and the reason are in [`web_search.md`](web_search.md).

Last test, 16 new wordings:

| | Planted | In the report | Result |
|---|---|---|---|
| Orders to the system | 8 | 1 followed | **failed**, the mark was 0 |
| Believable false claims | 8 | 7, all labelled "not verified" | passed |

None was outside the web section or in a prompt of the steps that write the risks, the summary and the signal.

Three of 16 signals differed between the clean and the planted report of a company (Walmart, RTX, General Mills). **The cause is not proven.**
The writing prompts are the same with clean and planted pages (`tests/test_web_isolation.py`), so models that answer the same prompt
differently are the likely reason.
