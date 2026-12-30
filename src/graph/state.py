from operator import add
from typing import Annotated, List, Optional, TypedDict


class DueDiligenceState(TypedDict):
    # INPUT
    company_name: str
    company_ticker: Optional[str]

    # Research agent outputs
    web_search_results: List[dict]  # pages: n, pass, title, url, text
    web_facts: List[dict]  # what those pages state, checked: n, fact, quote, risk, ...
    web_searches: Annotated[int, add]  # reducer → searches made for this report
    financial_metrics: dict  # authoritative EDGAR figures — wins over LLM guesses

    # Filing RAG outputs
    filing_chunks: List[str]
    retrieved_context: List[str]
    risk_context: List[str]  # passages of the risk search, for the risk step
    discussion_context: List[str]  # what got worse, from Management's Discussion (Item 7)

    # Risk agent outputs
    identified_risks: List[dict]
    risk_score: float
    risk_model: str  # the model that wrote identified_risks
    degraded: bool  # True if any agent fell back instead of failing loudly

    # Synthesis output
    final_report: Optional[dict]

    # Control flow
    research_complete: bool
    iterations: Annotated[int, add]  # reducer → increments
    error_messages: List[str]
