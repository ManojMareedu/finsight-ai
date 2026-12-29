"""Network-free tests for the model fallback chain in src/utils/llm_client.py.

The provider is a scripted fake: each model name maps to what it does."""

import logging
import threading
import time
from types import SimpleNamespace

import pytest
from pydantic import BaseModel

import src.utils.llm_client as llm
from src.utils.config import Settings
from src.utils.deadline import report_deadline


class _Schema(BaseModel):
    answer: str


class _HttpError(Exception):
    def __init__(self, status):
        super().__init__(f"HTTP {status}")
        self.status_code = status


GOOD = '{"answer": "ok"}'
CUT_OFF = ("length", '{"answer": "o')


@pytest.fixture
def provider(monkeypatch):
    """provider(script) installs the fake and returns the list of models called."""
    monkeypatch.setattr(llm, "_failures", {})
    monkeypatch.setattr(llm, "usable", lambda models: list(models))
    monkeypatch.setattr(llm.time, "sleep", lambda s: None)

    def install(script, **settings):
        called = []

        def create(**kwargs):
            model = kwargs["model"]
            called.append(model)
            does = script[model]
            if isinstance(does, list):
                does = does.pop(0)
            if callable(does):
                does = does()
            if isinstance(does, Exception):
                raise does
            finish, content = does if isinstance(does, tuple) else ("stop", does)
            return SimpleNamespace(
                model=model,
                usage=SimpleNamespace(prompt_tokens=1234, completion_tokens=56),
                choices=[
                    SimpleNamespace(finish_reason=finish, message=SimpleNamespace(content=content))
                ],
            )

        client = SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=create)))
        monkeypatch.setattr(llm, "get_llm_client", lambda: client)
        values = {
            "openrouter_api_key": "test",
            "primary_model": "",
            "risk_models": ["t/a:free", "t/b:free"],
            "synthesis_models": ["t/a:free", "t/b:free"],
            **settings,
        }
        config = Settings(_env_file=None, **values)
        monkeypatch.setattr(llm, "get_settings", lambda: config)
        return called

    return install


MESSAGES = [{"role": "user", "content": "hi"}]


@pytest.mark.parametrize(
    "bad",
    [
        _HttpError(404),
        _HttpError(429),
        _HttpError(503),
        "",
        "   ",
        None,
        CUT_OFF,
        "sorry, no JSON here",
        '{"wrong": 1}',
    ],
    ids=["404", "429", "503", "empty", "blank", "none", "cut-off", "prose", "wrong-schema"],
)
def test_a_bad_answer_moves_on_to_the_next_model(provider, bad):
    called = provider({"t/a:free": bad, "t/b:free": GOOD})
    used = []
    assert llm.structured_chat(MESSAGES, _Schema, used=used).answer == "ok"
    assert called == ["t/a:free", "t/b:free"]
    assert used == ["t/b:free"], "the report must credit the model that answered"


def test_the_free_router_is_tried_once_and_only_last(provider):
    called = provider({"t/a:free": "", "t/b:free": "", "openrouter/free": ""})
    with pytest.raises(llm.AllModelsFailedError):
        llm.chat(MESSAGES)
    assert called == ["t/a:free", "t/b:free", "openrouter/free"]


def test_a_made_up_first_model_still_gives_an_answer(provider):
    called = provider(
        {"made/up:free": _HttpError(404), "t/a:free": GOOD}, primary_model="made/up:free"
    )
    assert llm.chat(MESSAGES) == GOOD
    assert called == ["made/up:free", "t/a:free"]


def test_a_bad_key_stops_at_once(provider):
    # Every model would fail the same way; do not blame or skip the models.
    called = provider({"t/a:free": _HttpError(401)})
    with pytest.raises(llm.AllModelsFailedError):
        llm.chat(MESSAGES)
    assert called == ["t/a:free"] and llm._failures == {}


def test_a_silent_provider_is_cut_off_in_wall_clock_time(provider):
    """The SDK timeout only bounds the gap between bytes, and OpenRouter sends
    keep-alive whitespace, so a call could outlive any timeout we set."""

    def stall():
        threading.Event().wait(3)
        return GOOD

    called = provider({"t/a:free": stall, "t/b:free": GOOD}, llm_attempt_timeout_s=0.3)
    started = time.monotonic()
    assert llm.chat(MESSAGES) == GOOD
    assert time.monotonic() - started < 1.5
    assert called == ["t/a:free", "t/b:free"]


def test_more_backups_cannot_make_the_chain_longer(provider):

    def stall():
        threading.Event().wait(2)
        return GOOD

    models = [f"t/m{i}:free" for i in range(10)]
    provider(
        {m: stall for m in [*models, "openrouter/free"]},
        synthesis_models=models,
        llm_attempt_timeout_s=0.3,
        llm_chain_timeout_s=0.8,
        llm_min_attempt_s=0.1,
    )
    started = time.monotonic()
    with pytest.raises(llm.AllModelsFailedError):
        llm.chat(MESSAGES)
    assert time.monotonic() - started < 1.5


def test_the_report_deadline_caps_the_chain(provider):
    called = provider({"t/a:free": GOOD})
    with report_deadline(0.0):
        with pytest.raises(llm.AllModelsFailedError):
            llm.chat(MESSAGES)
    assert called == []


def test_a_model_is_skipped_for_ten_minutes_after_two_failures(provider, monkeypatch):
    now = {"t": 1000.0}
    monkeypatch.setattr(llm, "_now", lambda: now["t"])
    called = provider({"t/a:free": "", "t/b:free": GOOD})
    for _ in range(3):
        llm.chat(MESSAGES)
    assert called == ["t/a:free", "t/b:free", "t/a:free", "t/b:free", "t/b:free"]
    now["t"] += 599
    llm.chat(MESSAGES)
    assert called[-1] == "t/b:free" and called.count("t/a:free") == 2
    now["t"] += 2
    llm.chat(MESSAGES)
    assert called.count("t/a:free") == 3


def test_a_success_clears_earlier_failures(provider):
    provider({"t/a:free": ["", GOOD, "", GOOD], "t/b:free": GOOD})
    for _ in range(4):
        llm.chat(MESSAGES)
    assert "t/a:free" not in llm._failures


def test_a_named_model_never_falls_back(provider):
    """Evaluations: every score must belong to one known model."""
    called = provider({"t/x:free": _HttpError(503), "t/a:free": GOOD})
    with pytest.raises(llm.AllModelsFailedError):
        llm.chat(MESSAGES, model="t/x:free")
    assert called == ["t/x:free"] * 3


def test_a_pinned_run_never_falls_back(provider):
    called = provider({"t/x:free": ["", GOOD], "t/a:free": GOOD})
    with llm.pin_model("t/x:free"):
        assert llm.chat(MESSAGES) == GOOD
    assert called == ["t/x:free", "t/x:free"]


def test_chat_records_the_provider_token_counts(provider, caplog):
    provider({"t/a:free": GOOD})
    with caplog.at_level(logging.INFO, logger="llm.usage"):
        llm.chat(MESSAGES)
    assert any(
        "prompt_tokens=1234" in r.getMessage() and "completion_tokens=56" in r.getMessage()
        for r in caplog.records
    )


def test_a_slow_trace_export_does_not_delay_the_answer(provider, monkeypatch):
    from src.observability import tracer

    release = threading.Event()
    exporter = tracer.Exporter()
    exporter.enabled = True
    exporter._headers = {}
    monkeypatch.setattr(tracer, "get_exporter", lambda: exporter)
    monkeypatch.setattr(tracer.requests, "post", lambda *a, **k: release.wait(3))
    provider({"t/a:free": GOOD})
    started = time.monotonic()
    llm.chat(MESSAGES)
    assert time.monotonic() - started < 1
    release.set()


def test_hidden_reasoning_is_switched_off(provider, monkeypatch):
    """Measured 2026-12-29: the same models answered in 6-14 s without it and took
    44 s to over 60 s with it, for the same share of real quotes."""
    provider({"t/a:free": GOOD})
    completions = llm.get_llm_client().chat.completions
    sent = {}
    original = completions.create
    completions.create = lambda **kw: sent.update(kw) or original(**kw)
    llm.chat(MESSAGES)
    assert sent["extra_body"] == {"reasoning": {"enabled": False}}


def test_when_every_model_is_resting_the_longest_rested_one_is_still_tried(provider):
    called = provider(
        {"t/a:free": ["", "", GOOD], "t/b:free": ["", ""], "openrouter/free": ["", ""]}
    )
    for _ in range(2):
        with pytest.raises(llm.AllModelsFailedError):
            llm.chat(MESSAGES)
    assert llm.chat(MESSAGES) == GOOD, "a short outage must not close the app for ten minutes"
    assert called[6:] == ["t/a:free"], "one try, not the whole failing chain again"


def test_our_own_request_limit_is_not_blamed_on_the_models(provider):
    """OpenRouter's per-account limit refuses every free model alike."""

    class _AccountLimit(_HttpError):
        def __str__(self):
            return "Error code: 429 - Rate limit exceeded: free-models-per-min."

    called = provider({"t/a:free": _AccountLimit(429)})
    with pytest.raises(llm.AllModelsFailedError):
        llm.chat(MESSAGES)
    assert called == ["t/a:free"] and llm._failures == {}


def test_a_model_given_too_little_time_is_not_marked_as_failing(provider):
    def stall():
        threading.Event().wait(2)
        return GOOD

    provider(
        {"t/a:free": stall, "t/b:free": stall},
        llm_attempt_timeout_s=0.4,
        llm_chain_timeout_s=0.6,
        llm_min_attempt_s=0.1,
    )
    with pytest.raises(llm.AllModelsFailedError):
        llm.chat(MESSAGES)
    assert list(llm._failures) == ["t/a:free"], "t/b only got the 0.2 s that were left"


def test_one_stalled_try_does_not_eat_an_evaluations_other_tries(provider):
    def stall():
        threading.Event().wait(5)
        return GOOD

    called = provider({"t/x:free": [stall, GOOD]}, ragas_timeout=1, llm_min_attempt_s=0.1)
    assert llm.chat(MESSAGES, model="t/x:free") == GOOD
    assert called == ["t/x:free"] * 2
