"""Network-free unit tests for src/utils/data_fetchers.py pure logic.

Covers ticker resolution, large-number formatting, CIK lookup and finding the newest
10-K. The key figures have their own file, test_figures_from_latest_10k.py."""

import src.utils.data_fetchers as df
from src.utils.data_fetchers import (
    _fmt_large,
    resolve_ticker,
)

# --- resolve_ticker -----------------------------------------------------------


def test_resolve_ticker_prefers_provided():
    assert resolve_ticker("Apple", "aapl") == "AAPL"


def test_resolve_ticker_known_map_exact():
    assert resolve_ticker("Apple") == "AAPL"
    assert resolve_ticker("nvidia") == "NVDA"


def test_resolve_ticker_strips_legal_suffix():
    assert resolve_ticker("Apple Inc") == "AAPL"


def test_resolve_ticker_unknown_company_fails_closed():
    # Unknown company -> None, never a truncated guess (old behavior guessed
    # "ZETA", which could silently collide with a real ticker).
    assert resolve_ticker("Zeta Corp") is None


def test_resolve_ticker_no_substring_collision():
    # "Intelsat" must not match "intel" via substring, and "Meta Materials"
    # must not match "meta" via substring — both are real companies distinct
    # from the mega-caps they'd have collided with under the old partial match.
    assert resolve_ticker("Intelsat") is None
    assert resolve_ticker("Meta Materials") is None


# --- _fmt_large -------------------------------------------


def test_fmt_large_scales():
    assert _fmt_large(1_500_000_000_000) == "$1.50T"
    assert _fmt_large(2_500_000_000) == "$2.50B"
    assert _fmt_large(3_500_000) == "$3.50M"
    assert _fmt_large(500) == "$500"


def test_fmt_large_negative_scales_with_sign():
    # A net loss must scale like a profit does, not fall through every
    # threshold (all false for a negative value) into an unscaled figure.
    assert _fmt_large(-5_000_000_000) == "-$5.00B"
    assert _fmt_large(-500) == "-$500"


class _FakeResp:
    def __init__(self, payload):
        self._payload = payload

    def raise_for_status(self):
        pass

    def json(self):
        return self._payload


# --- CIK lookup caching (P2-4) -----------------------------------------------


def test_company_tickers_fetched_once_across_lookups(monkeypatch):
    df._get_edgar_tickers.cache_clear()
    calls = {"n": 0}

    payload = {
        "0": {"ticker": "AAPL", "title": "Apple Inc.", "cik_str": 320193},
        "1": {"ticker": "MSFT", "title": "Microsoft Corp", "cik_str": 789019},
    }

    def _counting_get(*a, **k):
        calls["n"] += 1
        return _FakeResp(payload)

    monkeypatch.setattr(df.requests, "get", _counting_get)

    # Three lookups (as happens across research/filing/synthesis) -> one download
    assert df.get_company_cik("AAPL") == "320193"
    assert df.get_company_cik("Microsoft") == "789019"
    assert df.get_company_cik("Apple") == "320193"
    assert calls["n"] == 1

    df._get_edgar_tickers.cache_clear()


def test_cik_fetch_failure_not_cached(monkeypatch):
    df._get_edgar_tickers.cache_clear()

    def _boom(*a, **k):
        raise RuntimeError("network down")

    monkeypatch.setattr(df.requests, "get", _boom)
    assert df.get_company_cik("Apple") is None  # error -> None, not cached

    payload = {"0": {"ticker": "AAPL", "title": "Apple Inc.", "cik_str": 320193}}
    monkeypatch.setattr(df.requests, "get", lambda *a, **k: _FakeResp(payload))
    assert df.get_company_cik("Apple") == "320193"  # retried successfully

    df._get_edgar_tickers.cache_clear()


# --- 10-K lookup past the recent window ----------------------------------------


class _FakeResponse:
    def __init__(self, payload):
        self._payload = payload

    def raise_for_status(self):
        return None

    def json(self):
        return self._payload


_OLDER_PAGE = {
    "form": ["8-K", "10-K"],
    "accessionNumber": ["0000019617-25-000100", "0000019617-25-000042"],
    "filingDate": ["2025-11-02", "2025-02-14"],
    "primaryDocument": ["ck-8k.htm", "jpm-10k.htm"],
}


def test_latest_10k_falls_back_to_the_older_submission_pages(monkeypatch):
    # filings.recent holds only the newest 1000 submissions; a heavy filer can
    # push its own 10-K out of it, and reading only `recent` then returns nothing.
    monkeypatch.setattr(df, "_throttle_edgar", lambda: None)
    monkeypatch.setattr(
        df.requests, "get", lambda url, **kw: _FakeResponse(_OLDER_PAGE), raising=True
    )
    data = {
        "filings": {
            "recent": {
                "form": ["4", "8-K"],
                "accessionNumber": ["a", "b"],
                "filingDate": ["2026-09-01", "2026-08-01"],
                "primaryDocument": ["x.htm", "y.htm"],
            },
            "files": [{"name": "CIK0000019617-submissions-001.json"}],
        }
    }
    assert df._latest_10k(data) == ("0000019617-25-000042", "jpm-10k.htm", "2025-02-14")


def test_latest_10k_does_not_fetch_older_pages_when_recent_has_one(monkeypatch):
    def _boom(*a, **kw):
        raise AssertionError("older submission pages fetched unnecessarily")

    monkeypatch.setattr(df.requests, "get", _boom, raising=True)
    data = {
        "filings": {
            "recent": {
                "form": ["10-K"],
                "accessionNumber": ["0000320193-25-000073"],
                "filingDate": ["2025-10-30"],
                "primaryDocument": ["aapl-10k.htm"],
            },
            "files": [{"name": "CIK0000320193-submissions-001.json"}],
        }
    }
    assert df._latest_10k(data)[0] == "0000320193-25-000073"


def test_clean_filing_text_drops_hidden_inline_xbrl_header():
    # Real 10-Ks open with a hidden <ix:header> of XBRL contexts. Stripping only
    # its tags kept the contents, which filled the 150k-char ingestion budget
    # with "us-gaap:...Member" tokens instead of filing prose.
    raw = (
        "<html><body><div style='display:none'><ix:header><ix:hidden>"
        "<ix:nonNumeric name='dei:AmendmentFlag'>false</ix:nonNumeric>"
        "us-gaap:CommonStockMember us-gaap:RetainedEarningsMember</ix:hidden>"
        "<ix:resources><xbrli:context id='c-1'>0000019617 2025-12-31</xbrli:context>"
        "</ix:resources></ix:header></div>"
        "<p>The Firm is a leading financial services company with operations worldwide.</p>"
        "<p>Revenue was <ix:nonFraction name='us-gaap:Revenues'>182,447</ix:nonFraction> "
        "million for the year.</p></body></html>"
    )
    text = df._clean_filing_text(raw)
    assert "us-gaap:CommonStockMember" not in text
    assert "0000019617 2025-12-31" not in text
    assert "The Firm is a leading financial services company" in text
    assert "182,447" in text  # inline facts in the body keep their values
