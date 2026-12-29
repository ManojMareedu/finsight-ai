"""Only free, fixed models may be configured, and a model that stops being free
or listed is dropped. Network-free."""

import pytest
from pydantic import ValidationError

import src.utils.model_catalog as catalog
from src.utils.config import Settings


def _settings(**values):
    return Settings(_env_file=None, openrouter_api_key="test", **values)


@pytest.mark.parametrize("field", ["risk_models", "synthesis_models"])
@pytest.mark.parametrize(
    "model",
    ["openrouter/auto", "openai/gpt-5", "openrouter/free", "~z-ai/glm-latest:free", "", ":free"],
)
def test_a_model_that_is_not_a_fixed_free_one_stops_startup(field, model):
    with pytest.raises(ValidationError):
        _settings(**{field: ["a/b:free", model]})


@pytest.mark.parametrize("field", ["primary_model", "eval_model", "ragas_judge_model"])
def test_single_model_settings_must_be_free_too(field):
    with pytest.raises(ValidationError):
        _settings(**{field: "openrouter/auto"})
    with pytest.raises(ValidationError):
        _settings(**{field: "openai/gpt-5"})


def test_the_free_router_as_primary_model_means_no_preference():
    # Existing .env files say openrouter/free. It stays the last try, never the first.
    assert _settings(primary_model="openrouter/free").primary_model == ""


def test_shipped_defaults_are_valid():
    s = _settings(primary_model="")
    assert s.risk_models and s.synthesis_models and s.eval_model


def _listing(**overrides):
    base = {
        "id": "a/b:free",
        "pricing": {"prompt": "0", "completion": "0"},
        "expiration_date": None,
    }
    return {**base, **overrides}


@pytest.fixture
def fresh(monkeypatch):
    monkeypatch.setattr(catalog, "_state", {"ids": None, "checked": 0.0})


def test_models_that_are_priced_expiring_or_gone_are_dropped(fresh, monkeypatch):
    monkeypatch.setattr(
        catalog,
        "_fetch",
        lambda: [
            _listing(id="ok/one:free"),
            _listing(id="paid/now:free", pricing={"prompt": "0.0000001", "completion": "0"}),
            _listing(id="paid/out:free", pricing={"prompt": "0", "completion": "0.1"}),
            _listing(id="going/away:free", expiration_date="2027-01-15"),
            _listing(id="new/model:free"),
        ],
    )
    catalog.refresh()
    approved = ["ok/one:free", "paid/now:free", "paid/out:free", "going/away:free", "gone/x:free"]
    # new/model:free is free and listed, and still never added.
    assert catalog.usable(approved) == ["ok/one:free"]


def test_a_failed_request_keeps_the_last_good_list(fresh, monkeypatch):
    monkeypatch.setattr(catalog, "_fetch", lambda: [_listing(id="ok/one:free")])
    catalog.refresh()

    def _down():
        raise RuntimeError("offline")

    monkeypatch.setattr(catalog, "_fetch", _down)
    catalog.refresh()
    assert catalog.usable(["ok/one:free", "gone/x:free"]) == ["ok/one:free"]


def test_an_empty_reply_is_a_failed_request(fresh, monkeypatch):
    monkeypatch.setattr(catalog, "_fetch", lambda: [])
    catalog.refresh()
    assert catalog.usable(["ok/one:free"]) == ["ok/one:free"]


def test_the_list_is_rechecked_after_a_day_without_blocking(fresh, monkeypatch):
    started = []
    monkeypatch.setattr(catalog, "_refresh_in_background", lambda: started.append(1))
    monkeypatch.setattr(catalog, "_fetch", lambda: [_listing(id="ok/one:free")])
    catalog.refresh()
    catalog.usable(["ok/one:free"])
    assert started == []
    catalog._state["checked"] -= 86_401
    catalog.usable(["ok/one:free"])
    assert started == [1]
