"""Every retrieval version, measured on the same 50 questions with exact search.

    python -m src.evaluation.retrieval_bench

No model calls and no key. Needs the 24 pinned filings, which it downloads from the SEC
once (SEC_USER_AGENT) into data/eval_cache. Takes about a minute on a laptop and writes
evaluation/results/retrieval_versions.{json,md}. Settings were fixed in WORKLOG.md
(2026-12-30) before the first run.
"""

import json
import logging
import os
from typing import Any

import numpy as np

from src.evaluation import trust_eval
from src.evaluation.dataset import fetch_pinned_filing, pinned_filings
from src.rag.embeddings import get_embeddings
from src.rag.ingestion import UNSPLIT_CHARS, clean_sec_text, filing_chunks, splitter
from src.rag.retriever import TOP_K, by_keywords, by_meaning, fuse
from src.utils.data_fetchers import _clean_filing_text

OUT = os.path.join(trust_eval.RESULTS_DIR, "retrieval_versions")
OLD, SECTIONS = "first 150,000 characters", "whole sections"
START = f"{OLD}, meaning"


def _chunks(entry: dict) -> tuple[str, dict[str, list[str]]]:
    raw = fetch_pinned_filing(entry)
    return entry["company"], {
        OLD: splitter.split_text(clean_sec_text(_clean_filing_text(raw)[:UNSPLIT_CHARS])),
        SECTIONS: [c.page_content for c in filing_chunks(raw, {})],
    }


def changes(before: dict[str, Any], after: dict[str, Any]) -> tuple[list[str], list[str]]:
    """Questions (gained, lost) in the top 8 between two versions' {id: rank}."""
    gained = [i for i in after if after[i] and not before[i]]
    lost = [i for i in after if before[i] and not after[i]]
    return gained, lost


def measure() -> dict[str, dict]:
    items = trust_eval.load_qual()
    filings = dict(map(_chunks, pinned_filings()))
    model = get_embeddings()
    versions: dict[str, dict] = {}
    for text in (OLD, SECTIONS):
        vectors = {c: np.array(model.embed_documents(f[text])) for c, f in filings.items()}
        records: dict[str, list[dict]] = {}
        for it in items:
            chunks = filings[it["company"]][text]
            question = np.array(model.embed_query(it["question"]))
            meaning = by_meaning(vectors[it["company"]], question)
            stored = any(trust_eval.evidence_found(it["evidence"], c) for c in chunks)
            both = fuse(meaning, by_keywords(chunks, it["question"]))
            for name, order in {"meaning": meaning, "meaning + keywords": both}.items():
                top = [chunks[i] for i in order[:TOP_K]]
                records.setdefault(f"{text}, {name}", []).append(
                    {
                        "id": it["id"],
                        "in_corpus": stored,
                        "evidence_rank": trust_eval.evidence_rank(it["evidence"], top),
                        "company_filter_integrity": 1.0,
                    }
                )
        for version, rows in records.items():
            versions[version] = {
                "chunks": sum(len(f[text]) for f in filings.values()),
                "retrieval": trust_eval.retrieval_metrics(rows),
                "ranks": {r["id"]: r["evidence_rank"] for r in rows},
            }
    return versions


def table(versions: dict[str, dict]) -> str:
    lines = [
        "| Version | Chunks | In the index | Top 8 (95% range) | MRR | Gained | Lost |",
        "|---|---|---|---|---|---|---|",
    ]
    start = versions[START]["ranks"]
    for name, v in versions.items():
        r = v["retrieval"]
        low, high = r["evidence_hit@8"]["ci95"]
        gained, lost = changes(start, v["ranks"])
        lines.append(
            f"| {name} | {v['chunks']} | {r['evidence_in_index']['value']:.2f} | "
            f"{r['evidence_hit@8']['value']:.2f} ({low:.2f} to {high:.2f}) | "
            f"{r['mrr']['value']:.3f} | {len(gained)} | {len(lost)} |"
        )
    lines += ["", f"Gained and lost are questions in the top 8, against '{START}'.", ""]
    for name, v in versions.items():
        gained, lost = changes(start, v["ranks"])
        if gained or lost:
            lines.append(f"- {name}: gained {', '.join(gained) or 'none'}; ")
            lines[-1] += f"lost {', '.join(lost) or 'none'}"
    return "\n".join(lines) + "\n"


def main() -> None:
    logging.basicConfig(level=logging.WARNING)
    versions = measure()
    os.makedirs(trust_eval.RESULTS_DIR, exist_ok=True)
    with open(f"{OUT}.json", "w") as f:
        json.dump(versions, f, indent=2)
        f.write("\n")
    text = table(versions)
    with open(f"{OUT}.md", "w") as f:
        f.write("# Retrieval versions on the 50 questions\n\n" + text)
    print(text)


if __name__ == "__main__":
    main()
