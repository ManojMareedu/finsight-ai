import os

# EDGAR helpers refuse to build a request without SEC_USER_AGENT. Tests mock
# every HTTP call, so any non-empty value will do; no address is ever sent.
os.environ.setdefault("SEC_USER_AGENT", "FinSightAI-tests")
# A developer's .env holds real Langfuse keys; without this every test that
# reaches chat() would post spans to their project.
os.environ["LANGFUSE_PUBLIC_KEY"] = os.environ["LANGFUSE_SECRET_KEY"] = ""

# Nor may a test spend search credits.
os.environ["TAVILY_API_KEY"] = ""

import pytest  # noqa: E402

# (ticker, registered title, CIK) copied from SEC's company_tickers.json on
# 2026-12-29, in SEC's own order (roughly by size): the order matters, because a
# first-match search is what used to turn "Coca-Cola" into a European bottler.
SEC_LIST = (
    ("GOOGL", "Alphabet Inc.", "1652044"),
    ("AAPL", "Apple Inc.", "320193"),
    ("TSLA", "Tesla, Inc.", "1318605"),
    ("META", "Meta Platforms, Inc.", "1326801"),
    ("BRK-B", "BERKSHIRE HATHAWAY INC", "1067983"),
    ("JPM", "JPMORGAN CHASE & CO", "19617"),
    ("JNJ", "JOHNSON & JOHNSON", "200406"),
    ("TM", "TOYOTA MOTOR CORP/", "1094517"),
    ("CCEP", "COCA-COLA EUROPACIFIC PARTNERS plc", "1650107"),
    ("MS", "MORGAN STANLEY", "895421"),
    ("KO", "COCA COLA CO", "21344"),
    ("PG", "PROCTER & GAMBLE Co", "80424"),
    ("PFE", "PFIZER INC", "78003"),
    ("BAC", "BANK OF AMERICA CORP /DE/", "70858"),
    ("F", "FORD MOTOR CO", "37996"),
    ("COKE", "Coca-Cola Consolidated, Inc.", "317540"),
    ("MCD", "MCDONALDS CORP", "63908"),
    ("HP", "Helmerich & Payne, Inc.", "46765"),
    ("HPQ", "HP INC", "47217"),
    ("EL", "ESTEE LAUDER COMPANIES INC", "1001250"),
)


@pytest.fixture
def sec_list(monkeypatch):
    """Resolve companies against the list above instead of the network."""
    import src.utils.data_fetchers as df

    monkeypatch.setattr(df, "_get_edgar_tickers", lambda: SEC_LIST)


@pytest.fixture(autouse=True)
def _no_saved_reports(monkeypatch, tmp_path):
    """Tests must neither read nor write the developer's data/reports."""
    import src.utils.report_store as store

    monkeypatch.setattr(store, "_path", lambda cik: str(tmp_path / "saved" / f"{int(cik)}.json"))


@pytest.fixture(autouse=True)
def _no_held_reports(monkeypatch):
    """Nor may one test's degraded report answer another test's request."""
    import src.api.routes.analyze as route

    monkeypatch.setattr(route, "_degraded_reports", {}, raising=False)


@pytest.fixture(autouse=True)
def _no_changed_10k(monkeypatch):
    """Nor may a cached report ask SEC whether its 10-K was changed since."""
    import src.api.routes.analyze as route

    monkeypatch.setattr(route, "changed_10k_since", lambda cik, day: False)
