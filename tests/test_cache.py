"""Unit tests for the per-company response cache in
src/api/routes/analyze.py (item 20).

A cache hit must skip workflow.invoke entirely — that's the whole point, it's
what avoids re-running every LLM call for a repeat request. The TTL is not a
clock: it's keyed on the 10-K filing date, so a fresh filing invalidates the
entry instead of it going stale on a timer (or serving forever)."""

import collections
import datetime
import json

import fastapi
import pytest
from fastapi.testclient import TestClient

import src.api.routes.analyze as analyze_module
from src.utils import report_store

_REPORT = {
    "company_name": "Apple",
    "report_date": "2024-01-01",
    "executive_summary": "Doing fine.",
    "financial_snapshot": {
        "revenue_trend": "up",
        "profitability_summary": "positive",
        "debt_assessment": "low",
        "key_metrics": {"fiscal_year_end": "2023-12-31"},
    },
    "risk_factors": [],
    "competitive_position": "strong",
    "recent_developments": [],
    "investment_signal": "HOLD",
    "confidence_score": 0.8,
    "data_sources_used": ["SEC_10K"],
}


@pytest.fixture(autouse=True)
def _isolate_state(monkeypatch, sec_list):
    monkeypatch.setattr(analyze_module, "_report_cache", {})
    monkeypatch.setattr(analyze_module, "_request_times", collections.defaultdict(list))
    monkeypatch.setattr(analyze_module, "_API_KEY", "")


@pytest.fixture
def client():
    app = fastapi.FastAPI()
    app.include_router(analyze_module.router)
    return TestClient(app)


def test_second_request_within_ttl_skips_workflow(monkeypatch, client):
    calls = {"n": 0}

    def _invoke(state):
        calls["n"] += 1
        return {"final_report": dict(_REPORT)}

    monkeypatch.setattr(analyze_module.workflow, "invoke", _invoke)
    monkeypatch.setattr(analyze_module, "get_latest_10k_date", lambda cik: "2024-01-01")

    r1 = client.post("/analyze", json={"company_name": "Apple"})
    assert r1.status_code == 200
    assert calls["n"] == 1

    r2 = client.post("/analyze", json={"company_name": "Apple"})
    assert r2.status_code == 200
    assert calls["n"] == 1, "cache hit must not re-invoke the workflow"


def test_newer_filing_date_invalidates_cache(monkeypatch, client):
    calls = {"n": 0}

    def _invoke(state):
        calls["n"] += 1
        return {"final_report": dict(_REPORT)}

    monkeypatch.setattr(analyze_module.workflow, "invoke", _invoke)
    # A newer 10-K than the one baked into _REPORT ("2024-01-01") — the
    # freshness check only runs once a cached entry exists, i.e. from the
    # second request onward.
    monkeypatch.setattr(analyze_module, "get_latest_10k_date", lambda cik: "2025-06-01")

    r1 = client.post("/analyze", json={"company_name": "Apple"})
    assert calls["n"] == 1
    assert r1.json()["report"]["report_date"] == "2024-01-01"

    r2 = client.post("/analyze", json={"company_name": "Apple"})
    assert r2.status_code == 200
    assert calls["n"] == 2, "a newer 10-K filing date must invalidate the cached entry"


def test_a_changed_10k_invalidates_cache(monkeypatch, client):
    """An amendment keeps the 10-K's own date, so the date alone would not show it."""
    calls = {"n": 0}

    def _invoke(state):
        calls["n"] += 1
        return {"final_report": dict(_REPORT)}

    monkeypatch.setattr(analyze_module.workflow, "invoke", _invoke)
    monkeypatch.setattr(analyze_module, "get_latest_10k_date", lambda cik: "2024-01-01")
    client.post("/analyze", json={"company_name": "Apple"})
    monkeypatch.setattr(analyze_module, "changed_10k_since", lambda cik, day: True)
    client.post("/analyze", json={"company_name": "Apple"})
    assert calls["n"] == 2


def test_freshness_check_failure_falls_back_to_recompute(monkeypatch, client):
    """If EDGAR can't be reached to confirm freshness, recompute rather than
    risk serving a stale report."""
    calls = {"n": 0}

    def _invoke(state):
        calls["n"] += 1
        return {"final_report": dict(_REPORT)}

    monkeypatch.setattr(analyze_module.workflow, "invoke", _invoke)

    def _boom(cik):
        raise RuntimeError("EDGAR unreachable")

    monkeypatch.setattr(analyze_module, "get_latest_10k_date", _boom)

    client.post("/analyze", json={"company_name": "Apple"})
    client.post("/analyze", json={"company_name": "Apple"})
    assert calls["n"] == 2


def test_spellings_of_one_company_share_one_cached_report(monkeypatch, client):
    calls = {"n": 0}

    def _invoke(state):
        calls["n"] += 1
        return {"final_report": dict(_REPORT)}

    monkeypatch.setattr(analyze_module.workflow, "invoke", _invoke)
    monkeypatch.setattr(analyze_module, "get_latest_10k_date", lambda cik: "2024-01-01")
    for name in ("Apple", "apple inc", "AAPL"):
        assert client.post("/analyze", json={"company_name": name}).status_code == 200
    assert calls["n"] == 1


def test_a_refused_pair_stores_nothing_and_the_real_name_still_works(monkeypatch, client):
    """Google + TSLA used to leave Tesla's report under "google" for everyone."""
    analysed = []

    def _invoke(state):
        analysed.append(state["company_name"])
        return {"final_report": {**_REPORT, "company_name": state["company_name"]}}

    monkeypatch.setattr(analyze_module.workflow, "invoke", _invoke)
    bad = client.post("/analyze", json={"company_name": "Google", "company_ticker": "TSLA"})
    assert bad.status_code == 422 and "Tesla" in bad.json()["detail"]
    assert analyze_module._report_cache == {}

    good = client.post("/analyze", json={"company_name": "Google"})
    assert good.json()["report"]["company_name"] == "Alphabet Inc."
    assert good.json()["company"] == "Alphabet Inc."
    assert analysed == ["Alphabet Inc."]


@pytest.mark.parametrize("days, sources, again", [(8, True, 2), (6, True, 1), (300, False, 1)])
def test_a_report_with_web_pages_is_written_again_after_a_week(
    monkeypatch, client, days, sources, again
):
    written = datetime.datetime.now(datetime.timezone.utc).date() - datetime.timedelta(days=days)
    page = {"fact": "f", "risk": False, "category": "c", "url": "https://x.example/1"}
    report = _REPORT | {"generated_on": f"{written}", "web_facts": [page] if sources else []}
    calls = []
    monkeypatch.setattr(
        analyze_module.workflow, "invoke", lambda s: calls.append(1) or {"final_report": report}
    )
    monkeypatch.setattr(analyze_module, "get_latest_10k_date", lambda cik: "2024-01-01")
    for _ in range(2):
        assert client.post("/analyze", json={"company_name": "Apple"}).status_code == 200
    assert len(calls) == again


def test_a_saved_report_from_before_the_labels_is_not_used(tmp_path):
    """It has web claims among the filing's risks, without the words "not verified"."""
    (tmp_path / "saved").mkdir()
    page = {"number": 1, "title": "t", "url": "https://x.example/1"}
    for old, usable in (({"web_sources": [page]}, False), ({"web_sources": []}, True)):
        (tmp_path / "saved" / "320193.json").write_text(json.dumps(_REPORT | old))
        assert (report_store.load("320193") is not None) == usable
