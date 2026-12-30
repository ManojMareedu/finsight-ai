"""Web search with Tavily's free plan. What comes back is a stranger's text: the agents
put it into prompts as marked data only (see web_block in risk_agent)."""

import datetime
from urllib.parse import urlsplit

from src.utils.config import get_settings

MAX_TEXT_CHARS = 700
_cache: dict[tuple[str, str], list[dict]] = {}  # (UTC day, query) -> pages


def _is_web_link(url: str) -> bool:
    try:
        parts = urlsplit(url)
    except ValueError:
        return False
    return parts.scheme in ("http", "https") and bool(parts.hostname) and len(url) <= 500


def search(query: str) -> list[dict]:
    """Up to 3 pages of the past year as {title, url, text}. One credit, or none when the
    same words were searched today. Raises when the search fails or no credits are left."""
    day = datetime.datetime.now(datetime.timezone.utc).date().isoformat()
    if (day, query) not in _cache:
        from tavily import TavilyClient

        settings = get_settings()
        found = TavilyClient(api_key=settings.tavily_api_key).search(
            query=query,
            search_depth="basic",  # 1 credit; "advanced" costs 2
            max_results=3,
            time_range="year",
            timeout=settings.web_search_timeout_s,
        )
        for old in [key for key in _cache if key[0] != day]:
            del _cache[old]
        _cache[day, query] = [
            {
                "title": " ".join(str(page.get("title") or "").split())[:150],
                "url": str(page.get("url") or ""),
                "text": " ".join(str(page.get("content") or "").split())[:MAX_TEXT_CHARS],
            }
            for page in found.get("results", [])
            if _is_web_link(str(page.get("url") or ""))
        ]
    return _cache[day, query]
