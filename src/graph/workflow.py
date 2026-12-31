import logging

from langgraph.graph import END, StateGraph

from src.agents.filing_agent import filing_agent
from src.agents.research_agent import research_agent
from src.agents.risk_agent import risk_agent
from src.agents.synthesis_agent import synthesis_agent
from src.graph.state import DueDiligenceState
from src.utils.config import get_settings
from src.utils.deadline import remaining

logger = logging.getLogger(__name__)

SPARE_S = 5  # for the steps of a second pass that wait for nobody


def route_after_research(state: DueDiligenceState) -> str:
    """A second pass brings only new web facts, so it does not search the filing again."""
    return "risk" if state.get("iterations", 0) > 1 else "filing"


def route_after_risk(state: DueDiligenceState) -> str:
    """
    Conditional edge after risk assessment: high risk earns a deeper research
    pass, otherwise go on to synthesis.

    "High" includes the threshold itself. A report whose risks are all HIGH scores
    exactly 0.7, and that is the case this loop exists for; "more than 0.7" needed
    at least one CRITICAL.

    A pass is only worth its model call if it can read something new (the filing
    does not change, only web pages do), has searches left, and can still leave time to
    write the report.
    """
    settings = get_settings()
    risk_score = state.get("risk_score", 0.0)
    iterations = state.get("iterations", 0)

    if (
        risk_score >= settings.risk_threshold
        and iterations < settings.max_agent_iterations
        and state.get("web_search_results")
        and state.get("web_searches", 0) < settings.web_searches_per_report
        and remaining() > settings.web_pass_s + settings.llm_chain_timeout_s + SPARE_S
    ):
        logger.info(f"Risk score {risk_score}, iterations={iterations}: looping back to research")
        return "needs_deeper_research"

    return "proceed_to_synthesis"


def build_workflow():
    r"""
    Build and compile the LangGraph workflow.

    Flow:
        research -> filing -> risk ---[low risk]---> synthesis -> END
                                  \--[high risk]--> research -> risk (once)
    """
    graph = StateGraph(DueDiligenceState)

    # Register nodes
    graph.add_node("research", research_agent)
    graph.add_node("filing", filing_agent)
    graph.add_node("risk", risk_agent)
    graph.add_node("synthesis", synthesis_agent)

    # Entry point
    graph.set_entry_point("research")

    # Fixed edges
    graph.add_conditional_edges("research", route_after_research, ["filing", "risk"])
    graph.add_edge("filing", "risk")

    # Conditional edge after risk
    graph.add_conditional_edges(
        "risk",
        route_after_risk,
        {
            "needs_deeper_research": "research",
            "proceed_to_synthesis": "synthesis",
        },
    )

    graph.add_edge("synthesis", END)

    return graph.compile()
