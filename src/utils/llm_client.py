import contextvars
import json
import logging
import threading
import time
from contextlib import contextmanager
from functools import lru_cache
from typing import Any, Callable, Iterator, Optional

from openai import OpenAI

from src.observability.llm_metering import record_llm_call
from src.observability.tracer import current_trace, generation_attributes, start_trace
from src.utils.config import FREE_ROUTER, get_settings
from src.utils.deadline import call_with_limit, remaining
from src.utils.model_catalog import usable
from src.utils.retry import backoff_delay

logger = logging.getLogger(__name__)


class AllModelsFailedError(RuntimeError):
    """No model gave a usable answer within the time allowed."""


class BadAnswerError(ValueError):
    """The provider replied, but with nothing usable: empty, cut off or malformed."""


@lru_cache(maxsize=1)
def get_llm_client() -> OpenAI:
    settings = get_settings()
    return OpenAI(
        api_key=settings.openrouter_api_key,
        base_url=settings.openrouter_base_url,
        # We own retries (see chat); the SDK's own would multiply on top of them.
        # This timeout only catches a dead connection: call_with_limit is what
        # bounds a call.
        max_retries=0,
        timeout=settings.llm_attempt_timeout_s,
    )


def _normalize_messages(messages: list) -> list:
    """
    Merge all system messages into the first user message.

    Some free models on OpenRouter (Gemma, Phi, etc.) reject the
    'system' role entirely and return a 400 error. By folding system
    content into the user turn we stay compatible with every model
    in the fallback chain.

    F-3: this is also why the untrusted-data warning in risk_agent/
    synthesis_agent can't live in a dedicated system turn — there isn't one
    by the time a request reaches OpenRouter. Putting it at the front of the
    folded user message wouldn't buy more than the delimiters already do:
    the whole reason this folding exists is that these free models are
    inconsistent about honoring instruction priority in the first place, so
    a leading "treat this as data" sentence is competing on the same terms
    as everything after it. The actual mitigation is at the data boundary
    (wrap_untrusted's inline delimiters around each untrusted block), not in
    a preamble whose position this format can't make authoritative.
    """
    system_parts: list[str] = []
    other_messages: list[dict] = []

    for msg in messages:
        if msg.get("role") == "system":
            system_parts.append(msg["content"])
        else:
            other_messages.append(dict(msg))  # copy so we don't mutate caller's list

    if not system_parts:
        return other_messages

    system_block = "\n\n".join(system_parts)

    # Find the first user message and prepend the system block to it
    for msg in other_messages:
        if msg.get("role") == "user":
            msg["content"] = f"{system_block}\n\n{msg['content']}"
            return other_messages

    # No user message found — add one carrying the system content
    other_messages.insert(0, {"role": "user", "content": system_block})
    return other_messages


# --- Which model to ask ------------------------------------------------------

_pinned: contextvars.ContextVar[Optional[str]] = contextvars.ContextVar(
    "pinned_model", default=None
)


@contextmanager
def pin_model(model: str) -> Iterator[None]:
    """Every chat() inside uses this one model and never falls back."""
    token = _pinned.set(model)
    try:
        yield
    finally:
        _pinned.reset(token)


# model -> (failures in a row, time of the last one). Per process, like the caches.
_failures: dict[str, tuple[int, float]] = {}
_failures_lock = threading.Lock()
_now = time.monotonic


def _cooling_down(model: str) -> bool:
    count, last = _failures.get(model, (0, 0.0))
    return count >= 2 and _now() - last < get_settings().llm_cooldown_s


def _record(model: str, ok: bool) -> None:
    with _failures_lock:
        if ok:
            _failures.pop(model, None)
        else:
            _failures[model] = (_failures.get(model, (0, 0.0))[0] + 1, _now())


def _chain(step: str) -> list[str]:
    s = get_settings()
    approved = usable(s.risk_models if step == "risk" else s.synthesis_models)
    # primary_model is the owner's explicit choice, so it is not filtered by the
    # daily list; if it is gone it fails in under a second and the chain moves on.
    models = list(dict.fromkeys([*filter(None, [s.primary_model]), *approved, FREE_ROUTER]))
    # With every model resting, still try the one that has rested longest: a short
    # outage must not close the app for the whole cooldown.
    return [m for m in models if not _cooling_down(m)] or [
        min(models, key=lambda m: _failures[m][1])
    ]


# --- Asking it ---------------------------------------------------------------


def _ask(model: str, messages: list, limit: float, generation: Any) -> tuple[str, str]:
    """(answer, model that wrote it) from one request, or an exception."""
    settings = get_settings()
    response = call_with_limit(
        lambda: get_llm_client().chat.completions.create(
            model=model,
            messages=messages,
            max_tokens=settings.llm_max_tokens,
            temperature=settings.llm_temperature,
            # Hidden reasoning made the same free models 4 to 10 times slower with
            # no gain here (docs/model-selection.md). A model that insists on it
            # answers 400 and the chain moves on.
            extra_body={"reasoning": {"enabled": False}},
        ),
        limit,
    )
    # openrouter/free serves a different model per call: record the real one.
    served = getattr(response, "model", None) or model
    usage = getattr(response, "usage", None)
    record_llm_call(served, usage)
    generation.attributes.update(
        generation_attributes(
            served,
            getattr(usage, "prompt_tokens", None),
            getattr(usage, "completion_tokens", None),
        )
    )
    # A provider error can arrive as a 200 with no choices in it.
    if not getattr(response, "choices", None):
        raise BadAnswerError("reply without an answer")
    choice = response.choices[0]
    text = choice.message.content or ""
    if getattr(choice, "finish_reason", None) == "length":
        raise BadAnswerError("answer cut off at the token limit")
    if not text.strip():
        raise BadAnswerError("empty answer")
    return text, served


def chat(
    messages: list,
    model: Optional[str] = None,
    attempts: int = 3,
    *,
    step: str = "synthesis",
    validate: Optional[Callable[[str], Any]] = None,
    used: Optional[list] = None,
) -> str:
    """The first usable answer from the step's chain of free models.

    An answer is usable if it is complete, not empty, and `validate` does not
    raise on it. All models share one time limit, so a longer chain cannot make a
    report slower. The model that answered is appended to `used`.

    With `model` given, or inside pin_model(), only that model is asked, up to
    `attempts` times: an evaluation score must belong to one known model.
    """
    settings = get_settings()
    normalized = _normalize_messages(messages)
    fixed = model or _pinned.get()
    candidates = [fixed] * attempts if fixed else _chain(step)
    ends = time.monotonic() + (
        attempts * settings.ragas_timeout if fixed else settings.llm_chain_timeout_s
    )

    # Langfuse: one generation per chat() call, carrying the model that actually
    # answered, its token usage and its latency (failed tries included). Nested
    # under current_trace when a caller set one; a no-op without Langfuse keys.
    parent = current_trace.get()
    generation = parent.child("llm_chat") if parent else start_trace("llm_chat")
    generation.attributes.update(
        generation_attributes(candidates[0] if candidates else "none", None, None)
    )

    tried: list[str] = []
    for i, name in enumerate(candidates):
        left = min(ends - time.monotonic(), remaining())
        if left < settings.llm_min_attempt_s:
            tried.append("out of time")
            break
        full_turn = settings.ragas_timeout if fixed else settings.llm_attempt_timeout_s
        limit = min(left, full_turn)
        started = time.monotonic()
        try:
            text, served = _ask(name, normalized, limit, generation)
            if validate:
                try:
                    validate(text)
                except Exception as e:
                    raise BadAnswerError(f"invalid answer: {str(e)[:200]}") from e
        except Exception as e:  # noqa: BLE001 - any failure means: try the next model
            tried.append(f"{name}: {type(e).__name__} {str(e)[:120]}")
            logger.warning(
                f"LLM try failed (step={step}, model={name}, "
                f"after {time.monotonic() - started:.1f}s): {type(e).__name__}: {str(e)[:300]}"
            )
            status = getattr(e, "status_code", None)
            # The key or the account's own request limit, not the model: every other
            # one fails too, and none of them is to blame.
            if status == 401 or (status == 429 and "free-models-per-" in str(e)):
                break
            if not fixed:
                # Cut off early by our clock is not the model's failure either.
                if not (isinstance(e, TimeoutError) and limit < full_turn):
                    _record(name, ok=False)
            elif status in (400, 402, 403, 404):
                break  # asking the same model again cannot help
            elif i < len(candidates) - 1:
                time.sleep(backoff_delay(i))
            continue
        if not fixed:
            _record(name, ok=True)
        if used is not None:
            used.append(served)
        generation.end()
        return text

    message = "No model gave a usable answer. " + ("; ".join(tried) or "all are cooling down")
    logger.error(f"LLM call failed (step={step}): {message}")
    generation.end(error=message)
    raise AllModelsFailedError(message)


def extract_json(raw: str, opening: str = "{", closing: str = "}") -> str:
    """The outermost JSON object (or array) in a reply that may wrap it in
    markdown fences or prose."""
    start, end = raw.find(opening), raw.rfind(closing) + 1
    if start == -1 or end <= start:
        raise ValueError("no JSON found in the answer")
    return raw[start:end]


def structured_chat(
    messages: list,
    schema,
    model: Optional[str] = None,
    *,
    step: str = "synthesis",
    used: Optional[list] = None,
):
    """chat() whose answer must match a pydantic schema; an answer that does not
    counts as a failure, so the next model gets its turn."""
    schema_json = json.dumps(schema.model_json_schema(), indent=2)

    # Copy messages and append schema instruction to the last message
    augmented = [dict(m) for m in messages]
    augmented[-1]["content"] = (
        augmented[-1]["content"] + f"\n\nReturn ONLY valid JSON matching this schema. "
        f"No markdown. No explanation. JSON only.\n\n{schema_json}"
    )

    def parse(raw: str):
        return schema.model_validate_json(extract_json(raw))

    return parse(chat(augmented, model, step=step, validate=parse, used=used))
