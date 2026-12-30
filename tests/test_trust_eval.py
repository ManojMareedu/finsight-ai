"""Network-free tests for the RAG trust evaluation (src/evaluation/trust_eval.py)
and the Langfuse generation recorded by llm_client.chat()."""

import json
from types import SimpleNamespace
from unittest.mock import MagicMock

import src.utils.llm_client as llm_client
from src.evaluation import trust_eval as t

FILLER = " ".join(["The company sells products to customers in many markets worldwide."] * 40)


def test_filing_text_drops_inline_xbrl_header():
    html = (
        "<html><body><div style='display:none'><ix:header><ix:hidden>"
        "us-gaap:RevenueMember dei:FiscalYear</ix:hidden></ix:header></div>"
        "<div>Item 1A. Risk Factors</div><p>Real <span>prose</span> here.</p></body></html>"
    )
    text = t.filing_text(html)
    assert "us-gaap" not in text
    assert "Item 1A. Risk Factors\nReal prose here." in text


def test_split_sections_prefers_body_over_table_of_contents():
    text = "\n".join(
        [
            "Item 1. Business",
            "Item 1A. Risk Factors",
            "Item 7. Management's Discussion",
            "PART I",
            "Item 1. Business",
            FILLER,
            "Item 1A. Risk Factors",
            "Our supply chain may be disrupted. " + FILLER,
            "See Item 7 of this Form 10-K for more detail. "
            + FILLER,  # cross-reference, not heading
        ]
    )
    text += "\nItem 8. Financial Statements\n" + FILLER
    text += "\nItem 1: Financial Statements\nNote text. " + FILLER * 3  # stray heading in notes
    sections = t.split_sections(text)
    assert sections["1"] == FILLER
    assert sections["1A"].startswith("Our supply chain may be disrupted.")
    assert "See Item 7" in sections["1A"]


def test_section_plan_fills_target_without_repeating_a_section():
    plan = t.section_plan(24)
    assert sum(map(len, plan)) == t.TARGET_ITEMS
    assert all(len(set(p)) == len(p) for p in plan)
    assert all(s in t.SECTION_TITLES for p in plan for s in p)


def test_evidence_found_survives_chunk_boundary_and_extraction_differences():
    evidence = (
        "The Company relies on single-source suppliers for certain components, "
        "and supply interruptions could materially affect its results of operations."
    )
    # Production's cleaner splits inline spans onto lines; tokens still match.
    assert t.evidence_found(
        evidence,
        "intro. The Company relies on single-source suppliers ,"
        " for certain components, and supply interruptions could "
        "materially affect its results of operations. More.",
    )
    # A chunk holding only the second half (chunk boundary) still counts...
    tail = evidence[len(evidence) // 2 - 5 :]
    assert t.evidence_found(evidence, "unrelated words " + tail)
    # ...but a chunk sharing only a few words does not.
    assert not t.evidence_found(evidence, "The Company relies on many partners.")
    assert t.evidence_rank(evidence, ["nothing here", evidence]) == 2


def test_verify_item_rejects_paraphrased_evidence_and_ungrounded_answer():
    passage = (
        "Acme designs rockets. Acme sells rockets to coyotes through direct channels worldwide."
    )
    good = {
        "question": "How does Acme sell its rockets?",
        "answer": "Acme sells rockets to coyotes through direct channels.",
        "evidence": "Acme sells rockets to coyotes through direct channels worldwide.",
    }
    assert t.verify_item(good, passage, "Acme") is None
    assert "verbatim" in t.verify_item(
        {**good, "evidence": "Acme markets rockets to coyotes via direct sales globally."},
        passage,
        "Acme",
    )
    assert "grounded" in t.verify_item(
        {**good, "answer": "Acme sells satellites through resellers in Europe."}, passage, "Acme"
    )


def test_failure_cause_follows_pipeline_order():
    base = {"answered": True, "in_corpus": True, "evidence_rank": 2, "abstained": False}
    assert t.failure_cause({**base, "answered": False}) == "no answer (LLM error or empty)"
    assert "ingestion" in t.failure_cause({**base, "in_corpus": False, "evidence_rank": None})
    assert "ranking" in t.failure_cause({**base, "evidence_rank": None})
    assert "abstained" in t.failure_cause({**base, "abstained": True})
    assert "not grounded" in t.failure_cause({**base, "faithfulness": 0.2})


def _report(hit8, faith):
    return {
        "retrieval": {"evidence_hit@8": {"value": hit8}, "mrr": {"value": 0.5}},
        "ragas": {"faithfulness": {"value": faith}},
    }


def test_gate_fails_on_drop_and_on_metric_that_stopped_scoring():
    base = _report(0.8, 0.9)
    assert t.gate(_report(0.78, 0.88), base, t.GATED) == []  # within tolerance
    assert any("evidence_hit@8" in f for f in t.gate(_report(0.6, 0.9), base, t.GATED))
    assert any("not scored" in f for f in t.gate(_report(0.8, None), base, t.GATED))
    assert t.gate(_report(0.8, None), base, t.RETRIEVAL_GATED) == []


def test_assert_free_blocks_paid_models():
    t.assert_free("google/gemma-4-31b-it:free", "openrouter/free")
    try:
        t.assert_free("openai/gpt-4o")
    except t.CostGuardError:
        return
    raise AssertionError("paid model was allowed")


def test_chat_records_langfuse_generation_with_served_model_and_usage(monkeypatch):
    from src.observability import tracer

    response = SimpleNamespace(
        model="google/gemma-4-31b-it:free",
        usage=SimpleNamespace(prompt_tokens=120, completion_tokens=30),
        choices=[SimpleNamespace(message=SimpleNamespace(content="ok"))],
    )
    client = MagicMock()
    client.chat.completions.create.return_value = response
    monkeypatch.setattr(llm_client, "get_llm_client", lambda: client)
    exported = []
    exporter = MagicMock()
    exporter.add.side_effect = lambda span, end_ns, error: exported.append((span, error))
    monkeypatch.setattr(tracer, "get_exporter", lambda: exporter)

    root = tracer.start_trace("rag_qa", session_id="run-1")
    token = tracer.current_trace.set(root)
    try:
        assert llm_client.chat([{"role": "user", "content": "hi"}], model="openrouter/free") == "ok"
    finally:
        tracer.current_trace.reset(token)

    ((span, error),) = exported
    assert error is None
    assert (span.parent_id, span.trace_id, span.session_id) == (
        root.span_id,
        root.trace_id,
        "run-1",
    )
    assert span.attributes["langfuse.observation.type"] == "generation"
    assert span.attributes["langfuse.observation.model.name"] == "google/gemma-4-31b-it:free"
    assert span.attributes["langfuse.observation.usage_details"] == '{"input": 120, "output": 30}'


def test_exporter_is_a_no_op_without_keys(monkeypatch):
    from src.observability import tracer

    exporter = tracer.Exporter()
    exporter.enabled = False
    post = MagicMock()
    monkeypatch.setattr(tracer.requests, "post", post)
    exporter.add(tracer.start_trace("x"), 1, None)
    exporter.flush()
    post.assert_not_called()


def test_the_gate_catches_the_header_fix_being_undone():
    """The committed baseline against the real results from before the fix. The old
    baseline was that same run, so undoing the fix would have passed."""
    baseline = json.load(open(t.BASELINE_PATH))
    before_fix = json.load(open("evaluation/results/trust_eval_before_fix.json"))
    failures = t.gate(before_fix, baseline, t.RETRIEVAL_GATED)
    assert any(f.startswith("evidence_in_index") for f in failures)
    assert t.gate(baseline, baseline, t.GATED) == []


def test_accepting_retrieval_dates_every_part_and_changes_no_other_score():
    old = json.load(open("evaluation/results/trust_eval_before_fix.json"))
    run = {"retrieval": old["retrieval"] | {"mrr": {"value": 0.3, "scored": 50, "total": 50}}}
    merged = t.with_retrieval(old, run, "2026-12-29", "after the fix")

    assert merged["retrieval"]["mrr"]["value"] == 0.3
    parts = [k for k in old if k not in ("label", "timestamp", "retrieval")]
    assert {k: merged[k] for k in parts} == {k: old[k] for k in parts}

    assert merged["timestamp"] == "2026-12-29"
    assert "retrieval 2026-12-29" in merged["label"] and "2026-12-10" in merged["label"]
    assert merged["measured"]["retrieval"] == "2026-12-29: after the fix"
    for part in ("ragas", "by_section", "failure_causes"):
        assert merged["measured"][part].startswith("2026-12-10") and "before-fix" in (
            merged["measured"][part]
        )
    # A second acceptance must not move the older parts to the newer date.
    again = t.with_retrieval(merged, run, "2027-01-05", "again")
    assert again["measured"]["by_section"] == merged["measured"]["by_section"]
    assert again["label"].count("2026-12-29") == 0


def test_the_committed_result_says_which_parts_are_old():
    for path in (t.LATEST_PATH, t.BASELINE_PATH):
        result = json.load(open(path))
        day = result["timestamp"][:10]
        assert result["label"].startswith(f"retrieval {day};") and day > "2026-12-10"
    md = open(t.LATEST_PATH.replace(".json", ".md")).read()
    assert f"retrieval {day}" in md.splitlines()[0]
    for heading in ("## By 10-K section", "## Why weak items failed", "## Ten worst questions"):
        line = next(x for x in md.splitlines() if x.startswith(heading))
        assert "2026-12-10" in line
    row = next(x for x in md.splitlines() if x.startswith("| faithfulness"))
    assert "2026-12-10" in row


def test_accepting_retrieval_does_not_accept_a_worse_judged_run(monkeypatch, tmp_path):
    def result(faithfulness):
        base = json.load(open(t.BASELINE_PATH))
        base["ragas"]["faithfulness"]["value"] = faithfulness
        return base

    latest, baseline = tmp_path / "latest.json", tmp_path / "baseline.json"
    run = tmp_path / "run.json"
    latest.write_text(json.dumps(result(0.2)))
    baseline.write_text(json.dumps(result(0.8)))
    run.write_text(json.dumps({"retrieval": result(0.8)["retrieval"]}))
    monkeypatch.setattr(t, "LATEST_PATH", str(latest))
    monkeypatch.setattr(t, "BASELINE_PATH", str(baseline))
    argv = ["trust_eval", "accept-retrieval", "--from", str(run), "--why", "test"]
    monkeypatch.setattr("sys.argv", argv)
    assert t.main() == 0
    assert json.loads(baseline.read_text())["ragas"]["faithfulness"]["value"] == 0.8
    assert json.loads(latest.read_text())["ragas"]["faithfulness"]["value"] == 0.2
