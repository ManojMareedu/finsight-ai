"""A request always ends before the page gives up, says which models wrote the
report, and never passes an old report off as a new one. Network-free."""

import base64
import collections
import json
import threading
import time

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

import src.agents.risk_agent as risk_module
import src.agents.synthesis_agent as syn_module
import src.api.routes.analyze as route
import src.ui.app as ui
import src.utils.report_store as store
from src.api.main import app
from src.models.schemas import AnalyzeRequest, DueDiligenceReport
from src.utils.config import Settings, get_settings
from src.utils.llm_client import AllModelsFailedError
from src.utils.pdf_generator import generate_pdf
from tests.test_pdf_generator import _pdf_text
from tests.test_ui_render import _Recorder

client = TestClient(app)

REPORT = {
    "company_name": "PFIZER INC",
    "report_date": "2026-02-20",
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
    "risk_model": "t/risk:free",
    "synthesis_model": "t/writer:free",
    "generated_on": "2026-12-01",
}


@pytest.fixture(autouse=True)
def _isolated(monkeypatch, sec_list):
    config = get_settings().model_copy()
    monkeypatch.setattr(route, "get_settings", lambda: config)
    monkeypatch.setattr(route, "_request_times", collections.defaultdict(list))
    monkeypatch.setattr(route, "_report_cache", {})
    monkeypatch.setattr(route, "_budget", {"day": "", "runs": 0})
    monkeypatch.setattr(route, "get_latest_10k_date", lambda cik: "2026-02-20")
    return config


def _models_down(state):
    raise AllModelsFailedError("No model gave a usable answer.")


# --- time limit ---------------------------------------------------------------


def test_the_limits_fit_inside_the_page_timeout():
    s = Settings(_env_file=None, openrouter_api_key="test")
    assert 2 * s.llm_chain_timeout_s < s.report_deadline_s
    assert s.report_deadline_s + route.GRACE_S + 10 <= ui.REQUEST_TIMEOUT_S


async def test_a_stuck_step_ends_in_a_clear_error_before_the_page_gives_up(monkeypatch, _isolated):
    # Called directly: TestClient closes its loop after a request, which waits for
    # the stuck thread. A real server keeps its loop, so this is what it sees.
    _isolated.report_deadline_s = 0.2
    monkeypatch.setattr(route, "GRACE_S", 0.1)
    monkeypatch.setattr(store, "SAMPLES_DIR", "/nonexistent")
    monkeypatch.setattr(route.workflow, "invoke", lambda s: threading.Event().wait(1.5))
    started = time.monotonic()
    with pytest.raises(HTTPException) as e:
        await route.analyze(AnalyzeRequest(company_name="Pfizer"))
    assert e.value.status_code == 504 and "too long" in e.value.detail
    assert time.monotonic() - started < 1


def test_the_report_deadline_reaches_the_agents(monkeypatch):
    """The limit travels in a context variable; LangGraph must carry it along."""
    import src.graph.workflow as wf
    from src.utils.deadline import remaining, report_deadline

    seen = []
    for name in ("research_agent", "filing_agent", "risk_agent", "synthesis_agent"):
        monkeypatch.setattr(wf, name, lambda state: seen.append(remaining()) or {"iterations": 1})
    with report_deadline(50):
        wf.build_workflow().invoke({"company_name": "x", "iterations": 0})
    assert len(seen) == 4 and all(0 < s <= 50 for s in seen)


# --- which model wrote it ------------------------------------------------------


def test_the_report_names_the_models_that_wrote_it(monkeypatch):
    def fake_chat(messages, used, **kwargs):
        used.append("t/risk:free")
        return json.dumps([{"category": "A", "description": "d", "severity": "HIGH"}])

    def fake_structured(messages, schema, used, **kwargs):
        used.append("t/writer:free")
        return DueDiligenceReport(**{**REPORT, "risk_model": "liar", "synthesis_model": "liar"})

    monkeypatch.setattr(risk_module, "chat", fake_chat)
    monkeypatch.setattr(syn_module, "structured_chat", fake_structured)
    monkeypatch.setattr(syn_module, "get_company_cik", lambda c: None)
    state = {"company_name": "PFIZER INC", "retrieved_context": ["text"]}
    state |= risk_module.risk_agent(state)
    report = syn_module.synthesis_agent(state)["final_report"]
    assert report["risk_model"] == "t/risk:free"
    assert report["synthesis_model"] == "t/writer:free"
    assert report["generated_on"] == time.strftime("%Y-%m-%d", time.gmtime())


def test_the_model_is_not_asked_to_name_itself():
    prompt_schema = json.dumps(DueDiligenceReport.model_json_schema())
    for field in ("risk_model", "synthesis_model", "generated_on"):
        assert field not in prompt_schema


def _shown(report, monkeypatch, **kwargs):
    rec = _Recorder()
    monkeypatch.setattr(ui, "st", rec)
    ui.render_report(report, **kwargs)
    return " | ".join(text for _, text in rec.calls)


def test_page_and_pdf_show_the_models(monkeypatch):
    page = _shown(REPORT, monkeypatch)
    assert "t/risk:free" in page and "t/writer:free" in page
    pdf = _pdf_text(generate_pdf(DueDiligenceReport(**REPORT)))
    assert "t/risk:free" in pdf and "t/writer:free" in pdf


# --- saved reports --------------------------------------------------------------


def test_a_finished_report_survives_a_restart(monkeypatch):
    monkeypatch.setattr(route.workflow, "invoke", lambda s: {"final_report": dict(REPORT)})
    assert client.post("/analyze", json={"company_name": "Pfizer"}).status_code == 200
    route._report_cache.clear()  # what a restart does
    monkeypatch.setattr(route.workflow, "invoke", _models_down)
    r = client.post("/analyze", json={"company_name": "Pfizer"})
    # The filing has not changed, so this is the current report, not a sample.
    assert r.status_code == 200 and r.json()["saved_sample_from"] is None


def test_a_degraded_report_is_not_saved_or_cached(monkeypatch, _isolated):
    bad = {**REPORT, "degraded": True}
    monkeypatch.setattr(route.workflow, "invoke", lambda s: {"final_report": bad})
    assert client.post("/analyze", json={"company_name": "Pfizer"}).status_code == 200
    assert route._report_cache == {} and store.load("78003") is None


def test_when_every_model_fails_a_labelled_sample_is_shown(monkeypatch):
    store.save("78003", REPORT)
    monkeypatch.setattr(route, "get_latest_10k_date", lambda cik: "2026-12-20")  # now out of date
    monkeypatch.setattr(route.workflow, "invoke", _models_down)
    body = client.post("/analyze", json={"company_name": "Pfizer", "include_pdf": True}).json()
    assert body["saved_sample_from"] == "2026-12-01"
    assert body["report"]["company_name"] == "PFIZER INC"

    label = "Saved sample from 2026-12-01, not live"
    assert label in _pdf_text(base64.b64decode(body["pdf_base64"]))
    assert label in _shown(body["report"], monkeypatch, saved_from=body["saved_sample_from"])


def test_a_sample_of_another_company_says_whose_it_is(monkeypatch, tmp_path):
    samples = tmp_path / "samples"
    samples.mkdir()
    (samples / "320193.json").write_text(json.dumps({**REPORT, "company_name": "Apple Inc."}))
    monkeypatch.setattr(store, "SAMPLES_DIR", str(samples))
    monkeypatch.setattr(route.workflow, "invoke", _models_down)
    body = client.post("/analyze", json={"company_name": "Pfizer"}).json()
    assert body["company"] == "Apple Inc." and body["saved_sample_from"] == "2026-12-01"
    assert route._report_cache == {}, "a sample must never become Pfizer's report"
    page = _shown(body["report"], monkeypatch, saved_from="2026-12-01", asked_for="Pfizer")
    assert "This is Apple Inc., not Pfizer" in page


def test_with_no_sample_the_failure_is_plain(monkeypatch):
    monkeypatch.setattr(store, "SAMPLES_DIR", "/nonexistent")
    monkeypatch.setattr(route.workflow, "invoke", _models_down)
    r = client.post("/analyze", json={"company_name": "Pfizer"})
    assert r.status_code == 503 and "free models" in r.json()["detail"]


def test_a_damaged_saved_file_is_ignored():
    store.save("78003", REPORT)
    assert store.load("78003") is not None
    with open(store._path("78003"), "w") as f:
        f.write('{"company_na')
    assert store.load("78003") is None


def test_a_degraded_report_is_reused_for_ten_minutes_only(monkeypatch):
    """Toyota files no 10-K, so its report is always degraded: 40 requests for it
    used up the day's runs for everyone."""
    runs = []
    bad = {**REPORT, "degraded": True}
    monkeypatch.setattr(route.workflow, "invoke", lambda s: runs.append(1) or {"final_report": bad})
    now = {"t": 1000.0}
    monkeypatch.setattr(route, "_now", lambda: now["t"])
    for _ in range(3):
        assert client.post("/analyze", json={"company_name": "Pfizer"}).status_code == 200
    assert len(runs) == 1 and route._budget["runs"] == 1
    now["t"] += route._DEGRADED_TTL_S + 1
    client.post("/analyze", json={"company_name": "Pfizer"})
    assert len(runs) == 2


def test_a_report_no_model_could_write_gives_its_daily_run_back(monkeypatch):
    monkeypatch.setattr(route.workflow, "invoke", _models_down)
    client.post("/analyze", json={"company_name": "Pfizer"})
    assert route._budget["runs"] == 0


def test_the_deadline_includes_looking_the_company_up(monkeypatch):
    from src.utils.deadline import remaining

    seen = []
    real = route.resolve_company
    monkeypatch.setattr(route, "resolve_company", lambda *a: seen.append(remaining()) or real(*a))
    monkeypatch.setattr(route.workflow, "invoke", lambda s: {"final_report": dict(REPORT)})
    client.post("/analyze", json={"company_name": "Pfizer"})
    assert seen[0] <= get_settings().report_deadline_s


@pytest.mark.parametrize("missing", ["financial_metrics", "retrieved_context"])
def test_a_report_missing_a_source_says_so(monkeypatch, missing):
    """A failed SEC download used to be saved as Pfizer's full report for a year."""
    monkeypatch.setattr(
        syn_module, "structured_chat", lambda messages, schema, used, **k: schema(**REPORT)
    )
    monkeypatch.setattr(syn_module, "get_company_cik", lambda c: None)
    state = {
        "company_name": "PFIZER INC",
        "retrieved_context": ["text"],
        "financial_metrics": {"revenue": "$62.58B"},
        "degraded": False,
    }
    assert syn_module.synthesis_agent(state)["final_report"]["degraded"] is False
    state[missing] = type(state[missing])()
    assert syn_module.synthesis_agent(state)["final_report"]["degraded"] is True


def test_downloads_carry_the_name_of_the_company_inside():
    report = {**REPORT, "company_name": "BANK OF AMERICA CORP /DE/"}
    name, text = ui.json_download(report, saved_from="2026-12-01")
    assert name.startswith("finsight_BANK_OF_AMERICA_CORP_DE_2") and name.endswith(".json")
    assert json.loads(text)["saved_sample_from"] == "2026-12-01"
    assert "saved_sample_from" not in json.loads(ui.json_download(report, saved_from=None)[1])
