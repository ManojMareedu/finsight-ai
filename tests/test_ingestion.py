"""Network-free unit test for src/rag/ingestion.py Chroma ID namespacing.

Two companies that would guess the same truncated ticker under the old scheme
(e.g. "American Express" / "American Airlines" -> "AMER") must not collide now
that chunk IDs are namespaced by CIK, and collection.upsert (not .add) is used
so a re-ingest doesn't 500 on duplicate IDs."""

import src.agents.filing_agent as filing_agent_module
import src.rag.ingestion as ingestion_module


class _FakeEmbeddings:
    def embed_documents(self, texts):
        return [[0.0] for _ in texts]


class _FakeCollection:
    def __init__(self):
        self.upserted_ids: list[str] = []

    def upsert(self, ids, embeddings, metadatas, documents):
        self.upserted_ids.extend(ids)

    def add(self, *a, **k):
        raise AssertionError("collection.add should not be called; ingestion must upsert")


class _FakeClient:
    def __init__(self):
        self.collection = _FakeCollection()

    def get_or_create_collection(self, name, metadata=None):
        return self.collection


def test_ids_namespaced_by_cik_and_upsert_used(monkeypatch):
    fake_client = _FakeClient()
    monkeypatch.setattr(ingestion_module, "get_chroma_client", lambda: fake_client)
    monkeypatch.setattr(ingestion_module, "get_embeddings", lambda: _FakeEmbeddings())
    monkeypatch.setattr(
        ingestion_module, "get_latest_10k_html", lambda cik: "<p>" + "Some filing text. " * 50
    )
    # Same guessed ticker prefix, different real CIKs -> must not collide.
    monkeypatch.setattr(
        ingestion_module,
        "get_company_cik",
        lambda name: "0000111" if "Express" in name else "0000222",
    )

    ingestion_module.ingest_company_filing("American Express", "AMER")
    express_ids = list(fake_client.collection.upserted_ids)

    fake_client.collection.upserted_ids.clear()
    ingestion_module.ingest_company_filing("American Airlines", "AMER")
    airlines_ids = list(fake_client.collection.upserted_ids)

    assert express_ids, "expected chunks to be upserted"
    assert set(express_ids).isdisjoint(airlines_ids)
    assert all(i.startswith("0000111_") for i in express_ids)
    assert all(i.startswith("0000222_") for i in airlines_ids)


# --- filing_agent None-into-Chroma-metadata regression -----------------------
# A None metadata value shipped once despite green pytest (chromadb rejects
# None). filing_agent.py is untouched this round; this only tests it.


class _FakeFilingCollection:
    def get(self, where=None, limit=None):
        return {"ids": []}


class _FakeFilingChromaClient:
    def get_or_create_collection(self, name):
        return _FakeFilingCollection()


def test_filing_agent_never_passes_none_ticker_to_ingestion(monkeypatch):
    captured = {}

    def _fake_ingest(company, ticker):
        captured["ticker"] = ticker
        return 1

    monkeypatch.setattr(filing_agent_module, "get_chroma_client", lambda: _FakeFilingChromaClient())
    monkeypatch.setattr(filing_agent_module, "ingest_company_filing", _fake_ingest)
    monkeypatch.setattr(filing_agent_module, "retrieve_context", lambda query, company: [])
    monkeypatch.setattr(filing_agent_module, "resolve_ticker", lambda name, provided: None)

    state = {"company_name": "Unresolvable Company XYZ", "company_ticker": ""}
    filing_agent_module.filing_agent(state)

    assert captured["ticker"] is not None
    assert captured["ticker"] == ""


# --- unified Chroma client (item 19) -----------------------------------------
# filing_agent, ingestion and the retriever each used to open their own
# chromadb.PersistentClient against the same sqlite-backed directory. They
# must now all resolve through the single module-level client in
# src.rag.chroma_client.


def test_single_chroma_client_shared_across_modules(monkeypatch, tmp_path):
    import src.rag.chroma_client as chroma_client
    import src.rag.retriever as retriever_module

    monkeypatch.setattr(chroma_client, "_client", None)
    fake_settings = type("S", (), {"chroma_persist_dir": str(tmp_path)})()
    monkeypatch.setattr(chroma_client, "get_settings", lambda: fake_settings)

    assert filing_agent_module.get_chroma_client is chroma_client.get_chroma_client
    assert ingestion_module.get_chroma_client is chroma_client.get_chroma_client
    assert retriever_module.get_chroma_client is chroma_client.get_chroma_client
    assert chroma_client.get_chroma_client() is chroma_client.get_chroma_client()


# --- whole sections -----------------------------------------------------------


def _long_filing(headings=True):
    risk, end = (
        ("<p>Item 1A. Risk Factors</p>", "<p>Item 2. Properties</p>") if headings else ("", "")
    )
    body = "".join(f"<p>Risk number {i} is described in this sentence.</p>" for i in range(6000))
    return f"<html><body>{risk}{body}{end}</body></html>"


def test_a_section_is_stored_past_the_old_150000_character_cap():
    chunks = ingestion_module.filing_chunks(_long_filing(), {"company": "X"})
    assert any("Risk number 5999 " in c.page_content for c in chunks)
    assert chunks[0].metadata["section"] == "1A"
    assert {c.metadata["company"] for c in chunks} == {"X"}


def test_a_filing_that_cannot_be_split_keeps_its_first_150000_characters(caplog):
    chunks = ingestion_module.filing_chunks(_long_filing(headings=False), {"company": "X"})
    text = " ".join(c.page_content for c in chunks)
    assert "Risk number 0 " in text and "Risk number 5999 " not in text
    assert "could not be split" in caplog.text


def test_a_filing_missing_a_main_section_also_keeps_the_rest_of_its_text():
    """Never less than before: Wells Fargo's 10-K has only Item 1 under its own heading."""
    raw = _long_filing().replace("</body>", "<p>Unlabelled words about the competition.</p></body>")
    chunks = ingestion_module.filing_chunks(raw, {"company": "X"})
    rest = [c.page_content for c in chunks if c.metadata["section"] == ""]
    assert "Unlabelled words about the competition." in " ".join(rest)
    assert "Risk number 10 " not in " ".join(rest), "stored once, not twice"
