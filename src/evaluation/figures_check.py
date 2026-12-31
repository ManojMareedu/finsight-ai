"""Check the app's key figures against the statements printed in the 10-K itself.

    python -m src.evaluation.figures_check          # SEC data only, no model requests

The app reads SEC's data feed (XBRL company facts). This reads the tables a person sees in
the filing's own document, by the words of their rows, and never looks at the XBRL tags in it.
"""

import argparse
import concurrent.futures
import json
import logging
import os
import re
import subprocess
import sys
import threading
from types import ModuleType, SimpleNamespace
from typing import Any, NamedTuple, Optional

import lxml.html
import requests
from lxml import etree

import src.utils.data_fetchers as df
from src.evaluation.report_eval import _parse_display

HERE = os.path.dirname(__file__)
COMPANIES_PATH = os.path.join(HERE, "figures_companies.json")
# Figures the reader below could not find, read in the filing by eye.
BY_EYE_PATH = os.path.join(HERE, "figures_read_by_eye.json")
CACHE_DIR = os.path.join("data", "eval_cache", "figures")
_one_at_a_time = threading.Lock()
REQUEST_INTERVAL_S = 0.25  # 4 a second; SEC allows 10

_NUMBER = re.compile(r"^\(?-?\$?\(?\s*(\d[\d,]*(?:\.\d+)?|\.\d+)\s*\)?%?$")
_SCALE = re.compile(r"\b(thousands|millions)\b|\$(000)", re.I)
_NOT_COST = r"\b(?!.*(cost|expense))"
_PROFIT = r"(net (income|earnings|\(?loss\)?)|profit)"

# Total revenue as the income statement prints it, best name first; the first hit counts.
_REVENUE = (
    rf"^total (net )?(operating )?(revenues?|sales)(?! and other income){_NOT_COST}"
    r"|^(total )?revenues?,? net of interest expense|^total net (sales and )?revenues?"
    r"|^total sales and revenues?",
    r"^(consolidated )?(net )?(operating )?(sales|revenues?)( and revenues?)?" + _NOT_COST,
)
_GROSS = (r"^(total )?gross (profit|margin)",)
_COSTS = (
    r"^total costs? of (goods|products|sales|revenues?|merchandise)",
    r"^costs? of (goods|products|sales|revenues?|merchandise)",
)
_RESEARCH = (r"research(,| and) (and )?(development|engineering)",)
_ASSETS, _LIABILITIES = (r"^total assets",), (r"^total liabilities(?! and)",)

_INCOME = (r"net (income|earnings|\(?loss)|^profit", r"basic", r"diluted") + (
    r"income tax|taxes on (income|earnings)",
    r"revenue|sales",
    r"expense|cost",
)
_BALANCE = (r"^total assets", r"^total liabilities", r"receivable", r"retained|accumul", r"cash")
# Headings are matched without their spaces: some filings break words ("STATE MENTS").
_INCOME_HEADING = (
    r"consolidated(statements?|results)of(\w{0,12})?(income|operations|earnings|\(?loss)"
    r"|consolidated(income|earnings)statement|statements?ofconsolidated(income|earnings|operations)"
)
_BALANCE_HEADING = (
    r"consolidated(balancesheet|statements?offinancial(position|condition))"
    r"|statements?ofconsolidatedfinancialposition"
)
_NOT_IT = r"parentcompany|condensed|quarter|jointventure|proforma|guarantor|comprehensive|segment"


class Table(NamedTuple):
    rows: list[tuple[str, list[float]]]  # label, numbers with the filing's own year first
    scale: float
    above: str  # the words just above it and in its first rows


def _table(element: Any, before: str) -> Table:
    rows, years, top = [], [], ""
    for n, tr in enumerate(element.iter("tr")):
        label, numbers = "", list[float]()
        for cell in tr.iter("td", "th"):
            text = " ".join(cell.text_content().replace("\xa0", " ").split())
            if n < 8:
                years += [int(y) for y in re.findall(r"\b20[0-4]\d\b", text)]
                top += text + " " if n < 4 else ""
            match = _NUMBER.match(text)
            if text == "%" and numbers:
                numbers.pop()  # a share of revenue beside the amount
            elif match and label and not text.endswith("%"):
                value = float(match.group(1).replace(",", ""))
                numbers.append(-value if "(" in text or "-" in text else value)
            elif not label and re.search("[A-Za-z]", text):
                label = text
        if label:
            rows.append((label, numbers))
    if len(years) > 1 and years[0] < years[1]:  # some print the oldest year first
        count = len(set(years))
        rows = [(label, v[:count][::-1] + v[count:]) for label, v in rows]
    # "In millions, except shares in thousands": the first word is the one for the money.
    unit = _SCALE.search(top) or _SCALE.search(before[-150:])
    scale = 0.0 if not unit else 1e6 if unit.group().lower() == "millions" else 1e3
    return Table(rows, scale, before[-300:] + " " + top)


def _tables(html: str) -> list[Table]:
    found: list[Table] = []
    before, inside = "", None
    root = lxml.html.fromstring(html.encode("utf-8"))
    for event, element in etree.iterwalk(root, events=("start", "end")):
        if not isinstance(element.tag, str):
            continue
        if event == "start" and inside is None:
            if element.tag == "table":
                inside = element
                found.append(_table(element, before))
                before = ""
            else:
                before = (before + " " + (element.text or ""))[-700:]
        elif event == "end":
            if element is inside:
                inside = None
            if inside is None:
                before = (before + " " + (element.tail or ""))[-700:]
    # A table that does not say its unit has the one most tables of the filing use.
    units = [table.scale for table in found if table.scale]
    usual = max(set(units), key=units.count, default=1e6)
    return [t._replace(scale=t.scale or usual) for t in found if len(t.rows) >= 8]


def _best(tables: list[Table], words: tuple[str, ...], heading: str) -> list[Table]:
    """The tables most like that statement, best first: its heading and its usual rows."""

    def score(table: Table) -> int:
        labels = [label.lower() for label, numbers in table.rows if numbers]
        above = "".join(table.above.lower().split())
        return (
            2 * sum(any(re.search(word, label) for label in labels) for word in words)
            + 5 * bool(re.search(heading, above))
            - 5 * bool(re.search(_NOT_IT, above))
        )

    return sorted(tables, key=score, reverse=True)[:2] or [Table([], 1e6, "")]


def _row(tables: list[Table], patterns: tuple[str, ...]) -> Optional[list[float]]:
    for table in tables:
        for pattern in patterns:
            for label, numbers in table.rows:
                if numbers and re.search(pattern, label, re.I):
                    return numbers
    return None


def _per_share(table: Table) -> dict[str, list[float]]:
    """Earnings per share, basic and diluted apart: the numbers under or beside those words,
    not the share counts. A row that does not say which kind it is counts for neither."""
    out: dict[str, list[float]] = {name: [] for name in df.EPS_NAMES.values()}
    since, kinds = 99, list[str]()
    for label, numbers in table.rows:
        named = [
            k
            for k, word in (("basic EPS", "basic"), ("diluted EPS", "dilut"))
            if re.search(word, label, re.I)
        ]
        heading = named or re.search(r"per[ -](common |ordinary )?share", label, re.I)
        since, kinds = (0, named) if heading else (since + 1, kinds)
        if since <= 8 and numbers and abs(numbers[0]) < 200:
            for kind in kinds:
                out[kind].append(numbers[0])
    return out


def _research_in_notes(tables: list[Table], html: str) -> list[float]:
    """Research spending is often only in the notes, in a table or in a sentence."""
    out = []
    for table in tables:
        for label, numbers in table.rows:
            if numbers and re.search(_RESEARCH[0], label, re.I):
                out += [abs(numbers[0]) * table.scale]
    text = " ".join(re.sub(r"<[^>]+>", " ", html).replace("&#160;", " ").split())
    for hit in re.finditer(r"research and development|R&amp;D", text, re.I):
        near = text[max(hit.start() - 300, 0) : hit.end() + 300]
        for number, unit in re.findall(r"\$\s*([\d,.]*\d)\s*(million|billion)", near):
            out.append(float(number.replace(",", "")) * (1e6 if unit == "million" else 1e9))
    return out


def printed(html: str) -> dict[str, list[float]]:
    """The key figures as the statements print them. Net income and earnings per share have
    several true lines (with and without minorities): all are given."""
    tables = _tables(html)
    income = _best(tables, _INCOME, _INCOME_HEADING)[:1]
    balance = _best(tables, _BALANCE, _BALANCE_HEADING)
    scale = income[0].scale
    out: dict[str, list[float]] = {}

    revenue = _row(income, _REVENUE)
    if revenue:
        out["revenue"] = [revenue[0] * scale]
        if len(revenue) > 1 and revenue[1]:
            out["revenue_growth_yoy"] = [(revenue[0] / revenue[1] - 1) * 100]
        gross, costs = _row(income, _GROSS), _row(income, _COSTS)
        if gross:
            out["gross_margin"] = [gross[0] / revenue[0] * 100]
        elif costs:
            out["gross_margin"] = [(1 - abs(costs[0]) / revenue[0]) * 100]
    out["net_income"] = [
        numbers[0] * scale
        for label, numbers in income[0].rows
        if numbers
        and re.search(rf"^(consolidated )?{_PROFIT}", label, re.I)
        and not re.search(r"noncontrolling|per (common )?share|before|continuing", label, re.I)
    ]
    out |= _per_share(income[0])
    research = _row(income, _RESEARCH)
    out["r_and_d_spend"] = (
        [abs(research[0]) * scale] if research else _research_in_notes(tables, html)
    )
    assets, liabilities = _row(balance, _ASSETS), _row(balance, _LIABILITIES)
    if assets:
        out["total_assets"] = [assets[0] * balance[0].scale]
        if liabilities:
            out["debt_ratio"] = [liabilities[0] / assets[0] * 100]
    return out


def _shown(metrics: dict[str, str], figure: str) -> tuple[str, Optional[str]]:
    """The name and value the app shows. Earnings per share go by the name of their kind."""
    names = (*df.EPS_NAMES.values(), figure) if figure == "eps" else (figure,)
    name = next((n for n in names if n in metrics), figure)
    return name, metrics.get(name)


def _judge(metrics: dict[str, str], on_paper: dict[str, list[float]]) -> dict[str, dict]:
    out = {}
    for figure in df.FIGURES:
        name, value = _shown(metrics, figure)
        paper = on_paper.get(name)
        if name == "eps":  # code from before the names: either kind may be meant
            paper = [n for kind in df.EPS_NAMES.values() for n in on_paper.get(kind, [])]
        slack = 0.0 if figure == "eps" else 1e-3
        out[figure] = {"name": name, "shown": value, "verdict": verdict(value, paper, slack)}
    return out


def verdict(shown: Optional[str], on_paper: Optional[list[float]], slack: float = 1e-3) -> str:
    if shown in (None, df.NOT_AVAILABLE):
        return "left out"
    if not on_paper:
        return "not in the statements"
    value, half_step = _parse_display(str(shown).replace("$-", "-$")) or (float("nan"), 0.0)
    # Statements in millions are rounded too, so allow a little more than the display. Earnings
    # per share are printed to the cent: no slack, or diluted could pass for basic.
    close = any(abs(value - paper) <= half_step + abs(paper) * slack + 1e-9 for paper in on_paper)
    return "correct" if close else "WRONG"


def _get(path: str, url: str) -> str:
    if not os.path.exists(path):
        with _one_at_a_time:  # the starts of the requests; the downloads overlap
            df._throttle_edgar()
        response = requests.get(url, headers=df._edgar_headers(), timeout=120)
        response.raise_for_status()
        with open(path, "w", encoding="utf-8") as f:
            f.write(response.text)
    with open(path, encoding="utf-8") as f:
        return f.read()


def _document(path: str, cik: str, filing: df.AnnualFiling) -> str:
    """The filing's document with the statements: the 10-K, or the annual report filed with
    it when the 10-K only points there. That is the largest one."""
    base = f"https://www.sec.gov/Archives/edgar/data/{int(cik)}/{filing.accession.replace('-', '')}"
    listing = json.loads(_get(path + ".list.json", f"{base}/index.json"))["directory"]["item"]
    documents = [
        (int(item["size"] or 0), item["name"])
        for item in listing
        if re.search(r"\.html?$", item["name"]) and not re.match(r"R\d+\.htm", item["name"])
    ]
    main = next((d for d in documents if d[1] == filing.document), (0, filing.document))
    largest = max(documents, default=main)
    # Only when it is much larger: other exhibits can be long too.
    name = largest[1] if largest[0] > 2 * main[0] else filing.document
    return _get(path + ".htm", f"{base}/{name}")


def _download_one(ticker: str) -> Optional[str]:
    """The CIK of a company with a 10-K, its files saved in CACHE_DIR."""
    cik = df.get_company_cik(ticker)
    if not cik:
        print(f"{ticker}: SEC does not list it")
        return None
    path, name = os.path.join(CACHE_DIR, ticker), f"CIK{cik.zfill(10)}.json"
    data = json.loads(_get(path + ".submissions.json", f"https://data.sec.gov/submissions/{name}"))
    filings = df._annual_filings(data)
    if not filings:
        print(f"{ticker}: no 10-K under its SEC number {cik}")
        return None
    _get(path + ".facts.json", f"https://data.sec.gov/api/xbrl/companyfacts/{name}")
    _document(path, cik, filings[-1])
    return cik


def _download(tickers: list[str]) -> dict[str, str]:
    os.makedirs(CACHE_DIR, exist_ok=True)
    df._EDGAR_MIN_INTERVAL = REQUEST_INTERVAL_S
    df._get_edgar_tickers()
    with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
        ciks = list(pool.map(_download_one, tickers))
    return {ticker: cik for ticker, cik in zip(tickers, ciks) if cik}


def _app_figures(module: Any, ticker: str, cik: str) -> dict[str, str]:
    """What the app shows, from the downloaded files."""
    path = os.path.join(CACHE_DIR, ticker)

    def get(url: str, **_: Any) -> Any:
        kind = "submissions" if "/submissions/" in url else "facts"
        with open(f"{path}.{kind}.json", encoding="utf-8") as f:
            payload = json.load(f)
        return SimpleNamespace(raise_for_status=lambda: None, json=lambda: payload)

    module.requests = SimpleNamespace(get=get, exceptions=requests.exceptions)
    module._throttle_edgar = lambda: None
    return dict(module.get_financials_from_edgar(cik))


def _module_at(commit: str) -> Any:
    source = subprocess.run(
        ["git", "show", f"{commit}:src/utils/data_fetchers.py"],
        capture_output=True,
        text=True,
        check=True,
    ).stdout
    module = ModuleType("data_fetchers_before")
    exec(source, module.__dict__)
    return module


def _check(job: tuple[str, str, Optional[str]]) -> dict[str, Any]:
    ticker, cik, before = job
    logging.disable(logging.INFO)
    with open(os.path.join(CACHE_DIR, ticker + ".htm"), encoding="utf-8") as f:
        html = f.read()
    on_paper = printed(html)
    by_eye: dict[str, float] = _read_json(BY_EYE_PATH).get(ticker, {})
    on_paper.update({name: [value] for name, value in by_eye.items() if name != "words"})
    now = _app_figures(df, ticker, cik)
    result: dict[str, Any] = {
        "ticker": ticker,
        "fiscal_year_end": now.get("fiscal_year_end"),
        "figures_from": now.get("figures_from"),
        "now": _judge(now, on_paper),
        "in_the_filing": on_paper,
        "read_by_eye": sorted(by_eye),
    }
    if before:
        old = _app_figures(_module_at(before), ticker, cik)
        result["before"] = _judge(old, on_paper)
    return result


def _read_json(path: str) -> dict:
    with open(path, encoding="utf-8") as f:
        return dict(json.load(f))


VERDICTS = ("correct", "WRONG", "left out", "not in the statements")


def summary(results: list[dict], when: str) -> str:
    lines = ["| Figure | Correct | Wrong | Left out | Not checked |", "|---|---|---|---|---|"]
    totals = dict.fromkeys(VERDICTS, 0)
    for figure in df.FIGURES:
        found = [r[when][figure]["verdict"] for r in results]
        counts = {v: found.count(v) for v in VERDICTS}
        totals = {v: totals[v] + counts[v] for v in VERDICTS}
        lines.append(f"| {figure} | " + " | ".join(str(counts[v]) for v in VERDICTS) + " |")
    lines.append("| **All** | " + " | ".join(f"**{totals[v]}**" for v in VERDICTS) + " |")
    return "\n".join(lines)


def main() -> int:
    parser = argparse.ArgumentParser(description=(__doc__ or "").split("\n")[0])
    parser.add_argument("--list", default="first", help="which list of companies")
    parser.add_argument("--before", help="also check the code at this commit")
    parser.add_argument("--out", help="write every figure to this JSON file")
    args = parser.parse_args()

    groups = _read_json(COMPANIES_PATH)[args.list]
    ciks = _download([ticker for group in groups.values() for ticker in group])
    jobs = [(ticker, cik, args.before) for ticker, cik in ciks.items()]
    with concurrent.futures.ProcessPoolExecutor(max_workers=4) as pool:
        results = list(pool.map(_check, jobs))

    for when in ("before", "now") if args.before else ("now",):
        print(f"\n{when}: {len(results)} companies\n{summary(results, when)}")
        for r in results:
            for figure, got in r[when].items():
                if got["verdict"] in ("WRONG", "not in the statements"):
                    paper = r["in_the_filing"].get(got["name"])
                    print(
                        f"  {got['verdict']}: {r['ticker']} {got['name']} {got['shown']}, {paper}"
                    )
    print("\nleft out now:")
    for r in results:
        left_out = [f for f, got in r["now"].items() if got["verdict"] == "left out"]
        print(f"  {r['ticker']} ({r['fiscal_year_end']}): {', '.join(left_out) or 'none'}")
    if args.out:
        with open(args.out, "w", encoding="utf-8") as f:
            json.dump(results, f, indent=1)
    bad = [r for r in results for got in r["now"].values() if got["verdict"] not in VERDICTS[::2]]
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
