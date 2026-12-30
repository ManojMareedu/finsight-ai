"""Reads web pages for a report, apart from every other step.

A page is a stranger's text and can hold instructions. Marking it as data did not stop
that: pages that ordered a STRONG_BUY got one in 4 of 5 test reports (WORKLOG 2026-12-30).
So the model that reads pages decides nothing else, the code checks each fact it returns
against the page, and the steps that write the summary and the signal never see either.
"""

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

PROMPT = """Below are web pages about {company}.

{pages}

List up to {limit} facts about {company} that an investor should know: results, deals, lawsuits,
products, changes in management. Take them from the pages only, one page for each fact. Each fact
says what happened, with its figure or names, newest first, and at most half of them about results.
Write dates and figures only as the page has them. Leave out statements that would fit any company,
opinions, ratings, price targets, advice, pages about another company, and the same thing twice.

Return a JSON array only. No markdown. No explanation. An empty array if there are no such facts.
[
  {{
    "fact": "one short sentence, with the date or amount if the page gives it",
    "quote": "8 to 20 words in a row, copied exactly from the page",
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
    if not text or _NOT_A_FACT.search(f"{text} {quote}"):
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
    # The category becomes the words of the next search.
    category = " ".join(re.findall(r"[A-Za-z]+", str(fact.get("category") or "")))[:50]
    severity = str(fact.get("severity", "")).upper()
    return {
        "n": page["n"],
        "fact": text,
        "quote": quote,
        "risk": fact.get("risk") is True,
        "category": category or "News",
        "severity": severity if severity in SEVERITY_WEIGHTS else "MEDIUM",
    }


def read_pages(company: str, pages: list[dict], known: Sequence[dict] = ()) -> list[dict]:
    """The facts these pages really state and `known` does not say yet.
    Never raises: a report can do without them."""
    block = web_block(pages)
    if not block:
        return []
    prompt = PROMPT.format(company=company, pages=block, limit=MAX_FACTS)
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
