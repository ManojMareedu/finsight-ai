from typing import Any, List, Optional, cast

import numpy as np
from langchain_core.documents import Document

from src.rag.chroma_client import get_chroma_client
from src.rag.embeddings import get_embeddings

# Benchmark-tuned (WORKLOG 2026-07-15): 8 beat 6 on recall at no cost in precision.
TOP_K = 8


def by_meaning(vectors: np.ndarray, question: np.ndarray) -> np.ndarray:
    """All chunk positions, closest first. The model returns unit vectors, so the dot
    product is the cosine."""
    return np.argsort(-(vectors @ question), kind="stable")


def retrieve_context(query: str, company: Optional[str] = None) -> List[Document]:
    """The TOP_K chunks closest to the query, by exact cosine similarity.

    Chroma only stores the chunks here. Its approximate index lost passages that are
    there to be found and gave different answers from one build to the next, and one
    company has at most a few thousand chunks, so comparing with all of them is cheap.
    """
    # ponytail: reads every chunk of the company per query; keep them in memory if the
    # read ever shows up beside the model calls.
    got = (
        get_chroma_client()
        .get_or_create_collection("financial_filings")
        .get(
            where={"company": company} if company else None,
            include=cast(Any, ["documents", "metadatas", "embeddings"]),
        )
    )
    texts = got["documents"] or []
    if not texts:
        return []
    metadatas = got["metadatas"] or []
    vectors = np.asarray(got["embeddings"])
    question = np.asarray(get_embeddings().embed_query(query))
    best = by_meaning(vectors, question)[:TOP_K]
    return [Document(page_content=texts[i], metadata=dict(metadatas[i])) for i in best]
