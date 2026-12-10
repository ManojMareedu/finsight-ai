"""A failed or partial filing fetch must stop the evaluation corpus build with
"INGEST FAILED: n of N filings missing", and the CI retrieval gate must report
a short corpus as an ingest failure, never as a score regression."""

import sys
from types import SimpleNamespace

import pytest

import src.evaluation.dataset as dataset
from src.evaluation import trust_eval

FULL = "<html><body>" + "<p>The company sells products worldwide.</p>" * 200 + "</body></html>"
ENTRIES = [
    {
        "company": "Alpha",
        "ticker": "ALP",
        "cik": "1",
        "accession": "a-1",
        "form": "10-K",
        "url": "u1",
    },
    {
        "company": "Beta",
        "ticker": "BET",
        "cik": "2",
        "accession": "b-2",
        "form": "10-K",
        "url": "u2",
    },
]


class _FakeEmbeddings:
    def embed_documents(self, texts):
        return [[0.1, 0.2, 0.3] for _ in texts]


@pytest.fixture
def offline(monkeypatch, tmp_path):
    monkeypatch.setattr(dataset, "FILING_CACHE_DIR", str(tmp_path / "filings"))
    monkeypatch.setattr(dataset, "FETCH_INTERVAL_S", 0)
    monkeypatch.setattr(dataset, "MIN_FILING_BYTES", 5000)
    monkeypatch.setattr(dataset, "pinned_filings", lambda: ENTRIES)
    monkeypatch.setattr("src.rag.embeddings.get_embeddings", lambda: _FakeEmbeddings())
    return tmp_path


def _serve(monkeypatch, bodies: dict):
    def _get(url, **kwargs):
        body = bodies[url]
        if isinstance(body, Exception):
            raise body
        return SimpleNamespace(text=body, raise_for_status=lambda: None)

    monkeypatch.setattr(dataset.requests, "get", _get)


def test_failed_fetch_fails_ingest_loudly(offline, monkeypatch):
    _serve(monkeypatch, {"u1": FULL, "u2": ConnectionError("403 Forbidden")})
    with pytest.raises(
        dataset.IngestError, match=r"INGEST FAILED: 1 of 2 filings missing \(Beta\)"
    ):
        dataset.ingest_snapshot(str(offline / "chroma"))


def test_partial_fetch_fails_ingest_loudly_and_is_not_cached(offline, monkeypatch):
    truncated = FULL[: len(FULL) // 2]  # no closing </html>
    _serve(monkeypatch, {"u1": FULL, "u2": truncated})
    with pytest.raises(
        dataset.IngestError, match=r"INGEST FAILED: 1 of 2 filings missing \(Beta\)"
    ):
        dataset.ingest_snapshot(str(offline / "chroma"))
    assert not (offline / "filings" / "b-2.htm").exists()


def test_complete_corpus_ingests_and_warm_cache_skips_sec(offline, monkeypatch):
    _serve(monkeypatch, {"u1": FULL, "u2": FULL})
    assert dataset.ingest_snapshot(str(offline / "chroma")) > 0
    _serve(monkeypatch, {"u1": RuntimeError("SEC must not be called"), "u2": RuntimeError("no")})
    assert dataset.ingest_snapshot(str(offline / "chroma")) > 0


def test_ingest_cli_exits_non_zero_with_the_message(monkeypatch, capsys):
    def _fail(_dir):
        raise dataset.IngestError("INGEST FAILED: 3 of 24 filings missing (A, B, C)")

    monkeypatch.setattr(dataset, "ingest_snapshot", _fail)
    monkeypatch.setattr(sys, "argv", ["dataset", "ingest"])
    assert dataset.main() == 1
    assert "INGEST FAILED: 3 of 24 filings missing" in capsys.readouterr().out


def test_retrieval_gate_reports_ingest_failure_not_regression(monkeypatch, capsys):
    monkeypatch.setattr(trust_eval, "missing_from_index", lambda settings: ["JPMorgan Chase"])
    monkeypatch.setattr(sys, "argv", ["trust_eval", "retrieval"])
    assert trust_eval.main() == 2
    out = capsys.readouterr().out
    assert "INGEST FAILED: 1 of 24 filings missing" in out
    assert "REGRESSION" not in out
