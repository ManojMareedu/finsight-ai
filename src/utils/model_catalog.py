"""Which approved models OpenRouter still offers for free, checked once a day.

This only ever removes models from the approved lists in config.py. A new free
model is never added by itself: test it first (docs/model-selection.md).
"""

import logging
import threading
import time
from typing import Any

import requests

from src.utils.config import get_settings

logger = logging.getLogger(__name__)

CHECK_EVERY_S = 86_400
RETRY_AFTER_FAILURE_S = 3_600

# ids: the free, non-expiring models at the last good check; None before one.
_state: dict[str, Any] = {"ids": None, "checked": 0.0}
_lock = threading.Lock()


def _fetch() -> list[dict]:
    url = get_settings().openrouter_base_url.rstrip("/") + "/models"
    r = requests.get(url, timeout=10)
    r.raise_for_status()
    return list(r.json()["data"])


def _is_free_and_staying(entry: dict) -> bool:
    price = entry.get("pricing") or {}
    return (
        str(entry.get("id", "")).endswith(":free")
        and price.get("prompt") == "0"
        and price.get("completion") == "0"
        and not entry.get("expiration_date")
    )


def refresh() -> None:
    """Read the live list. On any failure the last good list stays in use."""
    now = time.monotonic()
    try:
        ids = {e["id"] for e in _fetch() if _is_free_and_staying(e)}
        if not ids:
            raise ValueError("the model list came back without a single free model")
    except Exception as e:  # noqa: BLE001 - a failed check must never stop a report
        logger.warning("Model list check failed, keeping the last good list: %s", e)
        _state["checked"] = now - CHECK_EVERY_S + RETRY_AFTER_FAILURE_S
        return
    _state.update(ids=ids, checked=now)
    s = get_settings()
    for model in dict.fromkeys([*s.risk_models, *s.synthesis_models]):
        if model not in ids:
            logger.error("Approved model %s is no longer free or listed; skipping it", model)


def _refresh_in_background() -> None:
    def _run() -> None:
        if _lock.acquire(blocking=False):
            try:
                refresh()
            finally:
                _lock.release()

    threading.Thread(target=_run, daemon=True).start()


def usable(models: list[str]) -> list[str]:
    """The approved models that were still free at the last good check, in order.
    Before a first good check every approved model is allowed."""
    if time.monotonic() - _state["checked"] > CHECK_EVERY_S:
        _refresh_in_background()
    ids = _state["ids"]
    return [m for m in models if ids is None or m in ids]
