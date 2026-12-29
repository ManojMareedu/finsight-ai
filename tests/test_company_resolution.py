"""Which company a request is about. Network-free: SEC's list is the conftest copy.

The page sends a name and no ticker, so a loose name match writes a report about
the wrong company with nobody noticing."""

import pytest

import src.utils.data_fetchers as df
from src.utils.data_fetchers import CompanyNotResolvedError, get_company_cik, resolve_company

pytestmark = pytest.mark.usefixtures("sec_list")


@pytest.mark.parametrize(
    "name,ticker,title",
    [
        ("Coca-Cola", "KO", "COCA COLA CO"),
        ("Google", "GOOGL", "Alphabet Inc."),
        ("Ford Motor Company", "F", "FORD MOTOR CO"),
        ("JP Morgan", "JPM", "JPMORGAN CHASE & CO"),
        ("Pfizer", "PFE", "PFIZER INC"),
        ("Facebook", "META", "Meta Platforms, Inc."),
        ("Berkshire Hathaway", "brk.b", "BERKSHIRE HATHAWAY INC"),
        # The ticker is how a caller says which Coca-Cola they mean.
        ("Coca-Cola", "COKE", "Coca-Cola Consolidated, Inc."),
    ],
)
def test_a_name_and_its_own_ticker_are_accepted(name, ticker, title):
    assert resolve_company(name, ticker).title == title


@pytest.mark.parametrize(
    "name,ticker",
    [
        ("Google", "TSLA"),  # "Google" is in no SEC title, which used to skip the check
        ("Facebook", "TSLA"),
        ("Some Unknown Brand", "TSLA"),
        ("Apple", "TSLA"),
        ("Coca-Cola", "PFE"),
        ("Morgan Stanley", "JPM"),
        ("Apple", "NOTREAL"),
    ],
)
def test_a_ticker_of_another_company_is_refused(name, ticker):
    with pytest.raises(CompanyNotResolvedError):
        resolve_company(name, ticker)


@pytest.mark.parametrize(
    "name,title",
    [
        ("Coca-Cola", "COCA COLA CO"),
        ("Ford Motor Company", "FORD MOTOR CO"),
        ("JP Morgan", "JPMORGAN CHASE & CO"),
        ("Google", "Alphabet Inc."),
        ("Bank of America", "BANK OF AMERICA CORP /DE/"),
        ("Johnson and Johnson", "JOHNSON & JOHNSON"),
        ("McDonald's", "MCDONALDS CORP"),
        ("Lauder", "ESTEE LAUDER COMPANIES INC"),
        ("aapl", "Apple Inc."),
        ("HP", "HP INC"),
    ],
)
def test_a_name_alone_finds_the_right_company(name, title):
    assert resolve_company(name).title == title


@pytest.mark.parametrize("name", ["Zeta Motor Company", "Chase Coleman", "Intelsat"])
def test_one_shared_word_is_not_a_match(name):
    # "Motor" alone used to be enough to pick Toyota.
    assert get_company_cik(name) is None


def test_every_registered_title_maps_back_to_its_own_company():
    for _ticker, title, cik in df._get_edgar_tickers():
        assert get_company_cik(title) == cik


def test_an_unreachable_sec_list_is_not_blamed_on_the_name(monkeypatch):
    def _down():
        raise RuntimeError("SEC_USER_AGENT is not set")

    monkeypatch.setattr(df, "_get_edgar_tickers", _down)
    with pytest.raises(df.CompanyLookupUnavailableError):
        resolve_company("Apple")


@pytest.mark.parametrize("name", ["Apple Bank", "Pfizer Animal Hospital", "Alphabet Soup Kitchen"])
def test_a_longer_name_is_not_the_company_it_starts_with(name):
    with pytest.raises(CompanyNotResolvedError):
        resolve_company(name)


@pytest.mark.parametrize(
    "name,title", [("Tesla Motors", "Tesla, Inc."), ("Pfizer Group", "PFIZER INC")]
)
def test_a_generic_last_word_does_not_hide_the_company(name, title):
    assert resolve_company(name).title == title
