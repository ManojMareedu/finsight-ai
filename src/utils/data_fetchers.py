import datetime
import logging
import re
import time
import unicodedata
from functools import lru_cache
from typing import Iterator, NamedTuple, Optional

import requests
from bs4 import BeautifulSoup

from src.utils.config import get_settings
from src.utils.retry import retry_with_backoff

logger = logging.getLogger(__name__)


def _edgar_headers() -> dict:
    agent = get_settings().sec_user_agent.strip()
    if not agent:
        raise RuntimeError("SEC_USER_AGENT is not set. SEC EDGAR requires '<App> <contact email>'.")
    return {"User-Agent": agent}


# This is a per-process floor, not a cluster-wide limiter — every fork/worker
# gets its own 100ms clock. Fine for a single container; would need a shared
# token bucket if this ever runs as more than one process against SEC's 10
# req/s policy.
_EDGAR_MIN_INTERVAL = 0.1
_last_edgar_call = 0.0


def _throttle_edgar() -> None:
    global _last_edgar_call
    elapsed = time.monotonic() - _last_edgar_call
    if elapsed < _EDGAR_MIN_INTERVAL:
        time.sleep(_EDGAR_MIN_INTERVAL - elapsed)
    _last_edgar_call = time.monotonic()


# Common legal suffixes stripped before matching a company name against
# KNOWN_TICKERS, so "Apple Inc" still matches "apple" without letting
# substring matching hit unrelated companies (see resolve_ticker).
_LEGAL_SUFFIX_RE = re.compile(r"\b(inc|incorporated|corp|corporation|co|company|ltd|llc|plc)\b\.?")


class CompanyNotResolvedError(Exception):
    """Raised when a company name cannot be confidently resolved to a ticker
    or SEC CIK. Callers must fail closed (e.g. HTTP 422) instead of guessing —
    a wrong guess silently analyzes the wrong company."""


class CompanyLookupUnavailableError(Exception):
    """SEC's company list could not be read (SEC down, SEC_USER_AGENT unset).
    Nothing is wrong with the name the caller typed, so do not say there is."""


# Fallback map for common companies where name-to-ticker is ambiguous.
#
# T0-4: this duplicates data that _get_edgar_tickers() also has, but it isn't
# dead weight — it's the only ticker lookup that works before any network call
# (or SEC list cache) exists, so research_agent/filing_agent get a real ticker
# for logging/metadata on the very first request instead of "" until the
# cache warms. Deleting it means resolve_ticker degrades to "provided_ticker
# or nothing" and every offline/pure-function test for it goes with it — kept
# for now; get_company_cik remains the sole source of truth for the CIK either
# way, so this map cannot cause a wrong-company analysis.
KNOWN_TICKERS: dict[str, str] = {
    "apple": "AAPL",
    "microsoft": "MSFT",
    "tesla": "TSLA",
    "google": "GOOGL",
    "alphabet": "GOOGL",
    "amazon": "AMZN",
    "meta": "META",
    "facebook": "META",
    "nvidia": "NVDA",
    "netflix": "NFLX",
    "jpmorgan": "JPM",
    "jp morgan": "JPM",
    "berkshire": "BRK-B",
    "johnson": "JNJ",
    "walmart": "WMT",
    "visa": "V",
    "mastercard": "MA",
    "salesforce": "CRM",
    "adobe": "ADBE",
    "intel": "INTC",
    "amd": "AMD",
    "qualcomm": "QCOM",
    "broadcom": "AVGO",
    "oracle": "ORCL",
    "ibm": "IBM",
    "spotify": "SPOT",
    "uber": "UBER",
    "airbnb": "ABNB",
    "palantir": "PLTR",
    "coinbase": "COIN",
    # Brands whose obvious match in SEC's list is a different company
    # (Citi Trends, Helmerich & Payne) or that SEC spells differently.
    "citi": "C",
    "hp": "HPQ",
    "steve madden": "SHOO",
}


def resolve_ticker(company_name: str, provided_ticker: str = "") -> Optional[str]:
    """
    Returns the best ticker guess for a company name, or None if it cannot be
    resolved with confidence. Priority: provided_ticker > exact match against
    KNOWN_TICKERS (after stripping legal suffixes like "Inc"/"Corp").

    No more substring guessing and no more "first 4 letters" fallback — those
    silently matched the wrong company (e.g. "Intelsat" -> INTC via substring
    "intel", "Zeta Corp" -> "ZETA" via truncation). A caller getting None back
    must resolve via the authoritative SEC CIK lookup or fail closed.
    """
    if provided_ticker and provided_ticker.strip():
        return provided_ticker.strip().upper()
    name_lower = company_name.lower().strip()
    if name_lower in KNOWN_TICKERS:
        return KNOWN_TICKERS[name_lower]
    stripped = _LEGAL_SUFFIX_RE.sub("", name_lower).strip()
    if stripped in KNOWN_TICKERS:
        return KNOWN_TICKERS[stripped]
    return None


_TITLE_NOISE_RE = re.compile(r"/[a-z]{2,3}/?$|['\u2019.]")
_FILLER_WORDS = {
    *("the", "and", "inc", "incorporated", "corp", "corporation", "co", "company", "companies"),
    *("ltd", "llc", "plc"),
}


# Words people add to a company's name without meaning another company.
_GENERIC_LAST_WORDS = {"motors", "group", "holdings"}


def _name_words(name: str) -> list[str]:
    """A name reduced to the words that identify the issuer, so "Coca-Cola" and
    "COCA COLA CO", or "Ford Motor Company" and "FORD MOTOR CO", compare equal."""
    text = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode().lower().strip()
    words = re.findall(r"[a-z0-9]+", _TITLE_NOISE_RE.sub("", text))
    return [w for w in words if w not in _FILLER_WORDS] or words


def _contains_words(haystack: list[str], needle: list[str]) -> bool:
    n = len(needle)
    return any(haystack[i : i + n] == needle for i in range(len(haystack) - n + 1))


def get_company_cik(company_name: str) -> Optional[str]:
    """
    Use EDGAR's company_tickers.json for reliable CIK lookup.
    No scraping - official SEC endpoint, updated daily.

    The ticker list is fetched once per process (see _get_edgar_tickers) rather
    than re-downloaded on every call — get_company_cik runs several times per
    analysis (research, filing ingestion, synthesis).
    """
    try:
        tickers = _get_edgar_tickers()
    except Exception as e:
        logger.error(f"Failed to fetch EDGAR company list: {e}")
        return None

    name_lower = company_name.lower().strip()

    # Exact SEC title first: the canonical name handed downstream must always map
    # back to its own CIK. Then brand names SEC does not list ("Google"), which
    # go before tickers because "HP" is also Helmerich & Payne's symbol. Then an
    # exact ticker (the user typed "TSLA").
    for _ticker, title, cik in tickers:
        if name_lower == title.lower():
            return cik
    for symbol in filter(None, (resolve_ticker(company_name), name_lower.upper())):
        for ticker, _title, cik in tickers:
            if symbol == ticker.upper():
                return cik

    # Then by the identifying words, strictest rule first. A rule is tried on the
    # whole list before the next, looser one: taking the first title that shared
    # one word is what sent "Ford Motor Company" to Toyota Motor.
    name = _name_words(company_name)
    if not name:
        return None
    joined = "".join(name)
    titles = [(_name_words(title), cik) for _ticker, title, cik in tickers]
    rules = (
        lambda t: "".join(t) == joined,  # same name, spacing and punctuation aside
        lambda t: t[: len(name)] == name,  # "JPMorgan" -> "JPMORGAN CHASE & CO"
        lambda t: _contains_words(t, name),  # "Lauder" -> "ESTEE LAUDER COMPANIES"
        lambda t: len(joined) >= 4 and "".join(t).startswith(joined),  # "Citi" -> "CITIGROUP"
        # "Tesla Motors" -> "Tesla, Inc.", but "Apple Bank" is not Apple.
        lambda t: name[-1] in _GENERIC_LAST_WORDS and name[:-1] == t,
    )
    for rule in rules:
        for title_words, cik in titles:
            if title_words and rule(title_words):
                return cik

    logger.warning(f"No CIK found for: {company_name}")
    return None


class Company(NamedTuple):
    cik: str
    title: str  # SEC's registered name
    ticker: str


def resolve_company(company_name: str, provided_ticker: str = "") -> Company:
    """The one issuer a request is about, or CompanyNotResolvedError.

    A supplied ticker decides the company, but only if the name could mean that
    company too: it resolves there by itself, or its words appear in that
    company's registered title. Everything else is refused, including a name SEC
    does not know, so typed text can never label another company's report.
    """
    try:
        tickers = _get_edgar_tickers()
    except Exception as e:
        raise CompanyLookupUnavailableError(
            "SEC's company list could not be read, so no company can be looked up right now."
        ) from e

    wanted = provided_ticker.strip().upper().replace(".", "-")
    if wanted:
        match = next((row for row in tickers if row[0].upper() == wanted), None)
        if match is None:
            raise CompanyNotResolvedError(f"'{wanted}' is not a ticker SEC lists.")
        ticker, title, cik = match
        words = _name_words(company_name)
        if get_company_cik(company_name) != cik and not (
            words and _contains_words(_name_words(title), words)
        ):
            raise CompanyNotResolvedError(
                f"Ticker '{wanted}' is {title}, which does not match '{company_name}'."
            )
        return Company(cik, title, ticker)

    found = get_company_cik(company_name)
    if not found:
        raise CompanyNotResolvedError(
            f"Could not resolve '{company_name}' to a known ticker or SEC CIK."
        )
    ticker, title, cik = next(row for row in tickers if row[2] == found)
    return Company(cik, title, ticker)


@lru_cache(maxsize=1)
def _get_edgar_tickers() -> tuple[tuple[str, str, str], ...]:
    """
    Fetch and cache SEC company_tickers.json once per process.

    Returns an immutable tuple of (ticker, title, cik_str) in the SEC's original
    order so the three-pass search in get_company_cik behaves identically. On a
    fetch error the exception propagates (and is NOT cached), so the next call
    retries — the caller downgrades it to a None CIK.
    """

    def _fetch():
        r = requests.get(
            "https://www.sec.gov/files/company_tickers.json",
            headers=_edgar_headers(),
            timeout=15,
        )
        r.raise_for_status()
        return r

    _throttle_edgar()
    resp = retry_with_backoff(_fetch)
    data = resp.json()
    return tuple((e["ticker"], e["title"], str(e["cik_str"])) for e in data.values())


def _clean_filing_text(raw: str) -> str:
    """
    Strip HTML/XBRL tags from SEC filings.
    10-K primary documents are usually .htm files with heavy markup.
    Without this, chunks fed to the LLM are unreadable.
    """
    # Drop the inline-XBRL header block whole. It is hidden metadata (contexts,
    # units, hidden facts), not filing text; stripping only its tags below kept
    # its contents, which filled up to 100% of the ingestion budget with tokens
    # like "us-gaap:CommonStockMember" (JPMorgan: 185 of 185 chunks).
    raw = re.sub(r"<ix:header\b.*?</ix:header>", " ", raw, flags=re.IGNORECASE | re.DOTALL)

    # Remove the remaining inline XBRL tags, keeping the text they wrap
    raw = re.sub(r"<ix:[^>]+>", "", raw, flags=re.IGNORECASE)
    raw = re.sub(r"</ix:[^>]+>", "", raw, flags=re.IGNORECASE)

    # Parse with BeautifulSoup to strip remaining HTML
    soup = BeautifulSoup(raw, "html.parser")

    # Remove script, style, and hidden elements
    for tag in soup(["script", "style", "head", "meta", "link"]):
        tag.decompose()

    text = soup.get_text(separator="\n")

    # Collapse excessive whitespace
    lines = [line.strip() for line in text.splitlines()]
    lines = [line for line in lines if len(line) > 20]  # drop junk short lines
    text = "\n".join(lines)

    return text


def _submission_pages(data: dict) -> Iterator[dict]:
    """The recent-submissions block first, then the older pages behind it.

    ``filings.recent`` holds only the newest 1000 submissions. A heavy filer
    (JPMorgan has filed ~26,000; its recent window reaches back barely a year)
    can push its own 10-K out of that block, at which point the report loses
    both its filing text and its data date with no error anywhere. The older
    pages are fetched lazily, so a company whose 10-K is in the recent window
    still costs exactly one request.
    """
    filings = data.get("filings", {})
    yield filings.get("recent", {})
    for page in filings.get("files", []):
        name = page.get("name", "")
        if not name:
            continue

        def _fetch(name: str = name):
            r = requests.get(
                f"https://data.sec.gov/submissions/{name}", headers=_edgar_headers(), timeout=15
            )
            r.raise_for_status()
            return r

        try:
            _throttle_edgar()
            yield dict(retry_with_backoff(_fetch).json())
        except Exception as e:
            logger.warning(f"Could not fetch older submissions page {name}: {e}")


class AnnualFiling(NamedTuple):
    form: str  # "10-K", or "10-K/A" for a changed one
    accession: str
    document: str
    filed: str
    year_end: str


def _annual_filings(data: dict) -> list[AnnualFiling]:
    """The newest 10-K last, after any changes to it (10-K/A), newest first. Empty if the
    company has no 10-K."""
    found: list[AnnualFiling] = []
    for page in _submission_pages(data):
        forms = page.get("form", [])
        for row in zip(
            forms,
            page.get("accessionNumber", []),
            page.get("primaryDocument", []),
            page.get("filingDate", []),
            page.get("reportDate") or [""] * len(forms),
        ):
            filing = AnnualFiling(*row)
            if filing.form == "10-K":
                return [f for f in found if f.year_end == filing.year_end] + [filing]
            if filing.form == "10-K/A":
                found.append(filing)
    return []


def _latest_10k(data: dict) -> Optional[tuple[str, str, str]]:
    """(accession, primary document, filing date) of the newest 10-K, or None."""
    filings = _annual_filings(data)
    return (filings[-1].accession, filings[-1].document, filings[-1].filed) if filings else None


def _fetch_submissions_json(cik: str) -> Optional[dict]:
    url = f"https://data.sec.gov/submissions/CIK{cik.zfill(10)}.json"

    def _fetch():
        r = requests.get(url, headers=_edgar_headers(), timeout=15)
        r.raise_for_status()
        return r

    try:
        _throttle_edgar()
        return dict(retry_with_backoff(_fetch).json())
    except Exception as e:
        logger.error(f"Failed to fetch submissions for CIK {cik}: {e}")
        return None


def get_latest_10k_html(cik: str) -> str:
    """The most recent 10-K from SEC EDGAR, as filed; empty if there is none."""
    data = _fetch_submissions_json(cik)
    if data is None:
        return ""

    latest = _latest_10k(data)
    if latest is not None:
        accnum, primary_doc, _ = latest

        acc_no_dash = accnum.replace("-", "")
        filing_url = (
            f"https://www.sec.gov/Archives/edgar/data/" f"{int(cik)}/{acc_no_dash}/{primary_doc}"
        )

        def _fetch_filing():
            r = requests.get(filing_url, headers=_edgar_headers(), timeout=30)
            r.raise_for_status()
            return r

        try:
            _throttle_edgar()
            resp = retry_with_backoff(_fetch_filing)
            raw = resp.text
        except Exception as e:
            logger.warning(f"Failed to download filing {filing_url}: {e}")
            return ""

        logger.info(f"10-K fetched for CIK {cik}: {len(raw):,} raw chars")
        return str(raw)

    logger.warning(f"No 10-K filing found for CIK {cik}")
    return ""
    return ""


NOT_AVAILABLE = "not available"
FIGURES = (
    "revenue",
    "revenue_growth_yoy",
    "net_income",
    "gross_margin",
    "eps",
    "total_assets",
    "debt_ratio",
    "r_and_d_spend",
)

# The figure "eps" is shown under the name of the label it came from, basic first.
EPS_NAMES = {"EarningsPerShareBasic": "basic EPS", "EarningsPerShareDiluted": "diluted EPS"}
# The filing's other one. Not shown: it only serves to find a mix-up in the report's text.
OTHER_EPS = "other_eps"

# Labels of the total line of an income statement.
_TOTAL_REVENUE = (
    "Revenues",
    "RevenuesNetOfInterestExpense",
    "RegulatedAndUnregulatedOperatingRevenue",
    "SalesRevenueNet",
)
# Labels of revenue from customer contracts: the total for a company that earns nothing else.
_CONTRACT_REVENUE = (
    "RevenueFromContractWithCustomerExcludingAssessedTax",
    "RevenueFromContractWithCustomerIncludingAssessedTax",
)
# A company that reports one of these earns more than its contract revenue.
_OTHER_REVENUE = (
    "RevenueNotFromContractWithCustomer",
    "InterestAndDividendIncomeOperating",
    "PremiumsEarnedNet",
    "OperatingLeaseLeaseIncome",
)


def _days(start: str, end: str) -> int:
    return (datetime.date.fromisoformat(end) - datetime.date.fromisoformat(start)).days


def _filing_facts(us_gaap: dict, accession: str, year_end: str) -> tuple[str, dict, dict]:
    """What one filing reports for its own fiscal year: (the day that year ended, the
    figures of that year, the figures of the year before).

    A concept with two different values for the same year is left out. The filing's date and
    the date on its figures can differ by a few days in a 52/53-week year.
    """
    found: dict[str, dict[str, set[float]]] = {}
    for concept, data in us_gaap.items():
        for unit in ("USD", "USD/shares"):
            for fact in data.get("units", {}).get(unit, []):
                start, end = fact.get("start"), fact.get("end")
                if fact.get("accn") != accession or fact.get("val") is None or not end:
                    continue
                # Balance-sheet figures are for one day and have no start.
                if start and not 350 <= _days(start, end) <= 380:
                    continue
                found.setdefault(end, {}).setdefault(concept, set()).add(float(fact["val"]))

    def single(end: str) -> dict[str, float]:
        return {c: next(iter(v)) for c, v in found.get(end, {}).items() if len(v) == 1}

    # Of the days near the year end, the one with most figures: a stray date has few.
    near = [end for end in found if year_end and abs(_days(year_end, end)) <= 7]
    if not near:
        return "", {}, {}
    current = max(near, key=lambda end: (len(found[end]), end))
    before = [end for end in found if 350 <= _days(end, current) <= 380]
    previous = max(before, key=lambda end: (len(found[end]), end), default="")
    return current, single(current), single(previous)


def _revenue_concept(facts: dict[str, float]) -> Optional[str]:
    """The label that holds total revenue, the total line of the income statement, or None.

    1. A total label wins over revenue from customer contracts, which is a part of it.
    2. Two total labels that disagree, or a total smaller than one of its parts: none.
    3. A total that is mostly a small step above contract revenue because it adds the profit of
       affiliates ("total revenues and other income", Chevron): none.
    4. A bank's total that is not its net interest income plus its other income: none.
    5. Without a total label, contract revenue counts only if the company reports no other
       kind of revenue, and only if its labels (with and without sales tax) agree.
    """
    totals = [c for c in _TOTAL_REVENUE if c in facts]
    contracts = [c for c in _CONTRACT_REVENUE if c in facts]
    candidates = totals or contracts
    if len({facts[c] for c in candidates}) != 1:
        return None
    revenue = facts[candidates[0]]
    if totals:
        parts = [facts[c] for c in (*contracts, "InterestIncomeExpenseNet") if c in facts]
        partial = revenue < max(parts, default=revenue)
        # A bank's total is its net interest income plus its other income. Some put the label
        # on a part (Zions) or on a "tax-equivalent" total from outside the statement (KeyCorp).
        interest, other = facts.get("InterestIncomeExpenseNet"), facts.get("NoninterestIncome")
        if other is not None:
            partial |= interest is None or abs(revenue - interest - other) > 0.001 * revenue
        gap = revenue - max((facts[c] for c in contracts), default=revenue)
        if 0 < gap < 0.05 * revenue and "RevenueNotFromContractWithCustomer" not in facts:
            partial |= facts.get("IncomeLossFromEquityMethodInvestments", 0) > gap / 2
    else:
        partial = any(facts.get(c) for c in _OTHER_REVENUE)
    return None if partial else candidates[0]


def get_financials_from_edgar(cik: str) -> dict[str, str]:
    """
    Key figures of the latest 10-K, from SEC EDGAR XBRL company facts.

    Every figure belongs to that one filing and its fiscal year, and a ratio uses figures of
    matching years. What the filing does not report under a known label is "not available":
    a wrong number is worse than a missing one. Empty if the filing has no figure at all.
    """
    data = _fetch_submissions_json(cik)
    filings = _annual_filings(data) if data else []
    if not filings:
        logger.warning(f"No 10-K for CIK {cik}: no figures")
        return {}

    url = f"https://data.sec.gov/api/xbrl/companyfacts/CIK{cik.zfill(10)}.json"

    def _fetch():
        r = requests.get(url, headers=_edgar_headers(), timeout=15)
        r.raise_for_status()
        return r

    try:
        _throttle_edgar()
        us_gaap = retry_with_backoff(_fetch).json().get("facts", {}).get("us-gaap", {})
    except Exception as e:
        logger.warning(f"EDGAR company facts fetch failed for CIK {cik}: {e}")
        return {}

    # A changed 10-K (10-K/A) counts only if it brings its own statements; most only add
    # a missing part. Its figures then replace all of the first filing's.
    for filing in filings:
        year_end, facts, before = _filing_facts(us_gaap, filing.accession, filing.year_end)
        if filing.form == "10-K" or "Assets" in facts:
            break

    result = dict.fromkeys(FIGURES, NOT_AVAILABLE)

    concept = _revenue_concept(facts)
    revenue = facts[concept] if concept else None
    if concept and revenue:
        result["revenue"] = _fmt_large(revenue)
        # Same label in both years: two labels are two different measures.
        previous = before.get(concept)
        if previous and previous > 0:
            growth = (revenue - previous) / previous * 100
            # Above 300% it is more likely a bad comparison than real growth.
            if abs(growth) <= 300:
                result["revenue_growth_yoy"] = f"{growth:.1f}%"

    net_income = facts.get("NetIncomeLoss")
    # More profit than revenue: one of the two is not what its label says.
    implausible = bool(net_income and revenue and net_income > revenue)
    if net_income and not implausible:
        result["net_income"] = _fmt_large(net_income)

    gross_profit = facts.get("GrossProfit")
    # Gross profit can be counted on a part of revenue (Dollar Tree: net sales only).
    costs = [facts[c] for c in ("CostOfRevenue", "CostOfGoodsAndServicesSold") if c in facts]
    if gross_profit and revenue and costs:
        gap = min(abs(revenue - cost - gross_profit) for cost in costs)
        implausible |= gap > 0.0005 * revenue
    if gross_profit and revenue and not implausible:
        margin = gross_profit / revenue * 100
        # Under 2% the label leaves out major costs (retailers); over 100% is impossible.
        if 2.0 <= margin <= 100.0:
            result["gross_margin"] = f"{margin:.1f}%"

    eps = [
        (name, f"{'-' if facts[concept] < 0 else ''}${abs(facts[concept]):.2f}")
        for concept, name in EPS_NAMES.items()
        if facts.get(concept)
    ]
    if eps:
        result["eps"] = eps[0][1]

    assets, liabilities = facts.get("Assets"), facts.get("Liabilities")
    if assets:
        result["total_assets"] = _fmt_large(assets)
        if liabilities:
            result["debt_ratio"] = f"{liabilities / assets * 100:.1f}%"

    research = facts.get("ResearchAndDevelopmentExpense")
    # Johnson & Johnson uses this label for a part, and the second one for the full expense.
    in_full = facts.get("ResearchAndDevelopmentExpenseExcludingAcquiredInProcessCost", research)
    if research and research == in_full:
        result["r_and_d_spend"] = _fmt_large(research)

    left_out = [key for key, value in result.items() if value == NOT_AVAILABLE]
    logger.info(f"CIK {cik}, {filing.accession}, year ended {year_end}: left out {left_out}")
    if len(left_out) == len(result):
        return {}
    if eps:
        result = {eps[0][0] if key == "eps" else key: value for key, value in result.items()}
    source = f"{filing.form} filed {filing.filed}"
    other = {OTHER_EPS: eps[1][1]} if len(eps) > 1 else {}
    return {"fiscal_year_end": year_end, "figures_from": source, **result, **other}


def _fmt_large(value: float) -> str:
    """Format large dollar amounts into readable strings."""
    # Scale on magnitude, not the signed value, so a net loss gets the same
    # T/B/M treatment as a profit instead of falling through every threshold
    # (all of them are false for a negative number) into an unscaled figure.
    sign = "-" if value < 0 else ""
    magnitude = abs(value)
    if magnitude >= 1_000_000_000_000:
        return f"{sign}${magnitude / 1_000_000_000_000:.2f}T"
    if magnitude >= 1_000_000_000:
        return f"{sign}${magnitude / 1_000_000_000:.2f}B"
    if magnitude >= 1_000_000:
        return f"{sign}${magnitude / 1_000_000:.2f}M"
    return f"{sign}${magnitude:,.0f}"


def get_latest_10k_date(cik: str) -> Optional[str]:
    """
    Returns the filing date of the most recent 10-K for a company.
    Used to stamp reports with the actual data date, not today's date.
    """
    data = _fetch_submissions_json(cik)
    if data is None:
        return None
    latest = _latest_10k(data)
    return latest[2] if latest else None  # e.g. "2024-07-30"


def changed_10k_since(cik: str, day: str) -> bool:
    """Whether a change to the latest 10-K was filed on that day or later."""
    filings = _annual_filings(_fetch_submissions_json(cik) or {})
    return any(filing.filed >= day for filing in filings[:-1])
