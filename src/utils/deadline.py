"""One wall-clock limit for a whole report, shared by every step inside it."""

import contextvars
import math
import queue
import threading
import time
from contextlib import contextmanager
from typing import Any, Callable, Iterator

_ends_at: contextvars.ContextVar[float] = contextvars.ContextVar("report_ends_at", default=math.inf)


@contextmanager
def report_deadline(seconds: float) -> Iterator[None]:
    token = _ends_at.set(time.monotonic() + seconds)
    try:
        yield
    finally:
        _ends_at.reset(token)


def remaining() -> float:
    """Seconds left for this report; infinite outside one (evaluations, scripts)."""
    return _ends_at.get() - time.monotonic()


def call_with_limit(func: Callable[[], Any], seconds: float) -> Any:
    """func(), or TimeoutError after `seconds` of real time.

    HTTP client timeouts only bound the gap between two bytes. OpenRouter sends
    whitespace while a model is thinking, so such a call can outlive any of them.

    ponytail: an overrun call is abandoned, not cancelled; its daemon thread ends
    when the provider does. Stream and close the socket if threads ever pile up.
    """
    result: queue.Queue = queue.Queue(maxsize=1)

    def _run() -> None:
        try:
            result.put((True, func()))
        except BaseException as e:  # noqa: BLE001 - re-raised in the caller's thread
            result.put((False, e))

    threading.Thread(target=_run, daemon=True).start()
    try:
        ok, value = result.get(timeout=max(seconds, 0))
    except queue.Empty:
        raise TimeoutError(f"no complete answer within {seconds:.0f}s") from None
    if ok:
        return value
    raise value
