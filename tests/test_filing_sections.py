"""Items 1, 1A, 1C, 7 and 7A are stored in full. The headings are written as real filings
write them: letters split across tags, "Items 1 and 2", the item repeated on every page."""

from src.rag.sections import filing_sections

BODY = "This sentence stands for the body of the section. "


def _p(text):
    return f"<p>{text}</p>"


def _filing(*parts):
    """Contents page first, like every 10-K, then the parts."""
    toc = "".join(
        f"<tr><td>Item {n}.</td><td>{t}</td></tr>"
        for n, t in (("1", "Business"), ("1A", "Risk Factors"), ("7", "MD&A"), ("8", "Statements"))
    )
    return f"<html><body><table>{toc}</table>{''.join(parts)}</body></html>"


def _section(heading, word, n=80):
    return heading + "".join(_p(f"{word} {i}. {BODY}") for i in range(n))


def test_each_item_is_kept_whole_and_the_rest_is_left_out():
    raw = _filing(
        _section(_p("Item 1. Business"), "business"),
        _section(_p("Item 1A. Risk Factors"), "risk", 5000),
        _section(_p("Item 2. Properties"), "property"),
        _section(_p("Item 7. Management&#8217;s Discussion"), "discussion"),
        _section(_p("Item 8. Financial Statements"), "statement"),
    )
    s = filing_sections(raw)
    assert set(s) == {"1", "1A", "7"}
    assert "risk 0." in s["1A"] and "risk 4999." in s["1A"], "longer than the old 150,000 cap"
    assert "business 79." in s["1"] and "risk" not in s["1"]
    assert not any("property" in t or "statement 1" in t for t in s.values())


def test_unusual_headings():
    raw = _filing(
        _section(
            "<p><b>I</b><b>TEMS 1</b> and 2. <b>Bus</b><b>iness</b> and Properties</p>", "oil"
        ),
        _section("<p>Item 1<b>A</b>. Ri<b>sk Factors</b></p>", "risk"),
        _section("<p>Item 1&#160;C. C<b>ybersecurity</b></p>", "cyber"),
        _section("<div>PART II</div><p>I<b>TEM 7.</b> DISCUSSION</p>", "discussion"),
    )
    s = filing_sections(raw)
    assert "oil 79." in s["1"] and "risk 79." in s["1A"]
    assert "cyber 79." in s["1C"] and "discussion 79." in s["7"]
    assert "cyber" not in s["1"], "Item 1 C is not Item 1"


def test_a_heading_repeated_on_every_page_does_not_cut_the_section():
    page = _p("PART I") + _p("Item 1A")
    raw = _filing(
        _section(page + _p("Item 1A. Risk Factors"), "first"),
        _section(page, "second"),
        _section(_p("Item 2. Properties"), "property"),
    )
    s = filing_sections(raw)
    assert "first 0." in s["1A"] and "second 79." in s["1A"]


def test_mentions_of_an_item_inside_a_sentence_are_not_headings():
    see = "<p>Please see <a>Item 8. Financial Statements</a> for more. " + BODY + "</p>"
    raw = _filing(
        _section(_p("Item 7. Discussion"), "early") + see + _section("", "late"),
        _section(_p("Item 8. Statements"), "statement"),
    )
    assert "late 79." in filing_sections(raw)["7"]


def test_discussion_printed_elsewhere_is_found_by_its_page_title():
    title = _p("Management&#8217;s discussion and analysis")
    raw = _filing(
        _section(_p("Item 1. Business"), "business"),
        _p("Item 7. Management&#8217;s Discussion and Analysis")
        + _p("Appears on pages 46 to 160."),
        _section(_p("Item 8. Financial Statements"), "index"),
        _section(title, "page one"),
        _section(title, "page two"),
        _section(_p("Report of Independent Registered Public Accounting Firm"), "audit"),
    )
    s = filing_sections(raw)
    assert "page one 0." in s["7"] and "page two 79." in s["7"] and "audit" not in s["7"]


def test_a_filing_without_headings_gives_nothing():
    assert filing_sections("<html><body>" + _p(BODY) * 50 + "</body></html>") == {}


def test_sections_named_only_by_title():
    raw = _filing(
        _section(_p("Our Business"), "chips"),
        _section(_p("Management&#8217;s Discussion and Analysis"), "discussion"),
        _section(_p("Properties"), "property"),
        _section(_p("Risk Factors"), "risk"),
        _section(_p("Risk Factors"), "next page"),
        _section(_p("Cybersecurity"), "cyber"),
        _section(_p("Financial Statements and Supplementary Data"), "statement"),
    )
    s = filing_sections(raw)
    assert "chips 79." in s["1"] and "discussion 79." in s["7"] and "cyber 79." in s["1C"]
    assert "risk 0." in s["1A"] and "next page 79." in s["1A"]
    assert not any("property" in t or "statement 1" in t for t in s.values())
