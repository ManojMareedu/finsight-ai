"""The parts of a 10-K worth searching, each in full."""

import re
from typing import Callable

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
# Some filings name the parts by title only. A title is a whole block, never a sentence.
_TITLES = {
    "1": r"(?:our\s+)?business",
    "1A": r"risk\s+factors",
    "1C": r"cybersecurity",
    "7": r"management.s\s+discussion\s+and\s+analysis[^\x02]{0,90}?",
    "7A": r"quantitative\s+and\s+qualitative\s+disclosures?\s+about\s+(?:market\s+)?risk",
    "": r"properties|legal\s+proceedings|controls\s+and\s+procedures"
    r"|financial\s+statements\s+and\s+[^\x02]{0,40}?"
    r"|(?:management.s\s+report\s+on\s+internal|report\s+of\s+independent)[^\x02]{0,90}?",
}
_TITLE = {
    item: re.compile(rf"{_START}\s*(?:{words})\s*(?={_START}|$)", re.I)
    for item, words in _TITLES.items()
}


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


def _longest(
    text: str, marks: list[tuple[int, str]], item: str, ends: Callable[[str], bool]
) -> str:
    runs = (
        (start, next((p for p, other in marks[n:] if ends(other)), len(text)))
        for n, (start, name) in enumerate(marks)
        if name == item
    )
    return max((_readable(text[a:b]) for a, b in runs), key=len, default="")


def filing_sections(raw: str) -> dict[str, str]:
    """Item number -> its full text. Items that are missing or only point elsewhere
    are left out; an empty result means the headings could not be read."""
    text = _marked_text(raw)
    heads = [(m.start(), m[1] + (m[2] or "").upper()) for m in _HEADING.finditer(text)]
    titles = sorted((m.start(), item) for item, t in _TITLE.items() for m in t.finditer(text))
    found: dict[str, str] = {}
    for item in ITEMS:
        # An item runs to the next heading of a later item, so page headers that repeat it
        # do not cut it; a title runs to the next different title. The contents table names
        # each part too: the longest run is the section.
        numbered = _longest(text, heads, item, lambda other: _order(other) > _order(item))
        body = numbered if len(numbered) >= MIN_CHARS else ""
        body = body or _longest(text, titles, item, lambda other: other != item)
        if len(body) >= MIN_CHARS:
            found[item] = body
    return found
