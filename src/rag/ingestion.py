import logging
import re
from typing import Any, Mapping, cast

from langchain.text_splitter import RecursiveCharacterTextSplitter
from langchain_core.documents import Document

from src.rag.chroma_client import get_chroma_client
from src.rag.embeddings import get_embeddings
from src.rag.sections import filing_sections
from src.utils.data_fetchers import _clean_filing_text, get_company_cik, get_latest_10k_html

logger = logging.getLogger(__name__)

# Chunk configuration
splitter = RecursiveCharacterTextSplitter(
    chunk_size=1000,
    chunk_overlap=200,
    length_function=len,
    separators=["\n\n", "\n", ". ", " ", ""],
)


# How much of the other text is stored when a main section cannot be found.
UNSPLIT_CHARS = 150_000


def filing_chunks(raw: str, metadata: dict[str, Any]) -> list[Document]:
    """A filing's Items 1, 1A, 1C, 7 and 7A in full, as chunks. Evaluation uses this too,
    so that it measures what the app stores."""
    sections = filing_sections(raw)
    missing = [item for item in ("1", "1A", "7") if item not in sections]
    if missing:
        logger.warning(
            "10-K of %s could not be split fully (no Item %s); also storing the first %d "
            "characters of the rest",
            metadata.get("company"),
            ", ".join(missing),
            UNSPLIT_CHARS,
        )
        rest = _clean_filing_text(raw)
        for text in sections.values():
            rest = rest.replace(text, "")
        sections[""] = rest[:UNSPLIT_CHARS]
    return splitter.create_documents(
        texts=[clean_sec_text(text) for text in sections.values()],
        metadatas=[{**metadata, "section": item} for item in sections],
    )


def ingest_company_filing(company_name: str, ticker: str) -> int:
    """
    Fetch SEC filing → chunk → embed → store in ChromaDB.
    Returns number of chunks stored.
    """

    logger.info(f"Fetching filing for {company_name}")

    cik = get_company_cik(company_name)
    if not cik:
        logger.warning("CIK not found")
        return 0

    raw = get_latest_10k_html(cik)
    if not raw:
        logger.warning("No filing text")
        return 0

    chunks = filing_chunks(
        raw, {"company": company_name, "ticker": ticker, "source": "SEC_10K", "cik": cik}
    )
    if not chunks:
        logger.warning("No filing text")
        return 0

    logger.info(f"Created {len(chunks)} chunks")

    # ChromaDB
    client = get_chroma_client()

    collection = client.get_or_create_collection(
        name="financial_filings",
        metadata={"hnsw:space": "cosine"},
    )

    embeddings_model = get_embeddings()

    texts = [c.page_content for c in chunks]
    metadatas = [c.metadata for c in chunks]

    embeddings = cast(Any, embeddings_model.embed_documents(texts))
    metadatas = cast(Any, metadatas)

    # Namespace by CIK, not the guessed ticker — two different companies can
    # share a truncated/guessed ticker (e.g. "American Express" and "American
    # Airlines" both landing on "AMER"), which would collide and overwrite
    # each other's chunks. CIK is the actual unique SEC identifier.
    ids = [f"{cik}_{i}" for i in range(len(texts))]

    collection.upsert(
        ids=ids,
        embeddings=embeddings,
        metadatas=cast(list[Mapping[str, Any]], metadatas),
        documents=texts,
    )

    return len(chunks)


def clean_sec_text(text: str) -> str:
    """
    Remove SEC XBRL / XML noise.
    """
    # remove XML/HTML tags
    text = re.sub(r"<[^>]+>", " ", text)

    # remove URLs
    text = re.sub(r"http\S+", " ", text)

    # collapse whitespace
    text = re.sub(r"\s+", " ", text)

    return text.strip()
