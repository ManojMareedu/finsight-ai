"""Network-free tests for src/graph/workflow.route_after_risk.

F10/J7: this conditional edge was entirely untested. If the iteration guard
is dropped, a persistently high risk score loops the graph forever."""

import re

from src.agents.research_agent import _build_queries
from src.graph.workflow import route_after_risk
from src.utils.deadline import report_deadline

WEB = {"web_search_results": [{"n": 1, "title": "t", "url": "https://x.example", "text": "t"}]}


def test_high_risk_loops_back_to_research():
    state = {"risk_score": 0.9, "iterations": 0, **WEB}
    assert route_after_risk(state) == "needs_deeper_research"


def test_low_risk_proceeds_to_synthesis():
    state = {"risk_score": 0.2, "iterations": 0}
    assert route_after_risk(state) == "proceed_to_synthesis"


def test_high_risk_but_iteration_bound_reached_proceeds():
    # Without the iterations < 3 guard this would loop forever.
    state = {"risk_score": 0.95, "iterations": 3, **WEB}
    assert route_after_risk(state) == "proceed_to_synthesis"


def test_missing_state_keys_default_to_safe_values():
    assert route_after_risk({}) == "proceed_to_synthesis"


def test_rerun_queries_target_identified_risks():
    # J13: a re-research pass must search something the first pass didn't,
    # or the loop is a 3x-cost no-op. The second pass's queries should differ
    # from the first pass's and reference the risk categories found.
    first_pass = _build_queries("Acme Corp", [])
    risks = [
        {"category": "Supply Chain", "description": "..."},
        {"category": "Regulatory", "description": "..."},
    ]
    second_pass = _build_queries("Acme Corp", risks)

    assert second_pass != first_pass
    assert any("Supply Chain" in q for q in second_pass)
    assert any("Regulatory" in q for q in second_pass)


def test_every_risk_high_is_high_risk():
    # An all-HIGH report scores exactly 0.7, which "more than 0.7" let through.
    assert route_after_risk({"risk_score": 0.7, "iterations": 1, **WEB}) == "needs_deeper_research"
    assert route_after_risk({"risk_score": 0.69, "iterations": 1, **WEB}) == "proceed_to_synthesis"


def test_no_second_pass_without_anything_new_to_read():
    # Without web search a second pass sends the model the same text again.
    state = {"risk_score": 0.9, "iterations": 1, "web_search_results": []}
    assert route_after_risk(state) == "proceed_to_synthesis"


def test_no_second_pass_when_it_would_not_fit_the_deadline():
    state = {"risk_score": 0.9, "iterations": 1, **WEB}
    with report_deadline(60):
        assert route_after_risk(state) == "proceed_to_synthesis"


def test_no_second_pass_once_the_searches_are_spent():
    state = {"risk_score": 0.9, "iterations": 1, "web_searches": 4, **WEB}
    assert route_after_risk(state) == "proceed_to_synthesis"


def test_search_text_does_not_say_risk_twice():
    assert _build_queries("Acme", [{"category": "Market Risk"}])[0].lower().count("risk") == 1


def test_search_text_has_no_year():
    assert not any(re.search(r"\b20\d\d\b", q) for q in _build_queries("Acme Corp", []))
