# Key figures against the statements printed in the 10-K, 2026-12-31

`python -m src.evaluation.figures_check --list first|second|third --before 1ad0dd0`. SEC data only, no model requests, at most 4 request starts a second.

**The fault.** The app took the newest value it found under a fixed list of labels and never checked its year or its filing. Hormel changed its revenue label after 2017, so its live report of 2026-12-31 showed the revenue of 2017 ($9.17B) as current; the 10-K says $12.06B. It was found by comparing that report with the filing. This check then found a second fault, more common than the first: the label can be from the right year and hold only a **part** of revenue. MetLife was shown with $2.44B; its income statement says $77.08B.

**The check.** The app reads SEC's data feed. The check reads the tables printed in the filing's own document, by the words of their rows, and never uses the tags in it. Where it could not find a figure, or found another one, the figure was read in the filing by eye; those are in `src/evaluation/figures_read_by_eye.json` with the printed words.

## All three lists

191 companies with a 10-K, of 194 chosen. Exxon Mobil and Sysco have no 10-K yet under their new SEC number, and SEC's list has no AvalonBay symbol.

| Figure | Before: correct | wrong | left out | not checked | Now: correct | wrong | left out |
|---|---|---|---|---|---|---|---|
| `revenue` | 142 | 38 | 8 | 3 | 170 | 0 | 21 |
| `revenue_growth_yoy` | 143 | 37 | 8 | 3 | 170 | 0 | 21 |
| `net_income` | 167 | 10 | 14 | 0 | 175 | 0 | 16 |
| `gross_margin` | 42 | 14 | 132 | 3 | 43 | 0 | 148 |
| `eps` | 184 | 4 | 3 | 0 | 184 | 0 | 7 |
| `total_assets` | 191 | 0 | 0 | 0 | 191 | 0 | 0 |
| `debt_ratio` | 133 | 0 | 56 | 2 | 133 | 0 | 58 |
| `r_and_d_spend` | 63 | 7 | 121 | 0 | 63 | 0 | 128 |
| **All** | **1065** | **110** | **342** | **11** | **1129** | **0** | **399** |

Of the 110 wrong figures, 50 were from an older year (NextEra's revenue from 2012, Caterpillar's profit from 2010) and 60 from the right year but only a part or another measure. Revenue was wrong for 38 of 191 companies: 10 an older year, 28 a part.

## Zero wrong is the result after the fixes, not a first try

The rule was written while looking at the first list. So a second and a third list were chosen and committed before their run.

- **Second list, first run: 2 figures wrong.** KeyCorp's revenue and growth: its label holds a "tax-equivalent" total that is not in the income statement (7,513 against 7,478 million). The new rule for banks also removed U.S. Bancorp's revenue and growth on the first list, where I had first compared with the tax-equivalent number.
- **Third list, first run: 1 of 277 figures shown was wrong.** Dollar Tree's gross margin, 36.3% against the 36.4% the company states: gross profit is counted on net sales, not on total revenue.
- Both later rules only leave figures out. They cannot put a new number into a report. No fourth list was run.

So expect a rare wrong figure in companies that were not checked.

**Limits.** A figure counts as correct if it is a line of the statement: net income with or without minorities. `r_and_d_spend` is what the company files under that label; for Las Vegas Sands it is "Development", mostly digital gaming and new business. "BK" is now the symbol of a small company, not of Bank of New York.

## Earnings per share, basic and diluted apart

Added later on 2026-12-31. The tables above accepted either kind, so they could not see that a report called basic EPS
"diluted". The figure now has the name of its label, and each kind is compared only with its own line, to the cent. All three
lists again: the totals are the same, **1,129 correct, 0 wrong, 399 left out**; EPS 184, 0 and 7. 183 are basic and 1 is diluted
(Tyson, which has no single basic figure). 8 companies do not print the word "basic", or print it only in a heading; read by
eye. Test of the check itself: with the diluted number under the basic name, all 150 companies where the two differ are
reported as wrong.

## How revenue is chosen

1. A total label (`Revenues`, `RevenuesNetOfInterestExpense`, `RegulatedAndUnregulatedOperatingRevenue`, `SalesRevenueNet`) wins over revenue from customer contracts, which is a part of it.
2. Two total labels that disagree, or a total smaller than one of its parts: not available.
3. A total just above contract revenue where most of the step can be the profit of affiliates (Chevron, "Total Revenues and Other Income"): not available. This also leaves out American Electric Power, whose total was right.
4. A bank's total that is not its net interest income plus its other income: not available.
5. Without a total label, contract revenue counts only if the company reports no other kind of revenue and its labels agree.

## First list, 84 companies

| Figure | Before: correct | wrong | left out | not checked | Now: correct | wrong | left out |
|---|---|---|---|---|---|---|---|
| `revenue` | 64 | 18 | 2 | 0 | 80 | 0 | 4 |
| `revenue_growth_yoy` | 67 | 15 | 2 | 0 | 80 | 0 | 4 |
| `net_income` | 73 | 5 | 6 | 0 | 75 | 0 | 9 |
| `gross_margin` | 18 | 6 | 59 | 1 | 19 | 0 | 65 |
| `eps` | 81 | 1 | 2 | 0 | 81 | 0 | 3 |
| `total_assets` | 84 | 0 | 0 | 0 | 84 | 0 | 0 |
| `debt_ratio` | 65 | 0 | 19 | 0 | 65 | 0 | 19 |
| `r_and_d_spend` | 29 | 2 | 53 | 0 | 29 | 0 | 55 |
| **All** | **481** | **47** | **143** | **1** | **513** | **0** | **159** |

## Second list, 58 companies

| Figure | Before: correct | wrong | left out | not checked | Now: correct | wrong | left out |
|---|---|---|---|---|---|---|---|
| `revenue` | 44 | 11 | 2 | 1 | 50 | 0 | 8 |
| `revenue_growth_yoy` | 42 | 13 | 2 | 1 | 50 | 0 | 8 |
| `net_income` | 51 | 3 | 4 | 0 | 54 | 0 | 4 |
| `gross_margin` | 13 | 2 | 42 | 1 | 13 | 0 | 45 |
| `eps` | 57 | 1 | 0 | 0 | 57 | 0 | 1 |
| `total_assets` | 58 | 0 | 0 | 0 | 58 | 0 | 0 |
| `debt_ratio` | 38 | 0 | 19 | 1 | 38 | 0 | 20 |
| `r_and_d_spend` | 20 | 3 | 35 | 0 | 20 | 0 | 38 |
| **All** | **323** | **33** | **104** | **4** | **340** | **0** | **124** |

## Third list, 49 companies

| Figure | Before: correct | wrong | left out | not checked | Now: correct | wrong | left out |
|---|---|---|---|---|---|---|---|
| `revenue` | 34 | 9 | 4 | 2 | 40 | 0 | 9 |
| `revenue_growth_yoy` | 34 | 9 | 4 | 2 | 40 | 0 | 9 |
| `net_income` | 43 | 2 | 4 | 0 | 46 | 0 | 3 |
| `gross_margin` | 11 | 6 | 31 | 1 | 11 | 0 | 38 |
| `eps` | 46 | 2 | 1 | 0 | 46 | 0 | 3 |
| `total_assets` | 49 | 0 | 0 | 0 | 49 | 0 | 0 |
| `debt_ratio` | 30 | 0 | 18 | 1 | 30 | 0 | 19 |
| `r_and_d_spend` | 14 | 2 | 33 | 0 | 14 | 0 | 35 |
| **All** | **261** | **30** | **95** | **6** | **276** | **0** | **116** |

## Every figure that was wrong before

"Part": from the right year, but only a part of the figure or another measure.

| Company | Figure | Shown before | Why wrong | In the filing | Now |
|---|---|---|---|---|---|
| WFC | `revenue` | $85.06B | year 2019 | $83.70B | $83.70B |
| WFC | `revenue_growth_yoy` | -1.6% | year 2019 | 1.7% | 1.7% |
| USB | `revenue` | $28.66B | part | $28.54B | not available |
| ZION | `revenue` | $529.00M | part | $3.38B | not available |
| ZION | `revenue_growth_yoy` | 3.1% | part | 8.1% | not available |
| MET | `revenue` | $2.44B | part | $77.08B | $77.08B |
| MET | `revenue_growth_yoy` | 8.5% | part | 8.6% | 8.6% |
| BRK-B | `revenue` | $247.24B | part | $371.44B | $371.44B |
| BRK-B | `revenue_growth_yoy` | -1.0% | part | 0.0% | 0.0% |
| AXP | `revenue` | $41.30B | part | $72.23B | $72.23B |
| AXP | `revenue_growth_yoy` | 6.4% | part | 9.5% | 9.5% |
| COP | `revenue` | $51.82B | part | $58.94B | $58.94B |
| COP | `revenue_growth_yoy` | 4.9% | part | 7.7% | 7.7% |
| DVN | `revenue` | $16.79B | part | $17.19B | $17.19B |
| DVN | `revenue_growth_yoy` | 5.4% | part | 7.8% | 7.8% |
| KMI | `revenue` | $15.20B | part | $16.94B | $16.94B |
| KMI | `revenue_growth_yoy` | 12.7% | part | 12.2% | 12.2% |
| WMT | `revenue` | $706.41B | part | $713.16B | $713.16B |
| COST | `gross_margin` | 5.4% | year 2019 | no such line read | not available |
| TGT | `gross_margin` | 19.8% | year 2018 | no such line read | not available |
| NEE | `revenue` | $14.26B | year 2012 | $27.41B | $27.41B |
| NEE | `revenue_growth_yoy` | -7.1% | year 2012 | 10.7% | 10.7% |
| DUK | `revenue` | $22.74B | year 2016 | $32.24B | $32.24B |
| DUK | `revenue_growth_yoy` | 1.7% | year 2016 | 6.2% | 6.2% |
| AEP | `revenue` | $21.70B | part | $21.88B | not available |
| AEP | `revenue_growth_yoy` | 8.7% | part | 10.9% | not available |
| AEP | `net_income` | $1.48B | year 2013 | $3.70B | not available |
| EXC | `net_income` | $1.17B | year 2012 | $2.77B | not available |
| EXC | `eps` | $1.74 | year 2021 | 2.74 | not available |
| AWK | `revenue` | $5.12B | part | $5.14B | $5.14B |
| AWK | `revenue_growth_yoy` | 10.1% | part | 9.7% | 9.7% |
| JNJ | `r_and_d_spend` | $109.00M | part | $14.66B | not available |
| CVS | `gross_margin` | 7.1% | year 2017 | no such line read | not available |
| CAT | `net_income` | $2.70B | year 2010 | $8.77B | not available |
| HRL | `revenue` | $9.17B | year 2017 | $12.06B | $12.06B |
| HRL | `revenue_growth_yoy` | -3.7% | year 2017 | -0.4% | -0.4% |
| HRL | `gross_margin` | 21.0% | part | 16.0% | 16.0% |
| DOW | `gross_margin` | 13.0% | year 2020 | no such line read | not available |
| AMT | `revenue` | $935.90M | part | $10.64B | $10.64B |
| AMT | `revenue_growth_yoy` | 20.8% | part | 5.1% | 5.1% |
| F | `net_income` | $5.88B | year 2024 | -$8.16B | not available |
| GM | `revenue` | $167.97B | part | $185.02B | $185.02B |
| GM | `revenue_growth_yoy` | -2.1% | part | -1.3% | -1.3% |
| GM | `r_and_d_spend` | $7.20B | year 2013 | no such line read | not available |
| SHOO | `revenue` | $2.52B | part | $2.53B | $2.53B |
| SHOO | `net_income` | -$18.40M | year 2020 | $49.02M | not available |
| SHOO | `gross_margin` | 41.6% | part | 41.4% | 41.4% |
| MS | `revenue` | $34.27B | year 2014 | $70.64B | $70.64B |
| MS | `revenue_growth_yoy` | 5.5% | year 2014 | 14.4% | 14.4% |
| COF | `revenue` | $8.06B | part | $53.43B | $53.43B |
| COF | `revenue_growth_yoy` | 36.3% | part | 36.6% | 36.6% |
| KEY | `revenue` | $1.75B | part | $7.48B | not available |
| KEY | `revenue_growth_yoy` | 6.5% | part | 63.5% | not available |
| HIG | `revenue` | $1.51B | part | $28.37B | $28.37B |
| HIG | `revenue_growth_yoy` | 3.3% | part | 6.9% | 6.9% |
| OXY | `revenue_growth_yoy` | -5.0% | part | -1.9% | -1.9% |
| OXY | `net_income` | $4.70B | year 2023 | $2.37B | not available |
| HAL | `revenue` | $20.62B | year 2017 | $22.18B | $22.18B |
| HAL | `revenue_growth_yoy` | 29.8% | year 2017 | -3.3% | -3.3% |
| HAL | `eps` | -$1.29 | year 2019 | 1.50 | not available |
| WMB | `revenue` | $14.90B | part | $11.95B | not available |
| WMB | `revenue_growth_yoy` | 17.9% | part | 13.8% | not available |
| TJX | `revenue` | $35.86B | year 2018 | $60.37B | $60.37B |
| TJX | `revenue_growth_yoy` | 8.1% | year 2018 | 7.1% | 7.1% |
| D | `revenue_growth_yoy` | 16.5% | part | 14.2% | not available |
| XEL | `revenue` | $11.54B | year 2018 | $14.67B | $14.67B |
| XEL | `revenue_growth_yoy` | 1.2% | year 2018 | 9.1% | 9.1% |
| ED | `revenue` | $17.05B | part | $16.92B | not available |
| ED | `revenue_growth_yoy` | 10.2% | part | 10.9% | not available |
| ED | `r_and_d_spend` | $27.00M | year 2022 | no such line read | not available |
| WEC | `net_income` | $640.30M | year 2015 | $1.56B | not available |
| LLY | `r_and_d_spend` | $7.19B | year 2022 | $13.34B | not available |
| HON | `gross_margin` | 28.0% | year 2020 | no such line read | not available |
| MMM | `r_and_d_spend` | $700.00M | year 2024 | $1.17B | not available |
| WELL | `revenue` | $8.45B | part | $10.84B | $10.84B |
| WELL | `revenue_growth_yoy` | 40.2% | part | 35.6% | 35.6% |
| WELL | `net_income` | $217.61M | year 2011 | $961.84M | not available |
| SNA | `revenue` | $4.71B | part | $5.16B | $5.16B |
| SNA | `revenue_growth_yoy` | 0.7% | part | 0.9% | 0.9% |
| SNA | `gross_margin` | 38.8% | year 2017 | 50.3% | not available |
| CFG | `revenue` | $1.64B | part | $8.25B | $8.25B |
| CFG | `revenue_growth_yoy` | 6.7% | part | 5.6% | 5.6% |
| NTRS | `revenue` | $5.02B | part | $8.09B | $8.09B |
| NTRS | `revenue_growth_yoy` | 6.1% | part | -2.5% | -2.5% |
| BK | `revenue` | $74.09M | year 2023 | $86.14M | $86.14M |
| BK | `revenue_growth_yoy` | 45.4% | year 2023 | 12.5% | 12.5% |
| BK | `gross_margin` | 56.7% | part | 48.8% | 48.8% |
| ALLY | `revenue` | $1.24B | part | $7.91B | not available |
| ALLY | `revenue_growth_yoy` | 3.8% | part | -3.3% | not available |
| BKR | `gross_margin` | 16.0% | year 2019 | no such line read | not available |
| BKR | `eps` | $3.00 | year 2024 | 2.62 | not available |
| OKE | `gross_margin` | 6.3% | year 2014 | no such line read | not available |
| KSS | `gross_margin` | 44.6% | year 2018 | 40.6% | not available |
| ETR | `net_income` | $2.36B | year 2023 | $1.77B | not available |
| DTE | `revenue` | $12.61B | year 2017 | $15.81B | $15.81B |
| DTE | `revenue_growth_yoy` | 18.6% | year 2017 | 26.9% | 26.9% |
| PPL | `revenue` | $9.17B | part | $9.04B | not available |
| PPL | `revenue_growth_yoy` | 8.6% | part | 6.9% | not available |
| CMS | `revenue` | $8.30B | part | $8.54B | $8.54B |
| CMS | `revenue_growth_yoy` | 13.5% | part | 13.6% | 13.6% |
| BMY | `gross_margin` | 63.8% | year 2020 | no such line read | not available |
| GILD | `r_and_d_spend` | $9.11B | year 2019 | $5.80B | not available |
| GD | `r_and_d_spend` | $1.61B | year 2012 | no such line read | not available |
| STZ | `revenue` | $9.14B | part | $9.76B | not available |
| STZ | `revenue_growth_yoy` | -10.5% | part | -11.0% | not available |
| STZ | `gross_margin` | 51.6% | part | 48.3% | not available |
| VTR | `net_income` | $266.50M | year 2009 | $261.52M | not available |
| FCX | `revenue` | $25.19B | part | $25.91B | $25.91B |
| FCX | `revenue_growth_yoy` | 0.1% | part | 1.8% | 1.8% |
| FCX | `eps` | $2.93 | year 2021 | 1.53 | not available |

## Every figure left out now

"Not available" also covers what a company does not report, such as research spending of a bank.

| Company | Year ended | Left out |
|---|---|---|
| JPM | 2025-12-31 | `gross_margin`, `r_and_d_spend` |
| BAC | 2025-12-31 | `gross_margin`, `r_and_d_spend` |
| WFC | 2025-12-31 | `gross_margin`, `r_and_d_spend` |
| C | 2025-12-31 | `gross_margin`, `r_and_d_spend` |
| USB | 2025-12-31 | `revenue`, `revenue_growth_yoy`, `gross_margin`, `r_and_d_spend` |
| PNC | 2025-12-31 | `net_income`, `gross_margin`, `r_and_d_spend` |
| ZION | 2025-12-31 | `revenue`, `revenue_growth_yoy`, `gross_margin`, `r_and_d_spend` |
| GS | 2025-12-31 | `gross_margin`, `r_and_d_spend` |
| PGR | 2025-12-31 | `gross_margin`, `r_and_d_spend` |
| ALL | 2025-12-31 | `gross_margin`, `r_and_d_spend` |
| MET | 2025-12-31 | `gross_margin`, `r_and_d_spend` |
| TRV | 2025-12-31 | `gross_margin`, `r_and_d_spend` |
| AFL | 2025-12-31 | `gross_margin`, `r_and_d_spend` |
| BRK-B | 2025-12-31 | `gross_margin`, `eps`, `r_and_d_spend` |
| AIG | 2025-12-31 | `gross_margin`, `r_and_d_spend` |
| V | 2026-09-30 | `gross_margin`, `eps`, `r_and_d_spend` |
| AXP | 2025-12-31 | `gross_margin`, `r_and_d_spend` |
| SCHW | 2025-12-31 | `gross_margin`, `r_and_d_spend` |
| BLK | 2025-12-31 | `gross_margin`, `r_and_d_spend` |
| CVX | 2025-12-31 | `revenue`, `revenue_growth_yoy`, `gross_margin` |
| COP | 2025-12-31 | `gross_margin` |
| SLB | 2025-12-31 | `gross_margin` |
| VLO | 2025-12-31 | `gross_margin`, `debt_ratio`, `r_and_d_spend` |
| DVN | 2025-12-31 | `gross_margin`, `debt_ratio`, `r_and_d_spend` |
| KMI | 2025-12-31 | `gross_margin`, `r_and_d_spend` |
| WMT | 2026-01-31 | `gross_margin`, `debt_ratio`, `r_and_d_spend` |
| COST | 2026-08-30 | `gross_margin`, `r_and_d_spend` |
| TGT | 2026-01-31 | `gross_margin`, `debt_ratio`, `r_and_d_spend` |
| HD | 2026-02-01 | `r_and_d_spend` |
| KR | 2026-01-31 | `gross_margin`, `r_and_d_spend` |
| DG | 2026-01-30 | `r_and_d_spend` |
| BBY | 2026-01-31 | `debt_ratio`, `r_and_d_spend` |
| AMZN | 2025-12-31 | `gross_margin`, `debt_ratio`, `r_and_d_spend` |
| NEE | 2025-12-31 | `gross_margin`, `r_and_d_spend` |
| DUK | 2025-12-31 | `gross_margin`, `debt_ratio`, `r_and_d_spend` |
| SO | 2025-12-31 | `gross_margin`, `r_and_d_spend` |
| AEP | 2025-12-31 | `revenue`, `revenue_growth_yoy`, `net_income`, `gross_margin`, `r_and_d_spend` |
| EXC | 2025-12-31 | `net_income`, `gross_margin`, `eps`, `r_and_d_spend` |
| AWK | 2025-12-31 | `gross_margin`, `debt_ratio`, `r_and_d_spend` |
| AAPL | 2026-09-26 | none |
| MSFT | 2026-06-30 | none |
| NVDA | 2026-01-25 | none |
| ORCL | 2026-05-31 | `gross_margin`, `debt_ratio` |
| INTC | 2025-12-27 | `debt_ratio` |
| CSCO | 2026-07-25 | none |
| IBM | 2025-12-31 | none |
| GOOGL | 2025-12-31 | `gross_margin` |
| NFLX | 2025-12-31 | `gross_margin` |
| VZ | 2025-12-31 | `gross_margin`, `debt_ratio`, `r_and_d_spend` |
| DIS | 2026-10-03 | `gross_margin`, `debt_ratio`, `r_and_d_spend` |
| CMCSA | 2025-12-31 | `gross_margin`, `debt_ratio`, `r_and_d_spend` |
| JNJ | 2025-12-28 | `r_and_d_spend` |
| PFE | 2025-12-31 | `gross_margin`, `r_and_d_spend` |
| MRNA | 2025-12-31 | `gross_margin` |
| UNH | 2025-12-31 | `gross_margin`, `r_and_d_spend` |
| CVS | 2025-12-31 | `gross_margin`, `r_and_d_spend` |
| ABT | 2025-12-31 | `gross_margin`, `debt_ratio` |
| CAT | 2025-12-31 | `net_income`, `gross_margin` |
| BA | 2025-12-31 | none |
| GE | 2025-12-31 | `gross_margin` |
| UPS | 2025-12-31 | `gross_margin`, `debt_ratio`, `r_and_d_spend` |
| DAL | 2025-12-31 | `gross_margin`, `debt_ratio`, `r_and_d_spend` |
| DE | 2026-11-01 | `gross_margin` |
| R | 2025-12-31 | `gross_margin`, `r_and_d_spend` |
| KO | 2025-12-31 | `debt_ratio`, `r_and_d_spend` |
| PG | 2026-06-30 | `gross_margin` |
| HRL | 2026-10-25 | none |
| GIS | 2026-05-31 | `gross_margin` |
| TSN | 2026-10-03 | `debt_ratio` |
| MO | 2025-12-31 | `gross_margin` |
| CHD | 2025-12-31 | none |
| NUE | 2025-12-31 | `gross_margin`, `r_and_d_spend` |
| DOW | 2025-12-31 | `net_income`, `gross_margin`, `debt_ratio`, `r_and_d_spend` |
| LIN | 2025-12-31 | `gross_margin` |
| O | 2025-12-31 | `gross_margin`, `r_and_d_spend` |
| PLD | 2025-12-31 | `gross_margin`, `r_and_d_spend` |
| SPG | 2025-12-31 | `net_income`, `gross_margin`, `r_and_d_spend` |
| AMT | 2025-12-31 | `net_income`, `gross_margin`, `r_and_d_spend` |
| F | 2025-12-31 | `net_income`, `gross_margin` |
| GM | 2025-12-31 | `gross_margin`, `r_and_d_spend` |
| TSLA | 2025-12-31 | none |
| RIVN | 2025-12-31 | none |
| CROX | 2025-12-31 | none |
| SHOO | 2025-12-31 | `net_income`, `r_and_d_spend` |
| MS | 2025-12-31 | `gross_margin`, `r_and_d_spend` |
| TFC | 2025-12-31 | `revenue`, `revenue_growth_yoy`, `net_income`, `gross_margin`, `r_and_d_spend` |
| COF | 2025-12-31 | `gross_margin`, `r_and_d_spend` |
| FITB | 2025-12-31 | `revenue`, `revenue_growth_yoy`, `gross_margin`, `r_and_d_spend` |
| KEY | 2025-12-31 | `revenue`, `revenue_growth_yoy`, `gross_margin`, `r_and_d_spend` |
| MTB | 2025-12-31 | `revenue`, `revenue_growth_yoy`, `gross_margin`, `r_and_d_spend` |
| CB | 2025-12-31 | `gross_margin`, `r_and_d_spend` |
| PRU | 2025-12-31 | `gross_margin`, `r_and_d_spend` |
| HIG | 2025-12-31 | `gross_margin`, `r_and_d_spend` |
| CINF | 2025-12-31 | `gross_margin`, `r_and_d_spend` |
| LNC | 2025-12-31 | `gross_margin`, `r_and_d_spend` |
| OXY | 2025-12-31 | `net_income`, `gross_margin`, `debt_ratio`, `r_and_d_spend` |
| MPC | 2025-12-31 | `revenue`, `revenue_growth_yoy`, `gross_margin`, `r_and_d_spend` |
| PSX | 2025-12-31 | `gross_margin` |
| EOG | 2025-12-31 | `gross_margin`, `debt_ratio`, `r_and_d_spend` |
| HAL | 2025-12-31 | `gross_margin`, `eps` |
| WMB | 2025-12-31 | `revenue`, `revenue_growth_yoy`, `gross_margin`, `debt_ratio`, `r_and_d_spend` |
| LOW | 2026-01-30 | `r_and_d_spend` |
| TJX | 2026-01-31 | `gross_margin`, `debt_ratio`, `r_and_d_spend` |
| ROST | 2026-01-31 | `gross_margin`, `debt_ratio`, `r_and_d_spend` |
| MCD | 2025-12-31 | `gross_margin`, `debt_ratio`, `r_and_d_spend` |
| SBUX | 2026-09-27 | `gross_margin`, `r_and_d_spend` |
| D | 2025-12-31 | `revenue`, `revenue_growth_yoy`, `gross_margin`, `r_and_d_spend` |
| XEL | 2025-12-31 | `gross_margin`, `debt_ratio`, `r_and_d_spend` |
| ED | 2025-12-31 | `revenue`, `revenue_growth_yoy`, `gross_margin`, `debt_ratio`, `r_and_d_spend` |
| PEG | 2025-12-31 | `gross_margin`, `debt_ratio`, `r_and_d_spend` |
| WEC | 2025-12-31 | `net_income`, `gross_margin`, `debt_ratio`, `r_and_d_spend` |
| META | 2025-12-31 | `gross_margin` |
| ADBE | 2025-11-28 | `r_and_d_spend` |
| CRM | 2026-01-31 | none |
| AMD | 2025-12-27 | `debt_ratio` |
| QCOM | 2026-09-27 | `gross_margin` |
| TXN | 2025-12-31 | none |
| MU | 2026-09-03 | none |
| LLY | 2025-12-31 | `gross_margin`, `debt_ratio`, `r_and_d_spend` |
| MRK | 2025-12-31 | `gross_margin`, `debt_ratio` |
| ABBV | 2025-12-31 | `gross_margin`, `debt_ratio`, `r_and_d_spend` |
| TMO | 2025-12-31 | `gross_margin`, `debt_ratio` |
| HCA | 2025-12-31 | `gross_margin`, `debt_ratio`, `r_and_d_spend` |
| HON | 2025-12-31 | `gross_margin`, `debt_ratio` |
| LMT | 2025-12-31 | none |
| RTX | 2025-12-31 | `gross_margin` |
| UNP | 2025-12-31 | `gross_margin`, `r_and_d_spend` |
| FDX | 2026-05-31 | `gross_margin`, `debt_ratio`, `r_and_d_spend` |
| MMM | 2025-12-31 | `gross_margin`, `r_and_d_spend` |
| PEP | 2025-12-27 | none |
| PM | 2025-12-31 | none |
| CL | 2025-12-31 | none |
| NKE | 2026-05-31 | `debt_ratio`, `r_and_d_spend` |
| KMB | 2025-12-31 | `debt_ratio` |
| EQIX | 2025-12-31 | `gross_margin`, `r_and_d_spend` |
| WELL | 2025-12-31 | `net_income`, `gross_margin`, `r_and_d_spend` |
| PSA | 2025-12-31 | `gross_margin`, `r_and_d_spend` |
| ETSY | 2025-12-31 | none |
| WEN | 2025-12-28 | `gross_margin`, `r_and_d_spend` |
| CAKE | 2025-12-30 | `gross_margin`, `r_and_d_spend` |
| SNA | 2026-01-03 | `gross_margin` |
| PLUG | 2025-12-31 | `gross_margin` |
| HBAN | 2025-12-31 | `revenue`, `revenue_growth_yoy`, `gross_margin`, `r_and_d_spend` |
| RF | 2025-12-31 | `revenue`, `revenue_growth_yoy`, `gross_margin`, `r_and_d_spend` |
| CFG | 2025-12-31 | `gross_margin`, `r_and_d_spend` |
| NTRS | 2025-12-31 | `gross_margin`, `r_and_d_spend` |
| BK | 2025-12-31 | none |
| SYF | 2025-12-31 | `revenue`, `revenue_growth_yoy`, `gross_margin`, `r_and_d_spend` |
| ALLY | 2025-12-31 | `revenue`, `revenue_growth_yoy`, `gross_margin`, `r_and_d_spend` |
| COLB | 2025-12-31 | `revenue`, `revenue_growth_yoy`, `gross_margin`, `r_and_d_spend` |
| UNM | 2025-12-31 | `gross_margin`, `r_and_d_spend` |
| GL | 2025-12-31 | `gross_margin`, `r_and_d_spend` |
| WRB | 2025-12-31 | `gross_margin`, `r_and_d_spend` |
| AIZ | 2025-12-31 | `gross_margin`, `r_and_d_spend` |
| FANG | 2025-12-31 | `gross_margin`, `r_and_d_spend` |
| BKR | 2025-12-31 | `gross_margin`, `eps`, `debt_ratio` |
| OKE | 2025-12-31 | `gross_margin`, `debt_ratio`, `r_and_d_spend` |
| APA | 2025-12-31 | `revenue`, `revenue_growth_yoy`, `gross_margin`, `debt_ratio`, `r_and_d_spend` |
| AZO | 2026-08-29 | `debt_ratio`, `r_and_d_spend` |
| ORLY | 2025-12-31 | `revenue`, `revenue_growth_yoy`, `gross_margin`, `debt_ratio`, `r_and_d_spend` |
| ULTA | 2026-01-31 | `r_and_d_spend` |
| DLTR | 2026-01-31 | `gross_margin`, `r_and_d_spend` |
| KSS | 2026-01-31 | `gross_margin`, `debt_ratio`, `r_and_d_spend` |
| ETR | 2025-12-31 | `net_income`, `gross_margin`, `debt_ratio`, `r_and_d_spend` |
| DTE | 2025-12-31 | `gross_margin`, `debt_ratio`, `r_and_d_spend` |
| PPL | 2025-12-31 | `revenue`, `revenue_growth_yoy`, `gross_margin`, `debt_ratio`, `r_and_d_spend` |
| CMS | 2025-12-31 | `gross_margin`, `debt_ratio`, `r_and_d_spend` |
| INTU | 2026-07-31 | `gross_margin` |
| NOW | 2025-12-31 | none |
| HPQ | 2026-10-31 | `debt_ratio` |
| PANW | 2026-07-31 | none |
| BMY | 2025-12-31 | `gross_margin` |
| AMGN | 2025-12-31 | `gross_margin`, `debt_ratio`, `r_and_d_spend` |
| GILD | 2025-12-31 | `gross_margin`, `debt_ratio`, `r_and_d_spend` |
| CI | 2025-12-31 | `gross_margin`, `r_and_d_spend` |
| SYK | 2025-12-31 | none |
| EMR | 2026-09-30 | `debt_ratio` |
| GD | 2025-12-31 | `gross_margin`, `debt_ratio`, `r_and_d_spend` |
| NOC | 2025-12-31 | `gross_margin` |
| LUV | 2025-12-31 | `gross_margin`, `debt_ratio`, `r_and_d_spend` |
| CSX | 2025-12-31 | `gross_margin`, `r_and_d_spend` |
| STZ | 2026-02-28 | `revenue`, `revenue_growth_yoy`, `gross_margin`, `eps`, `r_and_d_spend` |
| KHC | 2025-12-27 | none |
| MAR | 2025-12-31 | `gross_margin`, `debt_ratio`, `r_and_d_spend` |
| EBAY | 2025-12-31 | none |
| EXPE | 2025-12-31 | `gross_margin`, `debt_ratio`, `r_and_d_spend` |
| LVS | 2025-12-31 | `gross_margin` |
| T | 2025-12-31 | `gross_margin`, `debt_ratio`, `r_and_d_spend` |
| WY | 2025-12-31 | none |
| VTR | 2025-12-31 | `net_income`, `gross_margin`, `r_and_d_spend` |
| FCX | 2025-12-31 | `net_income`, `gross_margin`, `eps`, `r_and_d_spend` |
