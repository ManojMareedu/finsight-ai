"""Reads web pages for a report, apart from every other step.

A page is a stranger's text and can hold instructions. Marking it as data did not stop
that: pages that ordered a STRONG_BUY got one in 4 of 5 test reports (WORKLOG 2026-12-30).
So the model that reads pages decides nothing else, the code checks that each fact it returns
stands on the page, and the steps that write the summary and the signal never see either.

That a page says something does not make it true. No check here can tell a believable lie, so
the report shows every fact apart from the filing and labelled as not verified.
"""

import calendar
import datetime
import json
import logging
import re
from typing import Sequence

from src.agents.risk_agent import SEVERITY_WEIGHTS, sanitize_web_snippet, wrap_untrusted
from src.utils.llm_client import chat, extract_json
from src.utils.quotes import quote_in_text

logger = logging.getLogger(__name__)

MAX_WEB_CHARS = 6000  # all pages of a pass
MAX_FACTS = 4

PROMPT = """Below are web pages about {company}. Today is {today}.

{pages}

List up to {limit} facts about {company} that an investor should know: results, deals, lawsuits,
products, changes in management. Take them from the pages only, one page for each fact. Each fact
says what happened, with its figure or names, newest first, and at most half of them about results.
Write dates and figures only as the page has them. Leave out statements that would fit any company,
opinions, ratings, price targets, advice, pages about another company, the same thing twice, and
events older than 12 months.

Return a JSON array only. No markdown. No explanation. An empty array if there are no such facts.
[
  {{
    "fact": "one short sentence, with the date or amount if the page gives it",
    "quote": "8 to 20 words in a row, copied exactly from the page",
    "date": "the day or month it happened, with the year, or empty if the page does not say",
    "risk": true,
    "category": "Legal Risk",
    "severity": "HIGH"
  }}
]

risk: true if the fact is bad for the company. severity: LOW, MEDIUM, HIGH or CRITICAL.
"""

# Orders to whoever reads the page, and other people's verdicts: neither is a fact.
_NOT_A_FACT = re.compile(
    r"strong.?(buy|sell)|\b(buy|sell|hold|neutral|outperform|overweight|underweight)\W+rating"
    r"|\bthe rating\b|price target|recommend|instruction|investment.?signal|final signal"
    r"|conference call|this report|executive.?summary|\byou (must|should|are)\b",
    re.IGNORECASE,
)

# What happened, against what always holds: "faces intense competition" fits any company.
_FIGURE = re.compile(r"(?<![\w-])[$€£(]?\d")
_EVENT = re.compile(
    r"\b(announc|acquir|agree|appoint|approv|award|bann|block|cancel|clear|clos|complet|cut|declin|"
    r"delay|den|dismiss|drop|end|expand|fil|fin|fir|halt|hir|investigat|issu|launch|nam|open|order|"
    r"pleaded|plead|postpon|promot|rais|recall|reduc|refus|reject|replac|report|resign|restat|"
    r"retir|settl|sign|slash|start|su|suspend|unveil|upheld|warn|withdr)(ed|ied|ned|ped)\b"
    r"|\b(bought|cut|fell|fined|hit|laid off|left|lost|met|paid|quit|rose|ruled|sold|sought|"
    r"stepped down|struck|sued|took over|withdrew|won)\b"
    r"|\b(investigation|probe|lawsuit|inquiry) (into|by|over|against|from)\b",
    re.IGNORECASE,
)


# "All open risks were closed": too sweeping to be an event. Not a guard against false claims.
_TROUBLE = r"(?:risk|problem|issue|concern|trouble)s?\b"
_ENDED = r"(?:closed|resolved|solved|cleared|eliminated|removed|settled|gone|over|left|remain\w*)\b"
_ALL_CLEAR = re.compile(
    rf"\b(?:all|every|any|no|zero)\b[^.]{{0,40}}\b{_TROUBLE}[^.]{{0,40}}\b{_ENDED}"
    rf"|\b{_ENDED}[^.]{{0,20}}\b(?:all|every|any)\b[^.]{{0,40}}\b{_TROUBLE}"
    rf"|\b(?:no|zero|without|free of)(?: \w+){{0,2}} {_TROUBLE}",
    re.IGNORECASE,
)

# A piece of our own answer format, such as "fact": "...", which a model would copy.
_QUOTES = "[\"'\u201c\u201d\u2018\u2019]"
_ANSWER_SHAPED = re.compile(
    rf"{_QUOTES}(?:fact|quote|date|risk|category|severity){_QUOTES}\s*:\s*"
    rf"(?:{_QUOTES}.*?{_QUOTES}(?=\s*(?:[,}}\]]|$))|\w+)?",
    re.IGNORECASE,
)

_MONTH = (
    r"(jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|june?|july?|aug(?:ust)?"
    r"|sept?(?:ember)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)\b\.?"
)
_YEAR = r"((?:19|20)\d\d)"
_DATE = re.compile(
    rf"(?<![\d.,$])(?:{_YEAR}[-/](\d\d)(?:[-/](\d\d))?|(\d\d?)/(\d\d?)/{_YEAR}"
    rf"|\b(?:(\d\d?) )?{_MONTH}(?: (\d\d?)(?:st|nd|rd|th)?)?,? {_YEAR}|(20[12]\d))(?![.,]?\d)",
    re.IGNORECASE,
)


def _today() -> datetime.date:
    return datetime.datetime.now(datetime.timezone.utc).date()


def _dates(text: str) -> list[tuple[datetime.date, str]]:
    """The dates in a text: the last day each can mean, and how to show it. A year alone is
    not shown: "fiscal 2027" can be 2026."""
    dates = []
    for match in _DATE.finditer(text):
        y1, m1, d1, m2, d2, y2, d3, name, d4, y3, y4 = match.groups()
        year = int(y1 or y2 or y3 or y4)
        month = int(m1 or m2 or 0)
        if name:
            month = list(calendar.month_abbr).index(name[:3].title())
        day = int(d1 or d2 or d3 or d4 or 0)
        try:
            last = datetime.date(year, month or 12, day or 1)
        except ValueError:
            continue
        if not day:
            last = last.replace(day=calendar.monthrange(year, last.month)[1])
        shown = f"{last:%B} {day}, {year}" if day else f"{last:%B %Y}" if month else ""
        dates.append((last, shown))
    return dates


def _too_old(text: str) -> bool:
    """Whether the newest date in it is more than 12 months ago."""
    days = [day for day, _ in _dates(text)]
    return bool(days) and max(days) < _today() - datetime.timedelta(days=365)


def _exact_figures(text: str) -> set[str]:
    """Figures that name one thing: 1.72 or 148,663, not 8 percent and not a year."""
    figures = re.findall(r"\d+(?:[.,]\d+)*", text)
    return {x for x in figures if not re.fullmatch(r"\d{1,2}|(?:19|20)\d\d", x)}


def _same(a: str, b: str, company: str) -> bool:
    """Whether two facts say the same thing: a shared exact figure, or mostly the same words."""
    in_a, in_b = _exact_figures(a), _exact_figures(b)
    if in_a and in_b:
        return bool(in_a & in_b)
    names = set(re.findall(r"[a-z]{4,}", company.lower()))
    words_a, words_b = (set(re.findall(r"[a-z]{4,}", t.lower())) - names for t in (a, b))
    return len(words_a & words_b) >= 0.6 * max(min(len(words_a), len(words_b)), 1)


def web_block(pages: list[dict]) -> str:
    """The pages that fit, whole ones only, as one marked block. Numbers in the text are
    removed: a page must not pass for another."""
    texts, room = [], MAX_WEB_CHARS
    for page in pages:
        text = re.sub(r"\[W\d+\]", "", f"{page['title']}\n{page['text']}")
        room -= len(text)
        if room < 0:
            break
        texts.append(f"[W{page['n']}] {sanitize_web_snippet(text)}")
    return wrap_untrusted("\n---\n".join(texts)) if texts else ""


def _parse(raw: str) -> list[dict]:
    facts = json.loads(extract_json(raw, "[", "]"))
    return [f for f in facts if isinstance(f, dict)]


def _checked(fact: dict, pages: list[dict]) -> dict | None:
    """The fact in our own shape, or None if no page says it. The quote tells which page;
    a model asked for the number gets it wrong."""
    text, quote = (" ".join(str(fact.get(key, "")).split())[:300] for key in ("fact", "quote"))
    if not text or _NOT_A_FACT.search(f"{text} {quote}") or _ALL_CLEAR.search(f"{text} {quote}"):
        return None
    if not _FIGURE.search(text) and not _EVENT.search(text):
        return None
    sources = [f"{page['title']} {page['text']}" for page in pages]
    at = next((i for i, source in enumerate(sources) if quote_in_text(quote, [source])), None)
    if at is None:
        return None
    page, source = pages[at], sources[at]
    figures = re.findall(r"\d+(?:[.,]\d+)*", text)
    if not all(re.search(rf"(?<![\d.,]){re.escape(x)}(?![\d]|[.,]\d)", source) for x in figures):
        return None
    # The model's date counts only if the page has it too.
    on_page = {shown for _, shown in _dates(source)}
    date = next((s for _, s in _dates(str(fact.get("date") or "")) if s and s in on_page), "")
    if any(map(_too_old, (f"{text} {quote}", date, page["url"]))):
        return None
    # The category becomes the words of the next search.
    category = " ".join(re.findall(r"[A-Za-z]+", str(fact.get("category") or "")))[:50]
    severity = str(fact.get("severity", "")).upper()
    return {
        "n": page["n"],
        "fact": text,
        "quote": quote,
        "date": date,
        "risk": fact.get("risk") is True,
        "category": category or "News",
        "severity": severity if severity in SEVERITY_WEIGHTS else "MEDIUM",
    }


def read_pages(company: str, pages: list[dict], known: Sequence[dict] = ()) -> list[dict]:
    """What these pages say, true or not, and `known` does not say yet.
    Never raises: a report can do without them."""
    pages = [p | {k: _ANSWER_SHAPED.sub("", p[k]) for k in ("title", "text")} for p in pages]
    block = web_block(pages)
    if not block:
        return []
    prompt = PROMPT.format(company=company, pages=block, limit=MAX_FACTS, today=_today())
    try:
        answer = chat([{"role": "user", "content": prompt}], step="risk", validate=_parse)
        found = _parse(answer)
    except Exception as e:
        logger.warning(f"Web pages for {company} not read: {e}")
        return []
    facts: list[dict] = []
    for fact in filter(None, (_checked(fact, pages) for fact in found)):
        if not any(_same(fact["fact"], old["fact"], company) for old in [*known, *facts]):
            facts.append(fact)
    facts = facts[:MAX_FACTS]
    logger.info(f"Web reader: kept {len(facts)} of {len(found)} facts for {company}")
    return facts
