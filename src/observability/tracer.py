"""Langfuse tracing over OpenTelemetry (OTLP/HTTP JSON).

Langfuse Cloud switched off its legacy ingestion API and its v3 read API on
2026-11-16, so the pinned langfuse 2.x SDK has silently recorded nothing since.
Spans are now posted straight to Langfuse's OTel endpoint with ``requests`` and
read back through ``GET /api/public/v2/observations``: no SDK, no new dependency.

Optional by design: with no keys every call is a no-op, and a failed export is
logged, never raised, so tracing can never break a request.
"""

import atexit
import base64
import contextvars
import json
import logging
import os
import threading
import time
from dataclasses import dataclass, field
from functools import lru_cache
from typing import Any, Optional

import requests

from src.utils.config import get_settings

logger = logging.getLogger(__name__)

BATCH_SIZE = 50


@dataclass
class Span:
    """One Langfuse observation. A span with no parent is the trace's root."""

    name: str
    trace_id: str = field(default_factory=lambda: os.urandom(16).hex())
    span_id: str = field(default_factory=lambda: os.urandom(8).hex())
    parent_id: Optional[str] = None
    session_id: Optional[str] = None
    trace_name: Optional[str] = None
    start_ns: int = field(default_factory=time.time_ns)
    attributes: dict = field(default_factory=dict)

    def child(self, name: str) -> "Span":
        return Span(
            name=name,
            trace_id=self.trace_id,
            parent_id=self.span_id,
            session_id=self.session_id,
            trace_name=self.trace_name,
        )

    def end(self, error: Optional[str] = None) -> None:
        get_exporter().add(self, time.time_ns(), error)


# The span LLM calls made in this context nest under. Unset, each chat() call is
# its own trace; an eval sets it per question so retrieval and generation share
# one end-to-end trace.
current_trace: contextvars.ContextVar[Optional[Span]] = contextvars.ContextVar(
    "langfuse_current_trace", default=None
)


def start_trace(name: str, session_id: Optional[str] = None) -> Span:
    return Span(name=name, session_id=session_id, trace_name=name)


def generation_attributes(
    model: str, input_tokens: Optional[int], output_tokens: Optional[int]
) -> dict:
    attrs: dict[str, Any] = {
        "langfuse.observation.type": "generation",
        "langfuse.observation.model.name": model,
    }
    if input_tokens is not None or output_tokens is not None:
        attrs["langfuse.observation.usage_details"] = json.dumps(
            {"input": input_tokens or 0, "output": output_tokens or 0}
        )
    return attrs


def _attr(key: str, value: Any) -> dict:
    if isinstance(value, bool) or not isinstance(value, int):
        return {"key": key, "value": {"stringValue": str(value)}}
    return {"key": key, "value": {"intValue": str(value)}}


class Exporter:
    def __init__(self) -> None:
        s = get_settings()
        self.host = s.langfuse_host.rstrip("/")
        self.auth = (s.langfuse_public_key, s.langfuse_secret_key)
        self.enabled = bool(s.langfuse_public_key and s.langfuse_secret_key)
        self.buffer: list[dict] = []
        self.lock = threading.Lock()
        self.exporting = threading.Lock()
        self._headers: Optional[dict] = None

    def headers(self) -> dict:
        if self._headers is None:
            token = base64.b64encode(f"{self.auth[0]}:{self.auth[1]}".encode()).decode()
            h = {"Authorization": f"Basic {token}", "x-langfuse-ingestion-version": "4"}
            try:  # the project header makes ingestion real-time instead of delayed
                r = requests.get(f"{self.host}/api/public/projects", auth=self.auth, timeout=10)
                h["langfuse-project-id"] = r.json()["data"][0]["id"]
            except Exception as e:  # noqa: BLE001 - optional header
                logger.warning("Langfuse project id unavailable: %s", e)
            self._headers = h
        return self._headers

    def add(self, span: Span, end_ns: int, error: Optional[str]) -> None:
        if not self.enabled:
            return
        attrs = dict(span.attributes)
        if span.session_id:
            attrs["langfuse.session.id"] = span.session_id
        if span.trace_name:
            attrs["langfuse.trace.name"] = span.trace_name
        if error:
            attrs["langfuse.observation.level"] = "ERROR"
            attrs["langfuse.observation.status_message"] = error[:500]
        otlp = {
            "traceId": span.trace_id,
            "spanId": span.span_id,
            "name": span.name,
            "kind": 1,
            "startTimeUnixNano": str(span.start_ns),
            "endTimeUnixNano": str(end_ns),
            "attributes": [_attr(k, v) for k, v in attrs.items()],
            "status": {"code": 2, "message": error[:500]} if error else {"code": 1},
        }
        if span.parent_id:
            otlp["parentSpanId"] = span.parent_id
        with self.lock:
            self.buffer.append(otlp)
            full = len(self.buffer) >= BATCH_SIZE
        # A finished root means a finished trace: ship it now, so a quiet server
        # does not sit on spans until the batch fills. In the background: a slow
        # Langfuse must not add its timeouts to the report someone is waiting for.
        if full or span.parent_id is None:
            threading.Thread(target=self.flush, daemon=True).start()

    def flush(self) -> None:
        # One export at a time, so a caller that flushes before reading back (or at
        # exit) also waits for a background export already under way.
        with self.exporting:
            self._export()

    def _export(self) -> None:
        with self.lock:
            batch, self.buffer = self.buffer, []
        if not batch:
            return
        body = {
            "resourceSpans": [
                {
                    "resource": {"attributes": [_attr("service.name", "finsight-ai")]},
                    "scopeSpans": [{"scope": {"name": "finsight"}, "spans": batch}],
                }
            ]
        }
        try:
            r = requests.post(
                f"{self.host}/api/public/otel/v1/traces",
                json=body,
                headers=self.headers(),
                timeout=15,
            )
            r.raise_for_status()
        except Exception as e:  # noqa: BLE001 - tracing must never break a request
            logger.warning("Langfuse export of %d spans failed: %s", len(batch), e)


@lru_cache(maxsize=1)
def get_exporter() -> Exporter:
    exporter = Exporter()
    atexit.register(exporter.flush)
    return exporter


def fetch_session_observations(session_id: str) -> list[dict]:
    """Every observation of a session, read back from Langfuse's v2 API."""
    exporter = get_exporter()
    out: list[dict] = []
    cursor: Optional[str] = None
    while True:
        params: dict[str, Any] = {
            "sessionId": session_id,
            "fields": "core,basic,model,usage,metrics,trace_context",
            "limit": 1000,
        }
        if cursor:
            params["cursor"] = cursor
        r = requests.get(
            f"{exporter.host}/api/public/v2/observations",
            auth=exporter.auth,
            params=params,
            timeout=30,
        )
        r.raise_for_status()
        payload = r.json()
        out.extend(payload.get("data", []))
        cursor = (payload.get("meta") or {}).get("cursor")
        if not cursor:
            return out
