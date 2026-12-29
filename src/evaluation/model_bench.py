"""Compare free models on FinSight's two model steps, with identical saved inputs.

    python -m src.evaluation.model_bench capture               # freeze the prompts
    python -m src.evaluation.model_bench run --models a/b:free,c/d:free --runs 3
    python -m src.evaluation.model_bench table                 # docs table from the results

The results decide the order of risk_models and synthesis_models in config.py. Every
call is one request to one model: no retries and no fallback, so failures stay visible.
"""

import argparse
import json
import logging
import os
import re
import statistics
import threading
import time
from collections import Counter
from typing import Any

from src.agents import filing_agent, research_agent, risk_agent, synthesis_agent
from src.models.schemas import DueDiligenceReport
from src.observability.tracer import Span
from src.utils import llm_client
from src.utils.config import get_settings, require_free_model

logger = logging.getLogger(__name__)

INPUTS_PATH = "evaluation/results/model_bench_inputs.json"
RESULTS_PATH = "evaluation/results/model_bench.json"
COMPANIES = ("Apple", "JPMorgan Chase", "Pfizer", "Coca-Cola", "Ford Motor Company")
# OpenRouter allows 20 free requests a minute across the whole account.
START_INTERVAL_S = 3.5
# Longer than production's limit on purpose, to see how slow a model really is.
CALL_LIMIT_S = 90.0


class _Captured(Exception):
    pass


def _captured_prompt(module: Any, agent: Any, state: dict) -> list:
    """The exact messages an agent would send, without sending them."""
    seen: list = []

    def grab(messages, *args, **kwargs):
        seen.append(messages)
        raise _Captured

    original = module.chat
    module.chat = grab
    try:
        agent(state)
    except _Captured:
        pass
    finally:
        module.chat = original
    return seen[0]


def capture() -> None:
    """Real filings and figures, no web search (it changes by the hour). Synthesis
    needs risks as input: the chain writes them once and every model gets the same."""
    inputs = []
    for name in COMPANIES:
        state: dict[str, Any] = {"company_name": name, "company_ticker": "", "iterations": 0}
        settings = get_settings()
        key, settings.tavily_api_key = settings.tavily_api_key, ""
        try:
            state |= research_agent.research_agent(state)  # type: ignore[arg-type]
        finally:
            settings.tavily_api_key = key
        state |= filing_agent.filing_agent(state)  # type: ignore[arg-type]
        risk_messages = _captured_prompt(risk_agent, risk_agent.risk_agent, state)
        state |= risk_agent.risk_agent(state)  # type: ignore[arg-type]
        if state["degraded"]:
            raise RuntimeError(f"no usable risks for {name}")
        inputs.append(
            {
                "company": state["company_name"],
                "contexts": state["retrieved_context"],
                "risks_written_by": state["risk_model"],
                "risk": risk_messages,
                "synthesis": _captured_prompt(llm_client, synthesis_agent.synthesis_agent, state),
            }
        )
        logger.info("captured %s", name)
    with open(INPUTS_PATH, "w", encoding="utf-8") as f:
        json.dump({"inputs": inputs}, f, indent=1)


def quote_in_filing(citation: str, contexts: list[str]) -> bool:
    """True if 8 words in a row of the citation stand in the filing text. The prompt
    asks for 8 to 15 copied words, optionally after a section name."""
    words = re.findall(r"[a-z0-9]+", citation.lower())
    texts = [" " + " ".join(re.findall(r"[a-z0-9]+", c.lower())) + " " for c in contexts]
    runs = (" " + " ".join(words[i : i + 8]) + " " for i in range(len(words) - 7))
    return any(run in text for run in runs for text in texts)


def _one_call(model: str, step: str, item: dict) -> dict:
    row: dict[str, Any] = {"model": model, "step": step, "company": item["company"]}
    started = time.monotonic()
    try:
        text, _ = llm_client._ask(model, item[step], CALL_LIMIT_S, Span("bench"))
        row["seconds"] = round(time.monotonic() - started, 1)
        if step == "risk":
            risks = risk_agent._parse_risks(text)
        else:
            report = DueDiligenceReport.model_validate_json(llm_client.extract_json(text))
            risks = [r.model_dump(mode="json") for r in report.risk_factors]
            row["summary"] = report.executive_summary
        found = [
            quote_in_filing(str(x.get("source_citation", "")), item["contexts"]) for x in risks
        ]
        row |= {"valid": True, "quotes": len(found), "quotes_found": sum(found)}
    except Exception as e:  # noqa: BLE001 - a failure is a result here
        row["seconds"] = round(time.monotonic() - started, 1)
        row |= {"valid": False, "error": f"{type(e).__name__}: {str(e)[:160]}"}
    return row


def run(models: list[str], runs: int, steps: list[str], limit: int) -> list[dict]:
    inputs = json.load(open(INPUTS_PATH, encoding="utf-8"))["inputs"][:limit]
    # Models take turns, so a slow minute at the provider hits all of them alike.
    jobs = [(m, s, i) for _ in range(runs) for i in inputs for s in steps for m in models]
    rows: list[dict] = []
    threads = []
    for n, job in enumerate(jobs, 1):
        t = threading.Thread(target=lambda j=job: rows.append(_one_call(*j)))
        t.start()
        threads.append(t)
        if n % 25 == 0:
            logger.info("%d/%d started", n, len(jobs))
        time.sleep(START_INTERVAL_S)
    for t in threads:
        t.join()
    return rows


def table(rows: list[dict]) -> str:
    lines = [
        "| Step | Model | Valid | Quotes found in the filing | Median time | Slowest valid "
        "| Within limit | Failures |",
        "|---|---|---|---|---|---|---|---|",
    ]
    limit = get_settings().llm_attempt_timeout_s
    for step in ("risk", "synthesis"):
        for model in dict.fromkeys(r["model"] for r in rows if r["step"] == step):
            mine = [r for r in rows if r["model"] == model and r["step"] == step]
            good = [r for r in mine if r["valid"]]
            times = [r["seconds"] for r in good]
            quotes, found = (sum(r[k] for r in good) for k in ("quotes", "quotes_found"))
            why = Counter(r["error"].split(":")[0] for r in mine if not r["valid"])
            quote_cell = f"{found}/{quotes} ({found / quotes:.0%})" if quotes else "none"
            lines.append(
                f"| {step} | `{model}` | {len(good)}/{len(mine)} | {quote_cell} "
                f"| {f'{statistics.median(times):.0f} s' if times else 'n/a'} "
                f"| {f'{max(times):.0f} s' if times else 'n/a'} "
                f"| {sum(t <= limit for t in times)}/{len(mine)} "
                f"| {', '.join(f'{k} x{v}' for k, v in why.items()) or 'none'} |"
            )
    return "\n".join(lines)


def main() -> None:
    logging.basicConfig(level=logging.INFO)
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("capture")
    r = sub.add_parser("run")
    r.add_argument("--models", required=True)
    r.add_argument("--runs", type=int, default=3)
    r.add_argument("--steps", default="risk,synthesis")
    r.add_argument("--companies", type=int, default=len(COMPANIES))
    r.add_argument("--out", default=RESULTS_PATH)
    t = sub.add_parser("table")
    t.add_argument("--results", default=RESULTS_PATH)
    args = parser.parse_args()
    if args.command == "capture":
        capture()
    elif args.command == "run":
        models = [require_free_model(m) for m in args.models.split(",")]
        rows = run(models, args.runs, args.steps.split(","), args.companies)
        os.makedirs(os.path.dirname(args.out), exist_ok=True)
        with open(args.out, "w", encoding="utf-8") as f:
            json.dump({"date": time.strftime("%Y-%m-%d", time.gmtime()), "rows": rows}, f, indent=1)
        print(table(rows))
    else:
        print(table(json.load(open(args.results, encoding="utf-8"))["rows"]))


if __name__ == "__main__":
    main()
