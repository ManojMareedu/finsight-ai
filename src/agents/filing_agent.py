# src/agents/filing_agent.py
import logging
from itertools import zip_longest

from src.graph.state import DueDiligenceState
from src.rag.chroma_client import get_chroma_client
from src.rag.ingestion import ingest_company_filing
from src.rag.retriever import retrieve_context
from src.utils.data_fetchers import resolve_ticker

logger = logging.getLogger(__name__)


def filing_agent(state: DueDiligenceState) -> dict:
    """
    Agent 2: Financial Filing RAG.

    Checks if the company filing already exists in ChromaDB.
    If not, fetches from SEC EDGAR and ingests it on-demand.
    Then retrieves relevant chunks for financial analysis.
    """
    company = state["company_name"]
    provided_ticker = state.get("company_ticker", "")
    if provided_ticker is None:
        raise ValueError("Ticker must not be None")
    # resolve_ticker returns None when it can't match confidently; research_agent
    # has already failed closed by then, so here an empty string is the right
    # metadata value (chromadb rejects None).
    ticker = resolve_ticker(company, provided_ticker) or ""

    # --- On-demand ingestion ---
    # Check if we already have chunks for this company before hitting EDGAR
    try:
        client = get_chroma_client()
        collection = client.get_or_create_collection("financial_filings")
        existing = collection.get(where={"company": company}, limit=1)
        already_ingested = len(existing["ids"]) > 0
    except Exception as e:
        logger.warning(f"ChromaDB check failed for {company}: {e}")
        already_ingested = False

    if not already_ingested:
        logger.info(f"No filing found for {company} — ingesting from SEC EDGAR...")
        count = ingest_company_filing(company, ticker)
        if count == 0:
            logger.warning(
                f"Ingestion returned 0 chunks for {company}. "
                f"CIK lookup may have failed or the 10-K had no readable text."
            )
    else:
        logger.info(f"Filing already in ChromaDB for {company} — skipping ingestion")

    # --- Retrieval ---
    # One search per topic of the report
    risk_query = f"{company} risk factors business challenges regulatory"
    queries = [
        f"{company} revenue profit financial performance results",
        risk_query,
        f"{company} competitive position market share industry",
        f"{company} future outlook growth strategy guidance",
    ]

    found: dict[str, list[str]] = {}
    for query in queries:
        try:
            docs = retrieve_context(query, company=company)
            found[query] = [d.page_content for d in docs]
        except Exception as e:
            logger.warning(f"Retrieval failed for query '{query}': {e}")
            found[query] = []

    # What got worse this year stands in Management's Discussion, not among the risk
    # factors. One search inside that item, the same words for every company.
    worse: list[str] = []
    try:
        query = f"{company} decline in revenue, losses, higher costs, lower demand"
        docs = retrieve_context(query, company=company, section="7")
        worse = [d.page_content for d in docs if d.page_content not in found[risk_query]][:2]
    except Exception as e:
        logger.warning(f"Search in Management's Discussion failed: {e}")

    # The best passage of each search in turn, then each second best, without repeats.
    # One list after the other would give the report the first search only.
    unique_chunks = list(
        dict.fromkeys(c for rank in zip_longest(*found.values()) for c in rank if c)
    )

    logger.info(f"Filing agent retrieved {len(unique_chunks)} unique chunks for {company}")

    return {
        "filing_chunks": unique_chunks,
        "retrieved_context": unique_chunks[:8],  # read by the report step
        "risk_context": found[risk_query],  # read by the risk step
        "discussion_context": worse,  # read by the risk step, in a block of its own
    }
