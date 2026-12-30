"""The parts of a 10-K worth searching, each in full."""

import re

from bs4 import BeautifulSoup

# Business, Risk Factors, Cybersecurity, Management's Discussion, Market Risk.
ITEMS = ("1", "1A", "1C", "7", "7A")
# Shorter than this, an item is a line in the contents table or a pointer elsewhere.
MIN_CHARS = 1000

_BLOCKS = ["p", "div", "tr", "li", "table", "h1", "h2", "h3", "h4", "h5", "h6"]
_START = "\x02"  # marks where a block begins, so that a mention mid-sentence is no heading
# Filings split words across tags ("I" + "TEM 7", "Item 1" + "A"), hence the \s* everywhere.
_HEADING = re.compile(
    rf"{_START}[\s{_START}]*(?:part\s+i{{1,3}}v?\W{{0,5}})?"
    r"i\s*t\s*e\s*m\s*s?\s*(\d{1,2})(?:\s*([abc])(?![a-z]))?(?!\d)",
    re.I,
)
_MDA_TITLE = re.compile(
    rf"{_START}\s*management.s\s+discussion\s+and\s+analysis\s*(?={_START})", re.I
)
_AFTER_MDA = re.compile(
    rf"{_START}\s*(?:management.s\s+report\s+on\s+internal|report\s+of\s+independent"
    r"|consolidated\s+(?:statements?|balance\s+sheets?)\s+of)",
    re.I,
)


def _marked_text(raw: str) -> str:
    # The inline-XBRL header is hidden metadata, not filing text.
    raw = re.sub(r"<ix:header\b.*?</ix:header>", " ", raw, flags=re.I | re.S)
    raw = re.sub(r"</?ix:[^>]+>", "", raw, flags=re.I)
    soup = BeautifulSoup(raw, "html.parser")
    for tag in soup(["script", "style", "head", "meta", "link"]):
        tag.decompose()
    for tag in soup.find_all(_BLOCKS):
        tag.insert(0, _START)
    return soup.get_text(separator="\n")


def _readable(text: str) -> str:
    """Same rule as the filing cleaner: lines of 20 characters or fewer are page
    numbers and table cells."""
    lines = (line.strip() for line in text.replace(_START, "").splitlines())
    return "\n".join(line for line in lines if len(line) > 20)


def _order(item: str) -> tuple[int, str]:
    return int(re.sub(r"\D", "", item)), re.sub(r"\d", "", item)


def filing_sections(raw: str) -> dict[str, str]:
    """Item number -> its full text. Items that are missing or only point elsewhere
    are left out; an empty result means the headings could not be read."""
    text = _marked_text(raw)
    heads = [(m.start(), m[1] + (m[2] or "").upper()) for m in _HEADING.finditer(text)]
    found: dict[str, str] = {}
    for item in ITEMS:
        # An item runs to the next heading of a later item, so page headers that repeat it
        # do not cut it. The contents table names it too: the longest run is the section.
        runs = [
            (start, next((p for p, other in heads[n:] if _order(other) > _order(item)), len(text)))
            for n, (start, name) in enumerate(heads)
            if name == item
        ]
        body = max((_readable(text[a:b]) for a, b in runs), key=len, default="")
        if len(body) >= MIN_CHARS:
            found[item] = body
    if "7" not in found:
        # Some annual reports print it after the numbered items, titled on each page.
        titles = [m.start() for m in _MDA_TITLE.finditer(text)]
        if titles:
            after = _AFTER_MDA.search(text, titles[-1])
            body = _readable(text[titles[0] : after.start() if after else len(text)])
            if len(body) >= MIN_CHARS:
                found["7"] = body
    return found
