# Retrieval versions on the 50 questions

| Version | Chunks | In the index | Top 8 (95% range) | MRR | Gained | Lost |
|---|---|---|---|---|---|---|
| first 150,000 characters, meaning | 4639 | 0.72 | 0.52 (0.38 to 0.66) | 0.283 | 0 | 0 |
| first 150,000 characters, meaning + keywords | 4639 | 0.72 | 0.64 (0.50 to 0.76) | 0.483 | 6 | 0 |
| whole sections, meaning | 6649 | 0.98 | 0.72 (0.60 to 0.84) | 0.466 | 12 | 2 |
| whole sections, meaning + keywords | 6649 | 0.98 | 0.92 (0.84 to 0.98) | 0.670 | 21 | 1 |

Gained and lost are questions in the top 8, against 'first 150,000 characters, meaning'.

- first 150,000 characters, meaning + keywords: gained NVDA-1, RIVN-1, JPM-1, JNJ-1, NEE-1, NUE-1A; lost none
- whole sections, meaning: gained MSFT-7, NVDA-7, CROX-7A, SHOO-7, ZION-7, O-7, MRNA-1C, COP-7, DVN-7A, KO-7, CHD-1C, NUE-7A; lost JPM-1A, O-1
- whole sections, meaning + keywords: gained MSFT-7, NVDA-1, NVDA-7, CROX-7A, SHOO-7, RIVN-1A, RIVN-1, JPM-1, ZION-7, O-7, JNJ-1, MRNA-1A, MRNA-1C, COP-7, DVN-7A, CAT-1, KO-7, CHD-1C, NEE-1, NUE-1A, NUE-7A; lost O-1
