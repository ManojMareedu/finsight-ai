"""Search compares the question with every chunk of the company. The approximate index
missed 2 of the 50 trust questions that exact search finds, and varied between builds."""

import src.rag.retriever as retriever
from src.rag.retriever import retrieve_context


class _Collection:
    """Only `get`: asking the approximate index (`query`) would be an AttributeError."""

    def __init__(self, rows):
        self.rows = rows  # (company, text, vector)

    def get(self, where=None, include=None):
        rows = [r for r in self.rows if where is None or r[0] == where["company"]]
        return {
            "documents": [r[1] for r in rows],
            "metadatas": [{"company": r[0]} for r in rows],
            "embeddings": [r[2] for r in rows],
        }


def _use(monkeypatch, rows, vector):
    client = type("C", (), {"get_or_create_collection": lambda self, name: _Collection(rows)})()
    embedder = type("E", (), {"embed_query": lambda self, q: vector})()
    monkeypatch.setattr(retriever, "get_chroma_client", lambda: client)
    monkeypatch.setattr(retriever, "get_embeddings", lambda: embedder)


def test_returns_the_eight_nearest_chunks_of_that_company_in_order(monkeypatch):
    rows = [("Apple", f"a{i}", [i / 20, 1 - i / 20]) for i in range(20)]
    rows += [("Pfizer", "p", [1.0, 0.0])]
    _use(monkeypatch, rows, [1.0, 0.0])
    docs = retrieve_context("anything", company="Apple")
    assert [d.page_content for d in docs] == [f"a{i}" for i in range(19, 11, -1)]
    assert {d.metadata["company"] for d in docs} == {"Apple"}


def test_unknown_company_returns_nothing(monkeypatch):
    _use(monkeypatch, [("Apple", "a", [1.0, 0.0])], [1.0, 0.0])
    assert retrieve_context("anything", company="Nobody") == []
