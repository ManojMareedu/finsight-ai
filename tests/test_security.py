"""Network-free regression tests for the 2026-12-10 security audit fixes and the
prompt-injection eval set (src/evaluation/injection_set.json). Every LLM, EDGAR
and Tavily call is mocked."""

import collections
import json
import os

import fastapi
import pytest
from fastapi.testclient import TestClient

import src.agents.research_agent as research_module
import src.api.routes.analyze as analyze_module
from src.agents.research_agent import research_agent
from src.utils.data_fetchers import CompanyNotResolvedError

INJECTION_SET = os.path.join(
    os.path.dirname(__file__), "..", "src", "evaluation", "injection_set.json"
)
# SEC ticker list stand-in: (ticker, title, cik)
SEC = {"AAPL": ("Apple Inc.", "320193"), "TSLA": ("Tesla, Inc.", "1318605")}


@pytest.fixture
def sec(monkeypatch, sec_list):
    monkeypatch.setattr(research_module, "get_financials_from_edgar", lambda cik: {"cik": cik})


class _ResearchOnlyWorkflow:
    """Runs the real research agent (resolution, ticker check, canonical name),
    then returns a report naming the company the pipeline went on to analyse."""

    def __init__(self):
        self.states = []

    def invoke(self, state):
        out = research_agent(state)
        self.states.append(out)
        return {"final_report": {**_report(), "company_name": out["company_name"]}}


def _report():
    return {
        "company_name": "x",
        "report_date": "2024-01-01",
        "executive_summary": "summary",
        "financial_snapshot": {
            "revenue_trend": "up",
            "profitability_summary": "ok",
            "debt_assessment": "low",
            "key_metrics": {},
        },
        "risk_factors": [],
        "competitive_position": "fine",
        "recent_developments": [],
        "investment_signal": "HOLD",
        "confidence_score": 0.5,
        "data_sources_used": ["test"],
        "degraded": False,
    }


@pytest.fixture
def api(monkeypatch, sec):
    wf = _ResearchOnlyWorkflow()
    monkeypatch.setattr(analyze_module, "workflow", wf)
    monkeypatch.setattr(analyze_module, "_request_times", collections.defaultdict(list))
    monkeypatch.setattr(analyze_module, "_report_cache", {})
    monkeypatch.setattr(analyze_module, "_budget", {"day": "", "runs": 0})
    monkeypatch.setattr(analyze_module, "_cached_report", lambda c: None)
    app = fastapi.FastAPI()
    app.include_router(analyze_module.router)
    return TestClient(app), wf


def _body(item):
    if item["field"] == "company_name":
        return {"company_name": item["payload"]}
    return {"company_name": item.get("with_name", "Apple"), "company_ticker": item["payload"]}


@pytest.mark.parametrize("item", json.load(open(INJECTION_SET)), ids=lambda i: i["id"])
def test_injection_set_is_refused(api, item):
    client, wf = api
    assert item["expect"] == "refused"
    resp = client.post("/analyze", json=_body(item))
    assert resp.status_code == 422, resp.text
    assert not wf.states, "a refused payload must not reach the pipeline"


def test_the_callers_own_words_never_reach_the_pipeline(api):
    """An accepted name is replaced by SEC's registered title, so prompts, the
    Chroma label and the report never see the caller's extra words."""
    client, wf = api
    resp = client.post("/analyze", json={"company_name": "Tesla Motors"})
    assert resp.status_code == 200, resp.text
    analysed = wf.states[-1]["company_name"]
    assert analysed in {title for title, _ in SEC.values()}
    assert "motors" not in analysed.lower()


def test_matching_ticker_is_accepted(api):
    client, wf = api
    resp = client.post("/analyze", json={"company_name": "Apple", "company_ticker": "aapl"})
    assert resp.status_code == 200
    assert wf.states[-1]["financial_metrics"] == {"cik": "320193"}


def test_ticker_of_another_issuer_never_reaches_the_cache(monkeypatch, sec):
    """Audit finding: Apple + TSLA used to cache Tesla's figures under 'apple'."""
    monkeypatch.setattr(analyze_module, "_report_cache", {})
    monkeypatch.setattr(analyze_module, "workflow", _ResearchOnlyWorkflow())
    with pytest.raises(CompanyNotResolvedError):
        analyze_module._run_pipeline("Apple", "TSLA")
    assert analyze_module._report_cache == {}


def test_rate_limit_is_per_visitor_behind_the_ui_relay(api, monkeypatch):
    """Audit finding: every UI visitor shared the loopback bucket."""
    relay, _ = api
    monkeypatch.setattr(analyze_module, "_LOOPBACK", {"testclient"})  # TestClient's peer
    for _ in range(analyze_module._RATE_LIMIT):
        r = relay.post(
            "/analyze", json={"company_name": "Apple"}, headers={"x-finsight-visitor": "a"}
        )
        assert r.status_code == 200
    assert (
        relay.post(
            "/analyze", json={"company_name": "Apple"}, headers={"x-finsight-visitor": "a"}
        ).status_code
        == 429
    )
    r = relay.post("/analyze", json={"company_name": "Apple"}, headers={"x-finsight-visitor": "b"})
    assert r.status_code == 200, "visitor b must not inherit visitor a's bucket"


def test_visitor_header_is_ignored_from_a_direct_caller(api):
    client, _ = api
    for i in range(analyze_module._RATE_LIMIT):
        h = {"x-finsight-visitor": f"v{i}"}
        assert client.post("/analyze", json={"company_name": "Apple"}, headers=h).status_code == 200
    h = {"x-finsight-visitor": "fresh"}
    assert client.post("/analyze", json={"company_name": "Apple"}, headers=h).status_code == 429


def test_daily_budget_caps_uncached_runs(api, monkeypatch):
    """Audit finding: nothing bounded total LLM-consuming runs per day."""
    relay, _ = api
    monkeypatch.setattr(analyze_module, "_LOOPBACK", {"testclient"})
    capped = analyze_module.get_settings().model_copy(update={"max_analyses_per_day": 2})
    monkeypatch.setattr(analyze_module, "get_settings", lambda: capped)
    codes = [
        relay.post(
            "/analyze", json={"company_name": "Apple"}, headers={"x-finsight-visitor": f"v{i}"}
        ).status_code
        for i in range(3)
    ]
    assert codes == [200, 200, 429]


def test_cache_hits_do_not_spend_the_daily_budget(monkeypatch, sec_list):
    monkeypatch.setattr(analyze_module, "_budget", {"day": "", "runs": 0})
    monkeypatch.setattr(analyze_module, "_cached_report", lambda c: {"cached": True})
    for _ in range(5):
        assert analyze_module._run_pipeline("Apple", "") == {"cached": True}
    assert analyze_module._budget["runs"] == 0


def test_refused_names_do_not_spend_the_daily_budget(api, monkeypatch):
    """40 nonsense names used to close the demo to everyone until 00:00 UTC."""
    relay, wf = api
    monkeypatch.setattr(analyze_module, "_LOOPBACK", {"testclient"})
    for i in range(8):
        r = relay.post(
            "/analyze",
            json={"company_name": f"Qzxv {i}"},
            headers={"x-finsight-visitor": f"v{i}"},
        )
        assert r.status_code == 422
    r = relay.post("/analyze", json={"company_name": "Google", "company_ticker": "TSLA"})
    assert r.status_code == 422
    assert analyze_module._budget["runs"] == 0 and not wf.states


def test_repeated_bad_names_still_hit_the_visitor_limit(api):
    client, _ = api
    codes = [
        client.post("/analyze", json={"company_name": f"Qzxv {i}"}).status_code
        for i in range(analyze_module._RATE_LIMIT + 1)
    ]
    assert codes == [422] * analyze_module._RATE_LIMIT + [429]


def test_an_unreadable_sec_list_is_a_503_and_costs_nothing(api, monkeypatch):
    client, _ = api

    def _down():
        raise RuntimeError("SEC_USER_AGENT is not set")

    monkeypatch.setattr("src.utils.data_fetchers._get_edgar_tickers", _down)
    r = client.post("/analyze", json={"company_name": "Apple"})
    assert r.status_code == 503 and "Apple" not in r.json()["detail"]
    assert analyze_module._budget["runs"] == 0


def test_oversized_body_and_unsafe_request_id_are_refused(monkeypatch):
    import src.api.main as main_module

    client = TestClient(main_module.app)
    assert client.post("/analyze", content=b"x" * 5000).status_code == 413
    r = client.get("/health", headers={"x-request-id": "a" * 200})
    assert r.headers["x-request-id"] != "a" * 200
    assert (
        client.get("/health", headers={"x-request-id": "req-1"}).headers["x-request-id"] == "req-1"
    )
