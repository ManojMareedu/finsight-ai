"""Search compares the question with every chunk of the company. The approximate index
missed 2 of the 50 trust questions that exact search finds, and varied between builds."""

import src.rag.retriever as retriever
from src.rag.retriever import retrieve_context


class _Collection:
    """Only `get`: asking the approximate index (`query`) would be an AttributeError."""

    def __init__(self, rows):
        self.rows = rows  # (company, text, vector)

    def get(self, where=None, include=None):
        wanted = {
            k: v for part in (where or {}).get("$and", [where or {}]) for k, v in part.items()
        }
        rows = [r for r in self.rows if wanted.get("company", r[0]) == r[0]]
        rows = [r for r in rows if wanted.get("section") in (None, *r[3:])]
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


def test_keywords_rank_the_chunk_with_the_rare_word_first_and_skip_chunks_without_any():
    texts = ["the company sells phones", "the company sued Zyx over the patent", "nothing here"]
    assert list(retriever.by_keywords(texts, "What did the ZYX company do?")) == [1, 0]


def test_keywords_prefer_a_short_chunk_over_a_long_one_with_the_same_match():
    texts = ["dividend " + "filler " * 200, "dividend paid", "other"]
    assert list(retriever.by_keywords(texts, "dividend")) == [1, 0]


def test_fusion_rewards_a_chunk_that_both_searches_rank_well():
    # 1/(60+rank) summed: chunk 1 is second in both, chunks 0 and 2 first in one only.
    assert list(retriever.fuse([0, 1, 3, 4, 2], [2, 1]))[0] == 1


def test_search_finds_a_chunk_by_its_words_when_its_meaning_ranks_it_low(monkeypatch):
    rows = [("Apple", f"general text {i}", [1.0, 0.0]) for i in range(30)]
    rows.append(("Apple", "Kurt Geiger acquisition", [0.0, 1.0]))
    _use(monkeypatch, rows, [1.0, 0.0])
    docs = retrieve_context("Who is Kurt Geiger?", company="Apple")
    assert "Kurt Geiger acquisition" in [d.page_content for d in docs] and len(docs) == 8


def test_a_search_can_be_limited_to_one_section(monkeypatch):
    rows = [("Apple", "risk", [1.0, 0.0], "1A"), ("Apple", "discussion", [0.0, 1.0], "7")]
    _use(monkeypatch, rows + [("Pfizer", "other", [1.0, 0.0], "7")], [1.0, 0.0])
    docs = retrieve_context("anything", company="Apple", section="7")
    assert [d.page_content for d in docs] == ["discussion"]
