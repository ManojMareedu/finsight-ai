"""Which passages each step of a report receives. No network, no model."""

from types import SimpleNamespace

import pytest

from src.agents import filing_agent as fa
from src.agents import risk_agent as ra


def _run(monkeypatch, found):
    """The filing agent, with `found` giving the passages for a query's topic."""
    collection = SimpleNamespace(get=lambda **_: {"ids": ["1"]})
    client = SimpleNamespace(get_or_create_collection=lambda _: collection)
    monkeypatch.setattr(fa, "get_chroma_client", lambda: client)
    monkeypatch.setattr(fa, "resolve_ticker", lambda *_: "X")

    def search(query, company, section=None):
        if section:
            return [SimpleNamespace(page_content=text) for text in found("section " + section)]
        topic = next(t for t in ("revenue", "risk", "competitive", "outlook") if t in query)
        return [SimpleNamespace(page_content=text) for text in found(topic)]

    monkeypatch.setattr(fa, "retrieve_context", search)
    return fa.filing_agent({"company_name": "X", "company_ticker": "X"})


def test_a_report_gets_passages_from_all_four_searches(monkeypatch):
    out = _run(monkeypatch, lambda topic: [f"{topic} {i}" for i in range(8)])
    assert out["retrieved_context"] == [
        "revenue 0", "risk 0", "competitive 0", "outlook 0",
        "revenue 1", "risk 1", "competitive 1", "outlook 1",
    ]  # fmt: skip
    assert out["risk_context"] == [f"risk {i}" for i in range(8)]


def test_a_passage_found_twice_is_used_once(monkeypatch):
    out = _run(monkeypatch, lambda topic: ["same", f"{topic} own"])
    assert out["retrieved_context"] == [
        "same", "revenue own", "risk own", "competitive own", "outlook own"
    ]  # fmt: skip


def test_one_failed_search_does_not_lose_the_others(monkeypatch):
    def found(topic):
        if topic == "risk":
            raise RuntimeError("index error")
        return [topic]

    out = _run(monkeypatch, found)
    assert out["retrieved_context"] == ["revenue", "competitive", "outlook"]
    assert out["risk_context"] == []


@pytest.mark.parametrize("risk_context, used", [(["RISK TEXT"], "RISK TEXT"), ([], "REPORT TEXT")])
def test_the_risk_step_reads_the_risk_passages(monkeypatch, risk_context, used):
    prompts = []
    monkeypatch.setattr(ra, "chat", lambda messages, **_: prompts.append(messages) or "[]")
    ra.risk_agent(
        {"company_name": "X", "retrieved_context": ["REPORT TEXT"], "risk_context": risk_context}
    )
    text = prompts[0][0]["content"]
    assert used in text and ("REPORT TEXT" in text) == (used == "REPORT TEXT")


def test_the_risk_step_also_gets_what_got_worse_this_year(monkeypatch):
    # Two passages of Management's Discussion that the risk search did not already find.
    found = {"risk": ["r0", "m0"], "section 7": ["m0", "m1", "m2", "m3"]}
    out = _run(monkeypatch, lambda topic: found.get(topic, []))
    assert out["risk_context"] == ["r0", "m0"]
    assert out["discussion_context"] == ["m1", "m2"]


def test_the_two_blocks_have_their_own_space(monkeypatch):
    prompts = []
    monkeypatch.setattr(ra, "chat", lambda messages, **_: prompts.append(messages) or "[]")
    state = {"company_name": "X", "risk_context": ["R" * 9000], "discussion_context": ["M" * 9000]}
    ra.risk_agent(state)
    text = prompts[0][0]["content"]
    assert (text.count("R" * 4000), text.count("M" * 2000)) == (1, 1)
    assert "R" * 4001 not in text and "M" * 2001 not in text
    assert text.count("<<<UNTRUSTED DATA") == text.count("<<<END UNTRUSTED DATA>>>") == 2


def test_a_filing_without_a_discussion_has_no_empty_block(monkeypatch):
    prompts = []
    monkeypatch.setattr(ra, "chat", lambda messages, **_: prompts.append(messages) or "[]")
    ra.risk_agent({"company_name": "X", "risk_context": ["R"], "discussion_context": []})
    assert "Management's Discussion" not in prompts[0][0]["content"]
