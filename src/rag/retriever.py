import math
import re
from collections import Counter
from typing import Any, List, Optional, Sequence, cast

import numpy as np
from langchain_core.documents import Document

from src.rag.chroma_client import get_chroma_client
from src.rag.embeddings import get_embeddings

# Benchmark-tuned (WORKLOG 2026-07-15): 8 beat 6 on recall at no cost in precision.
TOP_K = 8
# Textbook values, fixed before measuring (WORKLOG 2026-12-30), not tuned.
BM25_K1, BM25_B, RRF_K = 1.5, 0.75, 60


def by_meaning(vectors: np.ndarray, question: np.ndarray) -> list[int]:
    """All chunk positions, closest first. The model returns unit vectors, so the dot
    product is the cosine."""
    return [int(i) for i in np.argsort(-(vectors @ question), kind="stable")]


def by_keywords(texts: Sequence[str], question: str) -> list[int]:
    """Positions of the chunks that share a word with the question, best BM25 first."""
    counts = [Counter(re.findall(r"[a-z0-9]+", t.lower())) for t in texts]
    lengths = [c.total() for c in counts]
    mean = sum(lengths) / len(lengths)
    scores = [0.0] * len(texts)
    for word in set(re.findall(r"[a-z0-9]+", question.lower())):
        having = sum(word in c for c in counts)
        weight = math.log(1 + (len(texts) - having + 0.5) / (having + 0.5))
        for i, c in enumerate(counts):
            if c[word]:
                norm = BM25_K1 * (1 - BM25_B + BM25_B * lengths[i] / mean)
                scores[i] += weight * c[word] * (BM25_K1 + 1) / (c[word] + norm)
    return sorted((i for i, s in enumerate(scores) if s), key=lambda i: -scores[i])


def fuse(*orders: Sequence[int]) -> list[int]:
    """Reciprocal rank fusion: each order gives a chunk 1 / (60 + its rank)."""
    score: dict[int, float] = {}
    for order in orders:
        for rank, i in enumerate(order, 1):
            score[i] = score.get(i, 0.0) + 1 / (RRF_K + rank)
    return sorted(score, key=lambda i: -score[i])


def retrieve_context(
    query: str, company: Optional[str] = None, section: Optional[str] = None
) -> List[Document]:
    """The TOP_K chunks that match the query best, by meaning (exact cosine similarity)
    and by its words (BM25) together. `section` limits the search to one 10-K item.

    Chroma only stores the chunks here. Its approximate index lost passages that are
    there to be found and gave different answers from one build to the next, and one
    company has at most a few thousand chunks, so comparing with all of them is cheap.
    """
    # ponytail: reads every chunk of the company per query; keep them in memory if the
    # read ever shows up beside the model calls.
    wanted: list[Any] = [{"company": company}] if company else []
    if section:
        wanted.append({"section": section})
    where = {"$and": wanted} if len(wanted) > 1 else (wanted[0] if wanted else None)
    got = (
        get_chroma_client()
        .get_or_create_collection("financial_filings")
        .get(
            where=cast(Any, where),
            include=cast(Any, ["documents", "metadatas", "embeddings"]),
        )
    )
    texts = got["documents"] or []
    if not texts:
        return []
    metadatas = got["metadatas"] or []
    vectors = np.asarray(got["embeddings"])
    question = np.asarray(get_embeddings().embed_query(query))
    best = fuse(by_meaning(vectors, question), by_keywords(texts, query))[:TOP_K]
    return [Document(page_content=texts[i], metadata=dict(metadatas[i])) for i in best]
