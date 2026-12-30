"""Web search with Tavily's free plan. What comes back is a stranger's text: the agents
read it in a call of its own (src/agents/web_reader.py)."""

import datetime
import re
from urllib.parse import urlsplit

from src.utils import data_fetchers
from src.utils.config import get_settings

MAX_PAGES = 3
MAX_TEXT_CHARS = 700

# Newsrooms with editors. No paid press release services: anyone can buy a text there.
NEWS_SITES = (
    *("reuters.com", "apnews.com", "bloomberg.com", "cnbc.com", "wsj.com", "ft.com", "bbc.com"),
    *("nytimes.com", "washingtonpost.com", "cnn.com", "npr.org", "axios.com", "politico.com"),
    *("theguardian.com", "usatoday.com", "latimes.com", "cbsnews.com", "nbcnews.com"),
    *("abcnews.go.com", "fortune.com", "marketwatch.com", "economist.com", "finance.yahoo.com"),
)
OFFICIAL_SITES = (
    *("sec.gov", "justice.gov", "ftc.gov", "fda.gov", "nhtsa.gov", "faa.gov", "epa.gov"),
    *("osha.gov", "cpsc.gov", "consumerfinance.gov"),
)

# News sites also carry stock tips, essays and law firms looking for clients.
_NOT_NEWS = re.compile(
    r"\bswot\b|should you (buy|sell)|stocks? to (buy|watch|sell)|\bbuy,? (sell )?or (sell|hold)\b"
    r"|price target|how to play|bargain|fair value|(under|over)valu(ed|ation)"
    r"|bull case|investment (story|narrative)|betting on|stock price, news"
    r"|simply wall st|motley fool|zacks|gurufocus|insider monkey|tipranks|seeking alpha"
    r"|lead plaintiff|notifies investors"
    r"|shareholder alert|securities investigation|investors who lost",
    re.IGNORECASE,
)
_cache: dict[tuple[str, str], list[dict]] = {}  # (UTC day, query) -> pages


def own_sites(company: str) -> list[str]:
    """Where the company's own site most likely is, from its name at the SEC. The first
    word alone counts only if it means no other company there: delta.com could be the
    airline or the clothes maker."""
    words = data_fetchers._name_words(company)
    names = {"".join(words), "-".join(words)}
    if (
        words
        and len(
            {
                cik
                for _, title, cik in data_fetchers._get_edgar_tickers()
                if _first(title) == words[0]
            }
        )
        == 1
    ):
        names.add(words[0])
    return sorted(f"{name}.com" for name in names if len(name) > 2)


def _first(title: str) -> str:
    return next(iter(data_fetchers._name_words(title)), "")


def _clean_link(url: str, sites: list[str]) -> str:
    """The link without a user name in it, or "" if it is not on one of these sites."""
    try:
        parts = urlsplit(url)
        host = (parts.hostname or "").lower()
    except ValueError:
        return ""
    known = host.endswith(".gov") or any(host == s or host.endswith("." + s) for s in sites)
    if parts.scheme not in ("http", "https") or not known or len(url) > 500:
        return ""
    return parts._replace(netloc=host).geturl()


def _is_news_about(company: str, text: str) -> bool:
    name = _first(company)
    named = any(word.startswith(name) for word in data_fetchers._name_words(text))
    return named and not _NOT_NEWS.search(text)


def search(query: str, company: str) -> list[dict]:
    """Up to 3 pages of the past year as {title, url, text}, from news sites, US government
    sites and the company's own. One credit, or none when the
    same words were searched today. Raises when the search fails or no credits are left."""
    day = datetime.datetime.now(datetime.timezone.utc).date().isoformat()
    if (day, query) not in _cache:
        from tavily import TavilyClient

        settings = get_settings()
        sites = [*NEWS_SITES, *OFFICIAL_SITES, *own_sites(company)]
        found = TavilyClient(api_key=settings.tavily_api_key).search(
            query=query,
            search_depth="basic",  # 1 credit; "advanced" costs 2
            max_results=10,  # same price; some are dropped below
            include_domains=sites,
            time_range="year",
            timeout=settings.web_search_timeout_s,
        )
        for old in [key for key in _cache if key[0] != day]:
            del _cache[old]
        pages = [
            {
                "title": " ".join(str(page.get("title") or "").split())[:150],
                "url": _clean_link(str(page.get("url") or ""), sites),
                "text": " ".join(str(page.get("content") or "").split())[:MAX_TEXT_CHARS],
            }
            for page in found.get("results", [])
        ]
        _cache[day, query] = [
            p for p in pages if p["url"] and _is_news_about(company, f"{p['title']} {p['text']}")
        ][:MAX_PAGES]
    return _cache[day, query]
