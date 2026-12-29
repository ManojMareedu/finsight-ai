"""RAG trust evaluation over 10-K filings: how far can FinSight's answers be believed?

Subcommands (all $0: OpenRouter ``:free`` models, local embeddings, optional
local Ollama judge, Langfuse free tier):

``build-qual``   Build the gold set: 50 questions over the pinned 10-K filings,
                 each with a gold answer, a verbatim evidence span and the 10-K
                 section it comes from (Item 1, 1A, 1C, 3, 7, 7A). Passages are
                 sampled at random from each section of the *cleanly parsed*
                 filing, not from the vector store, so the set does not inherit
                 the ingestion pipeline's blind spots. A free model drafts each
                 item; code rejects it unless the evidence is verbatim and the
                 answer is grounded in the passage.
``check-qual``   Re-verify every committed item offline (CI-safe).
``judge-check``  Validate candidate judges on answers of known quality before
                 any of them is allowed to report RAGAS numbers.
``run``          Retrieve + answer every question through the production
                 retriever and LLM client, score RAGAS faithfulness,
                 answer_relevancy, context_precision and context_recall, read
                 cost / latency p50-p95 / tokens for the run back from Langfuse,
                 classify why each weak item failed, and write
                 ``evaluation/results/trust_eval_latest.{json,md}``.
``retrieval``    The deterministic half of ``run`` (no LLM, no key): evidence
                 hit@k and MRR. Used by CI on every change.
``gate``         Fail (exit 1) when tracked scores drop below the committed
                 baseline by more than the tolerance. ``--accept`` promotes the
                 latest run to baseline.
``compare``      Before/after markdown for two run reports.

Numbers are out of scope here: production takes figures from XBRL, not from
RAG, and ``report_eval.numeric_accuracy`` scores those.
"""

import argparse
import datetime
import hashlib
import json
import logging
import math
import os
import random
import re
import shutil
import statistics
import time
import urllib.request
from collections import Counter
from difflib import SequenceMatcher
from typing import Any, Callable, Optional, cast

from src.evaluation.benchmark import (
    REGRESSION_TOLERANCE,
    _content_words,
    _percentile,
    append_history,
)
from src.evaluation.dataset import EMBEDDING_MODEL, load_snapshot
from src.evaluation.ragas_eval import score_with_coverage
from src.utils.config import Settings, get_settings

logger = logging.getLogger(__name__)

HERE = os.path.dirname(__file__)
QUAL_PATH = os.path.join(HERE, "qual_dataset.json")
RESULTS_DIR = "evaluation/results"
LATEST_PATH = os.path.join(RESULTS_DIR, "trust_eval_latest.json")
BASELINE_PATH = os.path.join(RESULTS_DIR, "trust_eval_baseline.json")
RETRIEVAL_PATH = os.path.join(RESULTS_DIR, "trust_eval_retrieval.json")
CACHE_DIR = os.path.join("data", "eval_cache")
SEED = 7
BOOTSTRAP_RESAMPLES = 2000
TARGET_ITEMS = 50
DEFAULT_GENERATOR = "meta/muse-ember-1.1:free"
# OpenRouter free models allow 20 requests/minute; stay under it so a 429 does
# not burn a candidate passage or a retry.
MIN_CALL_INTERVAL_S = 3.5

RAGAS_METRICS = ("faithfulness", "answer_relevancy", "context_precision", "context_recall")
# evidence_in_index is the sharp one: undoing the XBRL-header fix moves hit@8 by
# 0.04, inside the tolerance, but evidence_in_index by 0.14.
RETRIEVAL_GATED = ("evidence_in_index", "evidence_hit@8", "mrr")
GATED = RETRIEVAL_GATED + RAGAS_METRICS

SECTION_TITLES = {
    "1": "Business",
    "1A": "Risk Factors",
    "1C": "Cybersecurity",
    "3": "Legal Proceedings",
    "7": "Management's Discussion and Analysis",
    "7A": "Quantitative and Qualitative Disclosures About Market Risk",
}
# Used, in order, when a planned section is missing or too short in a filing.
FALLBACK_SECTIONS = ("1A", "7", "1")
MIN_SECTION_CHARS = 2000

# Human review of the generated set (sha256 of the passage, first 12 hex chars).
# A rejected passage is skipped on rebuild, so the next candidate fills its slot.
REVIEW_REJECTED = {
    "7284381cf7a8": "R-1: where governance documents are posted - boilerplate, not analysis",
    "63f04483e8ba": "NEE-1: where SEC filings are available - boilerplate, not analysis",
    "56260de56dbb": "SHOO-7: gold answer never states how Kurt Geiger relates to Steven Madden",
}

# A judge must rank the known-good answer above the known-bad one at least this
# often, and score at least this share of rows, before its numbers are reported.
JUDGE_MIN_PAIRWISE = 0.9
JUDGE_MIN_COVERAGE = 0.9

FABRICATED_CLAIM = (
    "{company} also disclosed that it will exit all of its operations in Europe "
    "by the end of next year."
)
_ABSTAIN = re.compile(
    r"(not (provided|mentioned|specified|available|stated|included|contain)"
    r"|does not (say|mention|specify|provide|contain|include)|no information"
    r"|cannot (be )?determined?|insufficient (information|context))",
    re.I,
)
_META_QUESTION = ("passage", "the text", "this excerpt", "the excerpt", "above")


class CostGuardError(RuntimeError):
    """A paid model was about to be called."""


def is_free(model: str) -> bool:
    return model.endswith(":free") or model == "openrouter/free"


def assert_free(*models: str) -> None:
    paid = [m for m in models if m and not is_free(m)]
    if paid:
        raise CostGuardError(
            f"Refusing paid model(s) {paid}: this account has no spend limit, so a "
            "non-:free slug would bill it. Use a ':free' model or 'openrouter/free'."
        )


def openrouter_usage(settings: Settings) -> Optional[float]:
    """Lifetime billed USD on the key, or None if it cannot be read."""
    try:
        req = urllib.request.Request(
            settings.openrouter_base_url.rstrip("/") + "/key",
            headers={"Authorization": f"Bearer {settings.openrouter_api_key}"},
        )
        with urllib.request.urlopen(req, timeout=15) as resp:  # noqa: S310 - fixed https URL
            return float(json.load(resp)["data"]["usage"])
    except Exception as e:  # noqa: BLE001 - a missing reading is reported, not fatal
        logger.warning("Could not read OpenRouter usage: %s", e)
        return None


# --------------------------------------------------------------------------- #
# Statistics
# --------------------------------------------------------------------------- #


def _finite(values: list) -> list[float]:
    return [
        float(v) for v in values if v is not None and not (isinstance(v, float) and math.isnan(v))
    ]


def bootstrap_ci(values: list, resamples: int = BOOTSTRAP_RESAMPLES) -> Optional[list[float]]:
    """Percentile-bootstrap 95% CI of the mean; None below two scored values."""
    vals = _finite(values)
    if len(vals) < 2:
        return None
    rng = random.Random(SEED)
    means = sorted(statistics.fmean(rng.choices(vals, k=len(vals))) for _ in range(resamples))
    return [round(means[int(0.025 * resamples)], 4), round(means[int(0.975 * resamples) - 1], 4)]


def summarize(values: list) -> dict:
    """Coverage-gated mean (see ragas_eval.score_with_coverage) plus its 95% CI."""
    out = score_with_coverage(values)
    out["ci95"] = bootstrap_ci(values) if out["value"] is not None else None
    return out


def pairwise_win_rate(better: list, worse: list) -> dict:
    """Share of item pairs where the known-better answer scored higher (ties 0.5)."""
    pairs = [(b, w) for b, w in zip(better, worse) if _finite([b]) and _finite([w])]
    if not pairs:
        return {"value": None, "pairs": 0}
    wins = sum(1.0 if b > w else 0.5 if b == w else 0.0 for b, w in pairs)
    return {"value": round(wins / len(pairs), 4), "pairs": len(pairs)}


# --------------------------------------------------------------------------- #
# Models and caching (reruns are free and resumable)
# --------------------------------------------------------------------------- #


def enable_judge_cache() -> None:
    from langchain_community.cache import SQLiteCache
    from langchain_core.globals import set_llm_cache

    os.makedirs(CACHE_DIR, exist_ok=True)
    set_llm_cache(SQLiteCache(database_path=os.path.join(CACHE_DIR, "judge.sqlite")))


def judge_llm(spec: str, settings: Settings):
    """``openrouter:<model>`` or ``ollama:<model>`` as a temperature-0 ChatOpenAI."""
    from langchain_openai import ChatOpenAI
    from pydantic import SecretStr

    provider, _, model = spec.partition(":")
    if provider == "ollama":
        return ChatOpenAI(
            model=model,
            base_url=settings.ollama_base_url,
            api_key=SecretStr("ollama"),
            temperature=0,
            timeout=settings.ragas_timeout,
        )
    if provider != "openrouter":
        raise ValueError(f"Judge spec must start with openrouter: or ollama:, got {spec!r}")
    assert_free(model)
    from langchain_core.rate_limiters import InMemoryRateLimiter

    return ChatOpenAI(
        model=model,
        base_url=settings.openrouter_base_url,
        api_key=SecretStr(settings.openrouter_api_key),
        temperature=0,
        timeout=120,
        max_retries=3,
        # Free models allow 20 requests/minute; past it every RAGAS call 429s
        # and scores as NaN. Cache hits skip the limiter.
        rate_limiter=InMemoryRateLimiter(requests_per_second=1 / MIN_CALL_INTERVAL_S),
    )


_last_live_call = 0.0


def _cached(kind: str, key_parts: list, produce: Callable[[], str]) -> tuple[str, bool]:
    """(value, was_cached). Failures are never cached."""
    key = hashlib.sha256(json.dumps(key_parts, sort_keys=True).encode()).hexdigest()
    path = os.path.join(CACHE_DIR, kind, key + ".txt")
    if os.path.exists(path):
        with open(path, encoding="utf-8") as f:
            return f.read(), True
    global _last_live_call
    wait = MIN_CALL_INTERVAL_S - (time.monotonic() - _last_live_call)
    if wait > 0:
        time.sleep(wait)
    _last_live_call = time.monotonic()
    value = produce()
    if value and value.strip():
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            f.write(value)
    return value, False


def answer(question: str, contexts: list[str], settings: Settings) -> tuple[str, bool]:
    """The eval answer prompt through the production LLM client, cached."""
    from src.evaluation.ragas_eval import _eval_answer, answer_model

    return _cached(
        "answers",
        [answer_model(settings), settings.llm_temperature, question, contexts],
        lambda: _eval_answer(question, contexts, settings),
    )


# --------------------------------------------------------------------------- #
# Filing text and 10-K sections
# --------------------------------------------------------------------------- #

_BLOCK_TAGS = ["p", "div", "tr", "li", "br", "table", "h1", "h2", "h3", "h4", "h5", "h6"]
_HEADING = re.compile(
    r"^(?:part\s+[iv]+\W{0,3})?item\s*(\d{1,2}[a-c]?)(?![a-z])\s*[.:\-–—]?\s*.{0,100}$",
    re.I,
)


def fetch_filing(entry: dict) -> str:
    """The pinned filing's HTML (shared cache with dataset ingest)."""
    from src.evaluation.dataset import fetch_pinned_filing

    return fetch_pinned_filing(entry)


def filing_text(html: str) -> str:
    """Readable filing text, one block element per line.

    Independent of production's cleaner on purpose: the gold set must not
    inherit the defects of the pipeline it grades. The inline-XBRL header
    (hidden facts and contexts, not part of the readable filing) is dropped.
    """
    from bs4 import BeautifulSoup

    html = re.sub(r"<ix:header\b.*?</ix:header>", " ", html, flags=re.S | re.I)
    soup = BeautifulSoup(html, "html.parser")
    for tag in soup(["script", "style", "head", "title"]):
        tag.decompose()
    for tag in soup.find_all(["td", "th"]):
        tag.append(" ")
    for tag in soup.find_all(_BLOCK_TAGS):
        tag.append("\n")
    lines = (re.sub(r"\s+", " ", line).strip() for line in soup.get_text().split("\n"))
    return "\n".join(line for line in lines if line)


def split_sections(text: str) -> dict[str, str]:
    """Item number -> section body.

    Headings are standalone short lines. Consecutive pieces under the same item
    (running page headers) are merged. The table of contents repeats every
    heading with almost no body, and a later stray heading (e.g. "Item 1:
    Financial Statements" inside the notes) can carry a long one, so an item
    keeps its first piece of at least MIN_SECTION_CHARS: the section itself.
    """
    lines = text.split("\n")
    heads = []
    for i, line in enumerate(lines):
        m = _HEADING.match(line) if len(line) <= 120 else None
        if m:
            heads.append((i, m.group(1).upper()))
    pieces: list[tuple[str, str]] = []
    for n, (i, item) in enumerate(heads):
        end = heads[n + 1][0] if n + 1 < len(heads) else len(lines)
        body = "\n".join(lines[i + 1 : end])
        if pieces and pieces[-1][0] == item:
            pieces[-1] = (item, pieces[-1][1] + "\n" + body)
        else:
            pieces.append((item, body))
    out: dict[str, str] = {}
    for item, body in pieces:
        if item not in out or (len(out[item]) < MIN_SECTION_CHARS and len(body) > len(out[item])):
            out[item] = body
    return out


def section_label(item: str) -> str:
    return f"Item {item}. {SECTION_TITLES[item]}"


def section_plan(n_companies: int, total: int = TARGET_ITEMS) -> list[list[str]]:
    """Which sections each company is asked about: Business and Risk Factors
    alternate, a second slot rotates MD&A, Cybersecurity, Legal Proceedings and
    Market Risk, and leftover items go to MD&A / Risk Factors."""
    plan = []
    for i in range(n_companies):
        a = "1" if i % 2 == 0 else "1A"
        b = ["7", "1A" if a == "1" else "1", "7", "1C", "3", "7A"][i % 6]
        plan.append([a, b])
    i = 0
    while sum(map(len, plan)) < total:
        slot = plan[i % n_companies]
        slot.append(next(s for s in ("7", "1A", "1", "1C") if s not in slot))
        i += 1
    return plan


def _is_prose(text: str) -> bool:
    return len(text.split()) >= 40 and sum(c.isalpha() for c in text) / max(1, len(text)) > 0.7


def passages(body: str, max_chars: int = 1800) -> list[str]:
    """Prose paragraphs of a section, cut at a sentence end if very long."""
    out = []
    for para in body.split("\n"):
        if not _is_prose(para):
            continue
        if len(para) > max_chars:
            cut = para.rfind(". ", 0, max_chars)
            para = para[: cut + 1] if cut > 0 else para[:max_chars]
        out.append(para)
    return out


# --------------------------------------------------------------------------- #
# Gold set
# --------------------------------------------------------------------------- #


def _norm(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip().lower()


def _tokens(text: str) -> str:
    """Lowercase alphanumeric tokens only: robust to the whitespace and
    punctuation spacing that differs between two HTML-to-text extractions."""
    return " ".join(re.findall(r"[a-z0-9]+", text.lower()))


def verify_item(item: dict, passage: str, company: str) -> Optional[str]:
    """Why a generated item is unusable, or None when every check passes."""
    question = str(item.get("question", "")).strip()
    gold = str(item.get("answer", "")).strip()
    evidence = _norm(str(item.get("evidence", "")))
    if not question.endswith("?"):
        return "question is not a question"
    if company.split()[0].lower().strip(",.") not in question.lower():
        return "question does not name the company"
    if any(p in question.lower() for p in _META_QUESTION):
        return "question refers to the passage"
    if len(evidence.split()) < 8:
        return "evidence too short"
    if evidence not in _norm(passage):
        return "evidence is not verbatim from the filing"
    answer_words = _content_words(gold) - _content_words(company)
    if not answer_words:
        return "empty answer"
    grounded = len(answer_words & _content_words(passage)) / len(answer_words)
    if grounded < 0.85:
        return f"answer not grounded in the passage ({grounded:.2f})"
    return None


def _generate(passage: str, company: str, section: str, model: str) -> dict:
    from src.utils.llm_client import chat

    prompt = (
        "You write evaluation questions for a financial due-diligence tool.\n"
        f"Passage from {company}'s annual report on Form 10-K, {section}:\n<<<\n{passage}\n>>>\n\n"
        f"Write ONE question an analyst would ask about {company} that this passage "
        "answers. Rules:\n"
        f"- The question names {company} and makes sense on its own (never mention "
        "'the passage' or 'the text').\n"
        "- It asks about substance (business, strategy, operations, risks, results), "
        "not a single number and not a yes/no.\n"
        "- answer: 1-2 sentences using only facts stated in the passage.\n"
        "- evidence: copy 1-3 consecutive sentences from the passage VERBATIM that "
        "support the answer.\n"
        'Reply with JSON only: {"question": "...", "answer": "...", "evidence": "..."}'
    )
    raw, _ = _cached(
        "generator",
        [model, passage, company, section],
        lambda: chat([{"role": "user", "content": prompt}], model=model),
    )
    return dict(json.loads(raw[raw.index("{") : raw.rindex("}") + 1]))


def _passage_id(passage: str) -> str:
    return hashlib.sha256(passage.encode()).hexdigest()[:12]


def build_qual(settings: Settings, generator: str) -> list[dict]:
    assert_free(generator)
    entries = [e for e in load_snapshot()["companies"] if e["form"] == "10-K"]
    plan = section_plan(len(entries))
    items: list[dict] = []
    rejected: Counter = Counter()
    for entry, wanted in zip(entries, plan):
        company = entry["company"]
        sections = split_sections(filing_text(fetch_filing(entry)))
        usable = {
            k for k, v in sections.items() if k in SECTION_TITLES and len(v) >= MIN_SECTION_CHARS
        }
        used: set[str] = set()
        for want in wanted:
            options = [want, *FALLBACK_SECTIONS, *sorted(usable)]
            sec = next((s for s in options if s in usable and s not in used), None)
            if sec is None:
                rejected["no usable section"] += 1
                continue
            used.add(sec)
            candidates = passages(sections[sec])
            random.Random(f"{SEED}:{company}:{sec}").shuffle(candidates)
            candidates = [p for p in candidates if _passage_id(p) not in REVIEW_REJECTED]
            for passage in candidates[:6]:
                try:
                    gen = _generate(passage, company, section_label(sec), generator)
                except Exception as e:  # noqa: BLE001 - a bad generation is a rejection
                    rejected["generation failed"] += 1
                    logger.warning("Generation failed for %s %s: %s", company, sec, e)
                    continue
                reason = verify_item(gen, passage, company)
                if reason:
                    rejected[reason.split(" (")[0]] += 1
                    continue
                items.append(
                    {
                        "id": f"{entry['ticker']}-{sec}",
                        "question": str(gen["question"]).strip(),
                        "ground_truth": str(gen["answer"]).strip(),
                        "evidence": str(gen["evidence"]).strip(),
                        "source_section": section_label(sec),
                        "planned_section": section_label(want),
                        "passage": passage,
                        "company": company,
                        "ticker": entry["ticker"],
                        "sector": entry.get("sector", ""),
                        "form": entry["form"],
                        "accession": entry["accession"],
                        "filing_url": entry["url"],
                        "generator": generator,
                        "label_source": "generated_verified_reviewed",
                    }
                )
                break
            else:
                rejected["slot unfilled"] += 1
    logger.info("Built %d items; rejected %s", len(items), dict(rejected))
    return items


def check_qual(items: list[dict]) -> list[str]:
    """Offline re-verification of every committed item (CI-safe, no network)."""
    problems = []
    if len(items) != TARGET_ITEMS:
        problems.append(f"expected {TARGET_ITEMS} items, found {len(items)}")
    if len({it["id"] for it in items}) != len(items):
        problems.append("duplicate item ids")
    labels = {section_label(k) for k in SECTION_TITLES}
    for it in items:
        if it.get("source_section") not in labels:
            problems.append(f"{it.get('id')}: unknown source_section {it.get('source_section')!r}")
        reason = verify_item(
            {"question": it["question"], "answer": it["ground_truth"], "evidence": it["evidence"]},
            it["passage"],
            it["company"],
        )
        if reason:
            problems.append(f"{it['id']}: {reason}")
    return problems


def load_qual() -> list[dict]:
    with open(QUAL_PATH, encoding="utf-8") as f:
        return list(json.load(f))


# --------------------------------------------------------------------------- #
# RAGAS
# --------------------------------------------------------------------------- #


def judge_tracer(root: Any) -> Any:
    """LangChain callback that records every judge call as a Langfuse generation
    under ``root``. Cache hits carry no provider usage and are not recorded, so
    the judge's latency and token numbers describe live calls only."""
    from langchain_core.callbacks import BaseCallbackHandler

    from src.observability.tracer import generation_attributes

    class _JudgeTracer(BaseCallbackHandler):
        def __init__(self) -> None:
            self.open: dict = {}

        def on_chat_model_start(self, serialized, messages, *, run_id, **kwargs) -> None:
            self.open[run_id] = root.child("ragas_judge_call")

        def on_llm_start(self, serialized, prompts, *, run_id, **kwargs) -> None:
            self.open[run_id] = root.child("ragas_judge_call")

        def on_llm_end(self, response, *, run_id, **kwargs) -> None:
            span = self.open.pop(run_id, None)
            out = response.llm_output or {}
            usage = out.get("token_usage") or {}
            if span is None or not usage:
                return
            span.attributes.update(
                generation_attributes(
                    str(out.get("model_name") or "judge"),
                    usage.get("prompt_tokens"),
                    usage.get("completion_tokens"),
                )
            )
            span.end()

        def on_llm_error(self, error, *, run_id, **kwargs) -> None:
            span = self.open.pop(run_id, None)
            if span is not None:
                span.attributes["langfuse.observation.type"] = "generation"
                span.end(error=f"{type(error).__name__}: {error}")

    return _JudgeTracer()


def run_ragas(
    rows: list[dict],
    judge_spec: str,
    settings: Settings,
    metric_names: tuple[str, ...],
    callbacks: Optional[list] = None,
):
    from datasets import Dataset
    from ragas import evaluate
    from ragas.embeddings import LangchainEmbeddingsWrapper
    from ragas.metrics import answer_relevancy, context_precision, context_recall, faithfulness
    from ragas.run_config import RunConfig

    from src.rag.embeddings import get_embeddings

    available = {
        "faithfulness": faithfulness,
        "answer_relevancy": answer_relevancy,
        "context_precision": context_precision,
        "context_recall": context_recall,
    }
    result = evaluate(
        Dataset.from_list(rows),
        metrics=[available[m] for m in metric_names],
        llm=judge_llm(judge_spec, settings),
        embeddings=LangchainEmbeddingsWrapper(get_embeddings()),
        run_config=RunConfig(
            timeout=settings.ragas_timeout, max_workers=settings.ragas_max_workers, seed=SEED
        ),
        raise_exceptions=False,
        callbacks=callbacks or None,
    )
    return result.to_pandas()


# --------------------------------------------------------------------------- #
# Judge validation
# --------------------------------------------------------------------------- #


def calibration_rows(items: list[dict], n: int) -> list[dict]:
    """Known-quality rows: for each item a grounded answer, the same answer plus
    one fabricated claim, and a different company's answer."""
    seen, picked = set(), []
    for it in sorted(items, key=lambda x: x["id"]):
        if it["company"] not in seen:
            seen.add(it["company"])
            picked.append(it)
    random.Random(SEED).shuffle(picked)
    picked = picked[:n]
    rows = []
    for i, it in enumerate(picked):
        other = picked[(i + 1) % len(picked)]
        base = {
            "question": it["question"],
            "contexts": [it["passage"]],
            "ground_truth": it["ground_truth"],
        }
        claim = FABRICATED_CLAIM.format(company=it["company"])
        rows.append({**base, "answer": it["ground_truth"], "variant": "grounded"})
        rows.append({**base, "answer": f"{it['ground_truth']} {claim}", "variant": "fabricated"})
        rows.append({**base, "answer": other["ground_truth"], "variant": "other_company"})
    return rows


def judge_check(judges: list[str], n: int, settings: Settings) -> dict:
    rows = calibration_rows(load_qual(), n)
    usage_before = openrouter_usage(settings)
    results: dict[str, dict[str, Any]] = {}
    for spec in judges:
        logger.info("Validating judge %s on %d rows", spec, len(rows))
        try:
            df = run_ragas(
                [
                    {k: r[k] for k in ("question", "contexts", "ground_truth", "answer")}
                    for r in rows
                ],
                spec,
                settings,
                ("faithfulness", "answer_relevancy"),
            )
        except Exception as e:  # noqa: BLE001 - an unreachable judge fails validation
            results[spec] = {"passed": False, "error": f"{type(e).__name__}: {e}"}
            continue
        by = {
            v: [i for i, r in enumerate(rows) if r["variant"] == v]
            for v in ("grounded", "fabricated", "other_company")
        }

        def col(metric: str, variant: str) -> list:
            return [df[metric][i] for i in by[variant]]

        faith_g = col("faithfulness", "grounded")
        out: dict[str, Any] = {
            "coverage": {
                m: round(len(_finite(list(df[m]))) / len(rows), 4)
                for m in ("faithfulness", "answer_relevancy")
            },
            "faithfulness_mean": {v: summarize(col("faithfulness", v))["value"] for v in by},
            "answer_relevancy_mean": {
                v: summarize(col("answer_relevancy", v))["value"] for v in by
            },
            "faithfulness_grounded_vs_fabricated": pairwise_win_rate(
                faith_g, col("faithfulness", "fabricated")
            ),
            "faithfulness_grounded_vs_other": pairwise_win_rate(
                faith_g, col("faithfulness", "other_company")
            ),
            "relevancy_grounded_vs_other": pairwise_win_rate(
                col("answer_relevancy", "grounded"), col("answer_relevancy", "other_company")
            ),
            # Grounded answers scored below 0.5: the judge calling truth a hallucination.
            "false_alarm_rate": (
                round(sum(v < 0.5 for v in _finite(faith_g)) / len(_finite(faith_g)), 4)
                if _finite(faith_g)
                else None
            ),
        }
        checks = [
            out["faithfulness_grounded_vs_fabricated"]["value"],
            out["faithfulness_grounded_vs_other"]["value"],
            out["relevancy_grounded_vs_other"]["value"],
        ]
        out["passed"] = (
            all(c is not None and c >= JUDGE_MIN_PAIRWISE for c in checks)
            and min(out["coverage"].values()) >= JUDGE_MIN_COVERAGE
        )
        out["score"] = (min(c or 0 for c in checks), min(out["coverage"].values()))
        results[spec] = out
    passing = [s for s, r in results.items() if r.get("passed")]
    selected = max(passing, key=lambda s: results[s]["score"]) if passing else None
    report = {
        "timestamp": datetime.datetime.now(datetime.timezone.utc).isoformat(),
        "items": n,
        "rows": len(rows),
        "thresholds": {"pairwise": JUDGE_MIN_PAIRWISE, "coverage": JUDGE_MIN_COVERAGE},
        "judges": results,
        "selected": selected,
        "openrouter_usage_usd": {"before": usage_before, "after": openrouter_usage(settings)},
    }
    os.makedirs(RESULTS_DIR, exist_ok=True)
    with open(os.path.join(RESULTS_DIR, "judge_check.json"), "w") as f:
        json.dump(report, f, indent=2, default=str)
    return report


# --------------------------------------------------------------------------- #
# Retrieval (deterministic)
# --------------------------------------------------------------------------- #


def _shingles(tokens: str, n: int = 6) -> set[str]:
    w = tokens.split()
    return {" ".join(w[i : i + n]) for i in range(len(w) - n + 1)}


def evidence_found(evidence: str, text: str) -> bool:
    """The evidence span is in ``text``: verbatim after token normalisation, or
    at least half of it contiguously (a span cut by a chunk boundary)."""
    e, t = _tokens(evidence), _tokens(text)
    if e in t:
        return True
    if not _shingles(e) & _shingles(t):
        return False
    m = SequenceMatcher(None, e, t, autojunk=False).find_longest_match(0, len(e), 0, len(t))
    return m.size >= 0.5 * len(e)


def evidence_rank(evidence: str, contexts: list[str]) -> Optional[int]:
    """1-based rank of the first retrieved chunk containing the evidence."""
    for rank, text in enumerate(contexts, 1):
        if evidence_found(evidence, text):
            return rank
    return None


def _company_chunks(chroma_dir: str) -> dict[str, list[str]]:
    import chromadb

    col = chromadb.PersistentClient(path=chroma_dir).get_collection("financial_filings")
    got = col.get(include=cast(Any, ["documents", "metadatas"]))
    by: dict[str, list[str]] = {}
    for doc, meta in zip(got["documents"] or [], got["metadatas"] or []):
        by.setdefault(str(meta["company"]), []).append(doc)
    return by


def pinned_companies() -> list[str]:
    from src.evaluation.dataset import pinned_filings

    return [e["company"] for e in pinned_filings()]


def missing_from_index(settings: Settings) -> list[str]:
    """Pinned 10-K companies with no chunks in the index."""
    try:
        corpus = _company_chunks(settings.chroma_persist_dir)
    except Exception:  # noqa: BLE001 - no collection at all = everything missing
        corpus = {}
    return [c for c in pinned_companies() if not corpus.get(c)]


def retrieve_items(items: list[dict], settings: Settings) -> list[dict]:
    """Retrieve for every item; locate its evidence in the top-k and in the index."""
    from src.rag.retriever import retrieve_context

    corpus = _company_chunks(settings.chroma_persist_dir)
    records = []
    for n, it in enumerate(items, 1):
        logger.info("[%d/%d] retrieve %s", n, len(items), it["id"])
        t0 = time.perf_counter()
        docs = retrieve_context(it["question"], company=it["company"])
        contexts = [d.page_content for d in docs]
        records.append(
            {
                "id": it["id"],
                "company": it["company"],
                "source_section": it["source_section"],
                "question": it["question"],
                "contexts": contexts,
                "retrieval_ms": round((time.perf_counter() - t0) * 1000, 1),
                "k": len(docs),
                "evidence_rank": evidence_rank(it["evidence"], contexts),
                # Is the evidence anywhere in the index? Separates "never ingested"
                # (cleaning, truncation) from "ingested but ranked out" (retrieval).
                "in_corpus": any(
                    evidence_found(it["evidence"], c) for c in corpus.get(it["company"], [])
                ),
                "company_filter_integrity": (
                    sum(d.metadata.get("company") == it["company"] for d in docs) / len(docs)
                    if docs
                    else 0.0
                ),
            }
        )
    return records


def retrieval_metrics(records: list[dict]) -> dict:
    def det(fn: Callable[[dict], float]) -> dict:
        return summarize([fn(r) for r in records])

    return {
        "evidence_in_index": det(lambda r: float(r["in_corpus"])),
        "evidence_hit@1": det(lambda r: float(r["evidence_rank"] == 1)),
        "evidence_hit@3": det(
            lambda r: float(r["evidence_rank"] is not None and r["evidence_rank"] <= 3)
        ),
        "evidence_hit@8": det(lambda r: float(r["evidence_rank"] is not None)),
        "mrr": det(lambda r: 1.0 / r["evidence_rank"] if r["evidence_rank"] else 0.0),
        "company_filter_integrity": det(lambda r: r["company_filter_integrity"]),
    }


# --------------------------------------------------------------------------- #
# Langfuse run statistics
# --------------------------------------------------------------------------- #


def _ops_stats(gens: list[dict]) -> dict:
    lat = [float(g["latency"]) for g in gens if g.get("latency") is not None]
    tok_in = sum(int(g.get("inputUsage") or 0) for g in gens)
    tok_out = sum(int(g.get("outputUsage") or 0) for g in gens)
    priced = [float(g["totalCost"]) for g in gens if g.get("totalCost") is not None]
    return {
        "calls": len(gens),
        "latency_s_p50": _percentile(lat, 50) if lat else None,
        "latency_s_p95": _percentile(lat, 95) if lat else None,
        "input_tokens": tok_in,
        "output_tokens": tok_out,
        "total_tokens": tok_in + tok_out,
        "langfuse_cost_usd": round(sum(priced), 6),
        "calls_with_price": len(priced),
        "errors": sum(1 for g in gens if g.get("level") == "ERROR"),
        "models": dict(Counter(g.get("model") or "unknown" for g in gens)),
    }


def run_stats(observations: list[dict]) -> dict:
    """Cost, latency p50/p95 and token use for one run's Langfuse observations."""
    gens = [o for o in observations if o.get("type") == "GENERATION"]
    answer_gens = [g for g in gens if g.get("traceName") == "rag_qa"]
    judge_gens = [g for g in gens if g.get("traceName") == "ragas_judge"]
    live = {g["traceId"] for g in answer_gens}
    e2e = [
        float(o["latency"])
        for o in observations
        if o.get("name") == "rag_qa"
        and o.get("isRootObservation")
        and o["traceId"] in live
        and o.get("latency") is not None
    ]
    return {
        "observations": len(observations),
        "answer_generation": _ops_stats(answer_gens),
        "rag_qa_end_to_end": {
            "traces": len(e2e),
            "latency_s_p50": _percentile(e2e, 50) if e2e else None,
            "latency_s_p95": _percentile(e2e, 95) if e2e else None,
        },
        "judge": _ops_stats(judge_gens),
    }


def langfuse_run_stats(session_id: str, expect_roots: int) -> dict:
    """Read the run back from Langfuse. Ingestion is asynchronous: poll until
    every question's root span has arrived and the count stops moving."""
    from src.observability.tracer import fetch_session_observations, get_exporter

    get_exporter().flush()
    obs: list[dict] = []
    last = -1
    for _ in range(30):
        obs = fetch_session_observations(session_id)
        roots = sum(1 for o in obs if o.get("name") == "rag_qa" and o.get("isRootObservation"))
        if roots >= expect_roots and len(obs) == last:
            break
        last = len(obs)
        time.sleep(10)
    return {"session_id": session_id} | run_stats(obs)


# --------------------------------------------------------------------------- #
# Main run
# --------------------------------------------------------------------------- #


def _judge_calibration(judge_spec: Optional[str]) -> Optional[dict]:
    path = os.path.join(RESULTS_DIR, "judge_check.json")
    if not judge_spec or not os.path.exists(path):
        return None
    with open(path) as f:
        res = json.load(f)["judges"].get(judge_spec)
    if res is None:
        return None
    keys = (
        "passed",
        "faithfulness_grounded_vs_fabricated",
        "faithfulness_grounded_vs_other",
        "relevancy_grounded_vs_other",
        "false_alarm_rate",
    )
    return {k: res.get(k) for k in keys}


def failure_cause(rec: dict) -> str:
    """Deterministic first cause of a weak item, checked in pipeline order."""
    if not rec["answered"]:
        return "no answer (LLM error or empty)"
    if not rec["in_corpus"]:
        return "evidence never indexed (ingestion)"
    if rec["evidence_rank"] is None:
        return "evidence indexed but not retrieved (ranking)"
    if rec["abstained"]:
        return "abstained although evidence was retrieved"
    faith = rec.get("faithfulness")
    if faith is not None and faith < 0.5:
        return "answer not grounded in retrieved context"
    return "partial answer / judge disagreement"


def _composite(rec: dict) -> float:
    vals = _finite([rec.get(m) for m in RAGAS_METRICS])
    return round(statistics.fmean(vals), 4) if vals else 0.0


def run_trust_eval(judge_spec: Optional[str], settings: Settings, label: str) -> dict:
    from src.evaluation.ragas_eval import answer_model
    from src.observability.tracer import current_trace, start_trace

    assert_free(settings.eval_model)
    items = load_qual()
    started = datetime.datetime.now(datetime.timezone.utc)
    session_id = f"trust-eval-{label}-{started.strftime('%Y%m%dT%H%M%S')}"
    usage_before = openrouter_usage(settings)

    records = retrieve_items(items, settings)
    rows = []
    for n, (it, rec) in enumerate(zip(items, records), 1):
        logger.info("[%d/%d] answer %s", n, len(items), it["id"])
        trace = start_trace("rag_qa", session_id=session_id)
        trace.attributes |= {"item": it["id"], "section": it["source_section"]}
        # Retrieval already ran (and was timed) above; record it on the trace.
        trace.start_ns -= int(rec["retrieval_ms"] * 1e6)
        retrieval = trace.child("retrieval")
        retrieval.start_ns = trace.start_ns
        retrieval.attributes["langfuse.observation.type"] = "retriever"
        retrieval.end()
        token = current_trace.set(trace)
        try:
            text, cached = answer(it["question"], rec["contexts"], settings)
        except Exception as e:  # noqa: BLE001 - a failed answer is a measured failure
            rec["error"] = f"{type(e).__name__}: {e}"
            text, cached = "", False
        finally:
            current_trace.reset(token)
        trace.end(error=rec.get("error"))
        rec.update(
            answer=text,
            answer_cached=cached,
            answered=bool(text.strip()),
            abstained=bool(_ABSTAIN.search(text)),
        )
        if rec["answered"]:
            rows.append(
                {
                    "question": it["question"],
                    "answer": text,
                    "contexts": rec["contexts"],
                    "ground_truth": it["ground_truth"],
                    "_i": n - 1,
                }
            )

    ragas: dict[str, Any] = {"skipped": "no judge given and none passed judge-check"}
    if judge_spec and rows:
        judge_root = start_trace("ragas_judge", session_id=session_id)
        df = run_ragas(
            [{k: v for k, v in r.items() if k != "_i"} for r in rows],
            judge_spec,
            settings,
            RAGAS_METRICS,
            callbacks=[judge_tracer(judge_root)],
        )
        judge_root.end()
        for name in RAGAS_METRICS:
            for r, v in zip(rows, list(df[name])):
                records[r["_i"]][name] = None if v is None or math.isnan(v) else round(float(v), 4)
        # Unanswered items count as unscored, so coverage reflects the whole set.
        ragas = {"judge": judge_spec}
        ragas |= {m: summarize([rec.get(m) for rec in records]) for m in RAGAS_METRICS}

    for rec in records:
        rec["composite"] = _composite(rec)
        rec["failure_cause"] = failure_cause(rec)

    by_section: dict[str, dict] = {}
    for sec in sorted({r["source_section"] for r in records}):
        sub = [r for r in records if r["source_section"] == sec]
        by_section[sec] = {"n": len(sub)} | {
            "evidence_in_index": round(statistics.fmean(float(r["in_corpus"]) for r in sub), 4),
            "evidence_hit@8": round(
                statistics.fmean(float(r["evidence_rank"] is not None) for r in sub), 4
            ),
        }
        for m in RAGAS_METRICS:
            vals = _finite([r.get(m) for r in sub])
            by_section[sec][m] = round(statistics.fmean(vals), 4) if vals else None

    usage_after = openrouter_usage(settings)
    try:
        ops: dict[str, Any] = langfuse_run_stats(session_id, len(items))
    except Exception as e:  # noqa: BLE001 - observability must not sink the eval
        logger.warning("Langfuse stats unavailable: %s", e)
        ops = {"error": f"{type(e).__name__}: {e}"}
    ops["openrouter_billed_usd"] = (
        round(usage_after - usage_before, 6)
        if usage_before is not None and usage_after is not None
        else None
    )
    ops["answers_from_cache"] = sum(bool(r.get("answer_cached")) for r in records)

    worst = sorted(records, key=lambda r: (r["composite"], r["id"]))[:10]
    report: dict[str, Any] = {
        "label": label,
        "timestamp": started.isoformat(),
        "items": len(items),
        "companies": len({it["company"] for it in items}),
        "config": {
            "answer_model": answer_model(settings),
            "temperature": settings.llm_temperature,
            "judge": judge_spec,
            "embedding_model": EMBEDDING_MODEL,
            "retriever": "similarity, k=8, company filter",
            "chroma_persist_dir": settings.chroma_persist_dir,
            "snapshot_pinned_at": load_snapshot()["pinned_at"],
        },
        "retrieval": retrieval_metrics(records),
        "behaviour": {
            "answer_rate": summarize([float(r["answered"]) for r in records]),
            "abstention_rate": summarize([float(r["abstained"]) for r in records]),
        },
        "ragas": ragas,
        # Reported beside every judged number: how well this judge separated
        # answers of known quality (judge-check), pass or fail.
        "judge_calibration": _judge_calibration(judge_spec),
        "by_section": by_section,
        "failure_causes": dict(
            Counter(r["failure_cause"] for r in records if r["composite"] < 0.5)
        ),
        "operations": ops,
        "worst": [
            {
                k: r.get(k)
                for k in (
                    "id",
                    "source_section",
                    "question",
                    "composite",
                    *RAGAS_METRICS,
                    "evidence_rank",
                    "in_corpus",
                    "failure_cause",
                )
            }
            for r in worst
        ],
        "per_item": [{k: v for k, v in r.items() if k != "contexts"} for r in records],
    }
    append_history("trust_eval", report["timestamp"], tracked_metrics(report), report["config"])
    write_report(report, LATEST_PATH)
    return report


# --------------------------------------------------------------------------- #
# Reports, gate, before/after
# --------------------------------------------------------------------------- #


def tracked_metrics(report: dict) -> dict[str, Optional[float]]:
    out: dict[str, Optional[float]] = {}
    for m in RETRIEVAL_GATED:
        out[m] = report.get("retrieval", {}).get(m, {}).get("value")
    for m in RAGAS_METRICS:
        metric = report.get("ragas", {}).get(m)
        out[m] = metric.get("value") if isinstance(metric, dict) else None
    return out


def gate(
    current: dict, baseline: dict, metrics: tuple[str, ...], tol: float = REGRESSION_TOLERANCE
) -> list[str]:
    """Failures: a tracked metric that dropped more than ``tol`` below baseline,
    or that baseline scored and the current run did not."""
    cur, base = tracked_metrics(current), tracked_metrics(baseline)
    failures = []
    for m in metrics:
        if base.get(m) is None:
            continue
        now = cur.get(m)
        if now is None:
            failures.append(f"{m}: not scored (baseline {base[m]:.4f})")
        elif now < cast(float, base[m]) - tol:
            failures.append(f"{m}: {now:.4f} < baseline {base[m]:.4f} - {tol}")
    return failures


def _fmt(v: Any) -> str:
    return "—" if v is None else f"{v:.4f}" if isinstance(v, float) else str(v)


def _metric_row(name: str, m: Optional[dict], dated: str = "") -> str:
    if not isinstance(m, dict) or m.get("value") is None:
        cov = f"{m.get('scored')}/{m.get('total')}" if isinstance(m, dict) else "—"
        return f"| {name}{dated} | not scored | — | {cov} |"
    ci = m.get("ci95")
    ci_s = f"[{ci[0]:.2f}, {ci[1]:.2f}]" if ci else "—"
    return f"| {name}{dated} | {m['value']:.4f} | {ci_s} | {m['scored']}/{m['total']} |"


def render_markdown(r: dict) -> str:
    c = r["config"]
    measured = r.get("measured", {})

    def dated(part: str) -> str:
        """ " (2026-12-10, older run)" for a part a newer retrieval run left as it was."""
        return f" ({measured[part][:10]}, older run)" if part in measured else ""

    lines = [
        f"# RAG trust evaluation — {r['label']}",
        "",
        f"{r['timestamp']} · {r['items']} questions · {r['companies']} companies · "
        f"answer model `{c['answer_model']}` (temperature {c['temperature']}) · "
        f"judge `{c['judge']}` · embeddings `{c['embedding_model']}` · retriever "
        f"{c['retriever']}",
        "",
        *(f"- Measured, {k}: {v}" for k, v in measured.items()),
        "",
        "| Metric | Mean | 95% CI | Scored |",
        "|---|---|---|---|",
    ]
    for name in RAGAS_METRICS:
        lines.append(_metric_row(name, r["ragas"].get(name), dated("ragas")))
    for name, m in r["retrieval"].items():
        lines.append(_metric_row(name, m))
    for name, m in r["behaviour"].items():
        lines.append(_metric_row(name, m, dated("behaviour")))
    cal = r.get("judge_calibration")
    if cal:
        lines += [
            "",
            f"Judge calibration{dated('judge_calibration')} "
            f"(judge-check, bar {JUDGE_MIN_PAIRWISE}): "
            f"{'PASSED' if cal['passed'] else 'DID NOT PASS'} - grounded beat fabricated "
            f"{_fmt(cal['faithfulness_grounded_vs_fabricated']['value'])}, beat other-company "
            f"{_fmt(cal['faithfulness_grounded_vs_other']['value'])}, relevancy separation "
            f"{_fmt(cal['relevancy_grounded_vs_other']['value'])}, false alarms "
            f"{_fmt(cal['false_alarm_rate'])}. Judged metrics are indicative, not exact.",
        ]
    ops = r.get("operations", {})
    lines += ["", f"## Cost, latency and tokens (from Langfuse){dated('operations')}", ""]
    if "error" in ops:
        lines.append(f"Langfuse unavailable: {ops['error']}")
    else:
        lines += [
            "| Stage | Calls | p50 (s) | p95 (s) | Input tok | Output tok | Cost (USD) |",
            "|---|---|---|---|---|---|---|",
        ]
        for stage in ("answer_generation", "judge"):
            s = ops.get(stage, {})
            lines.append(
                f"| {stage} | {s.get('calls')} | {_fmt(s.get('latency_s_p50'))} | "
                f"{_fmt(s.get('latency_s_p95'))} | {s.get('input_tokens')} | "
                f"{s.get('output_tokens')} | {_fmt(s.get('langfuse_cost_usd'))} |"
            )
        e2e = ops.get("rag_qa_end_to_end", {})
        lines += [
            "",
            f"End-to-end per question (retrieval + answer, live calls only): "
            f"p50 {_fmt(e2e.get('latency_s_p50'))} s, p95 {_fmt(e2e.get('latency_s_p95'))} s "
            f"over {e2e.get('traces')} traces. Answers served from cache: "
            f"{ops.get('answers_from_cache')}. OpenRouter billed for the run: "
            f"${_fmt(ops.get('openrouter_billed_usd'))}. "
            f"Langfuse session `{ops.get('session_id')}`.",
            "",
            "Models that answered: "
            + ", ".join(
                f"`{k}` ×{v}" for k, v in ops.get("answer_generation", {}).get("models", {}).items()
            ),
        ]
    lines += [
        "",
        f"## By 10-K section{dated('by_section')}",
        "",
        "| Section | N | In index | Hit@8 | " + " | ".join(RAGAS_METRICS) + " |",
        "|---|---|---|---|" + "---|" * len(RAGAS_METRICS),
    ]
    for sec, s in r["by_section"].items():
        lines.append(
            f"| {sec} | {s['n']} | {_fmt(s['evidence_in_index'])} | {_fmt(s['evidence_hit@8'])} | "
            + " | ".join(_fmt(s.get(m)) for m in RAGAS_METRICS)
            + " |"
        )
    lines += ["", f"## Why weak items failed (composite < 0.5){dated('failure_causes')}", ""]
    for cause, n in sorted(r["failure_causes"].items(), key=lambda x: -x[1]):
        lines.append(f"- {cause}: {n}")
    lines += [
        "",
        f"## Ten worst questions{dated('worst')}",
        "",
        "| Item | Section | Composite | Faith | Relev | Ctx prec | Ctx rec | Rank | Indexed "
        "| Cause |",
        "|---|---|---|---|---|---|---|---|---|---|",
    ]
    for w in r["worst"]:
        lines.append(
            f"| {w['id']} | {w['source_section']} | {_fmt(w['composite'])} | "
            + " | ".join(_fmt(w.get(m)) for m in RAGAS_METRICS)
            + f" | {_fmt(w['evidence_rank'])} | {w['in_corpus']} | {w['failure_cause']} |"
        )
    return "\n".join(lines) + "\n"


def write_report(report: dict, path: str) -> None:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w") as f:
        json.dump(report, f, indent=2, default=str)
        f.write("\n")
    with open(path.removesuffix(".json") + ".md", "w") as f:
        f.write(render_markdown(report))


def compare_markdown(before: dict, after: dict) -> str:
    b, a = tracked_metrics(before), tracked_metrics(after)
    extra = ("evidence_in_index", "evidence_hit@1", "evidence_hit@3")
    for m in extra:
        b[m] = before["retrieval"][m]["value"]
        a[m] = after["retrieval"][m]["value"]
    lines = [
        f"# Before / after — {before['label']} → {after['label']}",
        "",
        "| Metric | Before | After | Δ |",
        "|---|---|---|---|",
    ]
    for m in (*RAGAS_METRICS, *extra, *RETRIEVAL_GATED):
        delta = (
            None
            if a[m] is None or b[m] is None
            else round(cast(float, a[m]) - cast(float, b[m]), 4)
        )
        lines.append(f"| {m} | {_fmt(b[m])} | {_fmt(a[m])} | {_fmt(delta)} |")
    prev = {r["id"]: r for r in before["per_item"]}
    lines += [
        "",
        "## Items that were among the ten worst before",
        "",
        "| Item | Before | After | Cause before | Cause after |",
        "|---|---|---|---|---|",
    ]
    now = {r["id"]: r for r in after["per_item"]}
    for w in before["worst"]:
        p, q = prev[w["id"]], now.get(w["id"], {})
        lines.append(
            f"| {w['id']} | {_fmt(p['composite'])} | {_fmt(q.get('composite'))} | "
            f"{p['failure_cause']} | {q.get('failure_cause', '—')} |"
        )
    return "\n".join(lines) + "\n"


def with_retrieval(report: dict, measured: dict, date: str, why: str) -> dict:
    """`report` with its retrieval scores replaced by a newer retrieval-only run.

    Retrieval can be re-measured for free; the judged scores need ~650 requests. The
    two then come from different days, so the result says which is which."""
    judged = report.get("judged_run") or {
        "label": report["label"],
        "timestamp": report["timestamp"],
    }
    day = judged["timestamp"][:10]
    older = f"{day}: older run '{judged['label']}', not measured again"
    return {
        "label": f"retrieval {date}; answers and judged scores {day} (older run)",
        "timestamp": date,
        "judged_run": judged,
        "measured": {"retrieval": f"{date}: {why}"} | {part: older for part in OLDER_PARTS},
        **{k: v for k, v in report.items() if k not in _DATING},
        "retrieval": measured["retrieval"],
    }


# What a retrieval-only run does not measure again, and the keys that say so.
OLDER_PARTS = (
    *("behaviour", "ragas", "judge_calibration", "by_section", "failure_causes"),
    *("operations", "worst", "per_item"),
)
_DATING = ("label", "timestamp", "judged_run", "measured")


def main() -> int:
    logging.basicConfig(level=logging.INFO)
    parser = argparse.ArgumentParser(description="RAG trust evaluation over 10-K filings")
    sub = parser.add_subparsers(dest="command", required=True)
    b = sub.add_parser("build-qual")
    b.add_argument("--generator", default=DEFAULT_GENERATOR)
    sub.add_parser("check-qual")
    j = sub.add_parser("judge-check")
    j.add_argument("--judges", required=True, help="comma-separated openrouter:/ollama: specs")
    j.add_argument("--n", type=int, default=10)
    r = sub.add_parser("run")
    r.add_argument("--judge", help="override judge_check.json's selected judge")
    r.add_argument("--label", default="latest")
    sub.add_parser("retrieval")
    g = sub.add_parser("gate")
    g.add_argument("--current", default=LATEST_PATH)
    g.add_argument("--retrieval-only", action="store_true")
    g.add_argument("--accept", action="store_true", help="promote the latest run to baseline")
    ar = sub.add_parser("accept-retrieval", help="put a retrieval run in latest and baseline")
    ar.add_argument("--from", dest="source", default=RETRIEVAL_PATH)
    ar.add_argument("--why", required=True)
    c = sub.add_parser("compare")
    c.add_argument("before")
    c.add_argument("after")
    args = parser.parse_args()

    if args.command == "check-qual":
        problems = check_qual(load_qual())
        for p in problems:
            print(f"FAIL {p}")
        print("qual check: " + ("FAILED" if problems else f"OK ({len(load_qual())} items)"))
        return 1 if problems else 0
    if args.command == "gate":
        if args.accept:
            shutil.copyfile(LATEST_PATH, BASELINE_PATH)
            print(f"Baseline <- {LATEST_PATH}")
            return 0
        current = json.load(open(args.current))
        baseline = json.load(open(BASELINE_PATH))
        failures = gate(current, baseline, RETRIEVAL_GATED if args.retrieval_only else GATED)
        for failure in failures:
            print(f"REGRESSION {failure}")
        print("gate: " + ("FAILED" if failures else "OK"), json.dumps(tracked_metrics(current)))
        return 1 if failures else 0
    if args.command == "accept-retrieval":
        run = json.load(open(args.source))
        today = datetime.date.today().isoformat()
        # Each file keeps its own judged scores: copying latest over the baseline
        # would also accept a judged run nobody has accepted.
        write_report(
            with_retrieval(json.load(open(LATEST_PATH)), run, today, args.why), LATEST_PATH
        )
        baseline = with_retrieval(json.load(open(BASELINE_PATH)), run, today, args.why)
        with open(BASELINE_PATH, "w") as f:
            json.dump(baseline, f, indent=2, default=str)
            f.write("\n")
        print(f"baseline <- {json.dumps(tracked_metrics(baseline))}")
        return 0
    if args.command == "compare":
        print(compare_markdown(json.load(open(args.before)), json.load(open(args.after))))
        return 0

    settings = get_settings()
    if args.command == "retrieval":
        missing = missing_from_index(settings)
        if missing:
            # A short corpus is an ingest failure, never a score regression.
            print(f"INGEST FAILED: {len(missing)} of {len(pinned_companies())} filings missing")
            print("Not in the index: " + ", ".join(missing))
            return 2
        records = retrieve_items(load_qual(), settings)
        report = {
            "retrieval": retrieval_metrics(records),
            "per_item": [{k: v for k, v in rec.items() if k != "contexts"} for rec in records],
        }
        os.makedirs(RESULTS_DIR, exist_ok=True)
        with open(RETRIEVAL_PATH, "w") as f:
            json.dump(report, f, indent=2)
        print(json.dumps(tracked_metrics(report)))
        return 0

    enable_judge_cache()
    if args.command == "build-qual":
        items = build_qual(settings, args.generator)
        with open(QUAL_PATH, "w", encoding="utf-8") as f:
            json.dump(items, f, indent=2, ensure_ascii=False)
            f.write("\n")
        print(f"Wrote {len(items)} verified items to {QUAL_PATH}")
        return 0
    if args.command == "judge-check":
        jr = judge_check([s.strip() for s in args.judges.split(",")], args.n, settings)
        for spec, res in jr["judges"].items():
            print(spec, json.dumps(res, default=str))
        print("selected:", jr["selected"])
        return 0 if jr["selected"] else 1

    judge = args.judge
    if not judge:
        path = os.path.join(RESULTS_DIR, "judge_check.json")
        judge = json.load(open(path)).get("selected") if os.path.exists(path) else None
    report = run_trust_eval(judge, settings, args.label)
    print(render_markdown(report))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
