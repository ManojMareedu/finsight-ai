"""Every figure must come from the newest 10-K and its fiscal year, or be "not available"."""

import json
from pathlib import Path

import pytest

import src.agents.synthesis_agent as synthesis
import src.utils.data_fetchers as df
from src.evaluation import figures_check
from src.utils import report_store

NA = "not available"
NEW, OLD = "0000000001-26-000009", "0000000001-18-000001"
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


def _filing(accession=NEW, year_end="2026-10-25", filed="2026-12-03", form="10-K"):
    return {"form": form, "accn": accession, "year_end": year_end, "filed": filed}


def _year(val, end, accession=NEW, start=None, unit="USD"):
    start = start or f"{int(end[:4]) - 1}{end[4:]}"
    return unit, {"start": start, "end": end, "val": val, "accn": accession, "form": "10-K"}


def _day(val, end, accession=NEW):
    return "USD", {"end": end, "val": val, "accn": accession, "form": "10-K"}


def _figures(monkeypatch, filings, facts):
    concepts: dict = {}
    for concept, entries in facts.items():
        units: dict = {}
        for unit, entry in entries:
            units.setdefault(unit, []).append({"filed": "2026-12-03", **entry})
        concepts[concept] = {"units": units}
    submissions = {
        "filings": {
            "recent": {
                "form": [f["form"] for f in filings],
                "accessionNumber": [f["accn"] for f in filings],
                "filingDate": [f["filed"] for f in filings],
                "reportDate": [f["year_end"] for f in filings],
                "primaryDocument": ["x.htm" for _ in filings],
            }
        }
    }

    class _Resp:
        def __init__(self, payload):
            self.payload = payload

        def raise_for_status(self):
            pass

        def json(self):
            return self.payload

    monkeypatch.setattr(df, "_throttle_edgar", lambda: None)
    monkeypatch.setattr(
        df.requests,
        "get",
        lambda url, **kw: _Resp(
            submissions if "/submissions/" in url else {"facts": {"us-gaap": concepts}}
        ),
    )
    return df.get_financials_from_edgar("1")


END, BEFORE = "2026-10-25", "2025-10-26"


def test_a_company_that_changed_its_revenue_label(monkeypatch):
    # Hormel: SalesRevenueNet until 2017, then a label the code did not know.
    out = _figures(
        monkeypatch,
        [_filing()],
        {
            "SalesRevenueNet": [
                _year(9168, "2017-10-29", OLD),
                _year(9523, "2016-10-30", OLD),
            ],
            "RevenueFromContractWithCustomerIncludingAssessedTax": [
                _year(12_063e6, END),
                _year(12_106e6, BEFORE),
            ],
            "GrossProfit": [_year(1_926e6, END)],
        },
    )
    assert out["revenue"] == "$12.06B"
    assert out["revenue_growth_yoy"] == "-0.4%"
    assert out["gross_margin"] == "16.0%"
    assert out["fiscal_year_end"] == END
    assert out["figures_from"] == "10-K filed 2026-12-03"


@pytest.mark.parametrize(
    "concept, figure",
    [
        ("SalesRevenueNet", "revenue"),
        ("NetIncomeLoss", "net_income"),
        ("ResearchAndDevelopmentExpense", "r_and_d_spend"),
        ("EarningsPerShareBasic", "eps"),
        ("GrossProfit", "gross_margin"),
        ("Assets", "total_assets"),
        ("Liabilities", "debt_ratio"),
    ],
)
def test_a_label_that_stopped_years_ago_is_not_available(monkeypatch, concept, figure):
    facts = {
        "Revenues": [_year(100e6, END)],
        "NetIncomeLoss": [_year(5e6, END)],
        "ResearchAndDevelopmentExpense": [_year(4e6, END)],
        "EarningsPerShareBasic": [_year(1.5, END, unit="USD/shares")],
        "GrossProfit": [_year(30e6, END)],
        "Assets": [_day(200e6, END)],
        "Liabilities": [_day(120e6, END)],
    }
    if concept == "SalesRevenueNet":
        del facts["Revenues"]
    if concept in ("Assets", "Liabilities"):
        old = [_day(50e6, "2017-10-29", OLD)]
    else:
        unit = "USD/shares" if concept.startswith("Earnings") else "USD"
        old = [_year(50e6, "2017-10-29", OLD, unit=unit)]
    facts[concept] = old
    out = _figures(monkeypatch, [_filing()], facts)
    assert out[figure] == "not available"
    shown = {"eps" if key.endswith("EPS") else key for key in out}
    assert set(FIGURES) <= shown  # left out in the open, not silently


def test_an_older_year_inside_the_newest_filing_is_not_the_current_year(monkeypatch):
    out = _figures(
        monkeypatch,
        [_filing()],
        {"Assets": [_day(1e9, END)], "NetIncomeLoss": [_year(7e6, BEFORE)]},
    )
    assert out["net_income"] == "not available"


def test_a_net_loss_stays_a_loss(monkeypatch):
    out = _figures(
        monkeypatch,
        [_filing()],
        {
            "Revenues": [_year(5_387e6, END), _year(4_970e6, BEFORE)],
            "NetIncomeLoss": [_year(-3_646e6, END)],
            "EarningsPerShareBasic": [_year(-3.07, END, unit="USD/shares")],
        },
    )
    assert out["net_income"] == "-$3.65B"
    assert out["basic EPS"] == "-$3.07"


def test_a_year_end_that_is_not_december_and_moves_by_some_days(monkeypatch):
    # 52/53-week years: the filing's date and the facts' date can differ by a few days.
    out = _figures(
        monkeypatch,
        [_filing(year_end="2026-08-31")],
        {
            "Revenues": [_year(110e6, "2026-08-30"), _year(100e6, "2025-08-31")],
            "Assets": [_day(200e6, "2026-08-30"), _day(190e6, "2025-08-31")],
        },
    )
    assert (out["revenue"], out["revenue_growth_yoy"]) == ("$110.00M", "10.0%")
    assert (out["total_assets"], out["fiscal_year_end"]) == ("$200.00M", "2026-08-30")


AMENDED = "0000000001-27-000002"


def _amendment(year_end=END):
    return _filing(AMENDED, year_end, "2027-02-01", "10-K/A")


def test_a_changed_10k_with_new_statements_replaces_the_figures(monkeypatch):
    out = _figures(
        monkeypatch,
        [_amendment(), _filing()],
        {
            "Revenues": [_year(100e6, END), _year(90e6, END, AMENDED)],
            "Assets": [_day(200e6, END), _day(180e6, END, AMENDED)],
            "NetIncomeLoss": [_year(9e6, END)],
        },
    )
    assert (out["revenue"], out["total_assets"]) == ("$90.00M", "$180.00M")
    assert out["net_income"] == "not available"  # never mixed from two filings
    assert out["figures_from"] == "10-K/A filed 2027-02-01"


def test_a_changed_10k_without_statements_changes_nothing(monkeypatch):
    out = _figures(monkeypatch, [_amendment(), _filing()], {"Revenues": [_year(100e6, END)]})
    assert (out["revenue"], out["figures_from"]) == ("$100.00M", "10-K filed 2026-12-03")


def test_a_changed_10k_for_an_earlier_year_changes_nothing(monkeypatch):
    out = _figures(
        monkeypatch,
        [_amendment(year_end=BEFORE), _filing()],
        {
            "Revenues": [_year(100e6, END), _year(80e6, BEFORE, AMENDED)],
            "Assets": [_day(180e6, BEFORE, AMENDED)],
        },
    )
    assert out["revenue"] == "$100.00M"


CONTRACT = "RevenueFromContractWithCustomerExcludingAssessedTax"


@pytest.mark.parametrize(
    "tags, shown",
    [
        # The total line of the income statement beats the part from customer contracts.
        ({"Revenues": 713, CONTRACT: 706}, "$713.00M"),
        ({"RegulatedAndUnregulatedOperatingRevenue": 274, CONTRACT: 258}, "$274.00M"),
        ({"RevenuesNetOfInterestExpense": 837}, "$837.00M"),
        ({CONTRACT: 500}, "$500.00M"),
        # Two totals that disagree, or a "total" below one of its parts: no guess.
        ({"Revenues": 900, "RevenuesNetOfInterestExpense": 800}, "not available"),
        ({"Revenues": 500, CONTRACT: 706}, "not available"),
        (
            {CONTRACT: 500, "RevenueFromContractWithCustomerIncludingAssessedTax": 520},
            "not available",
        ),
        # Zions: the label "Revenues" holds a part of the fee income.
        ({"Revenues": 662, "InterestIncomeExpenseNet": 2627}, "not available"),
        ({"Revenues": 662, "NoninterestIncome": 662}, "not available"),
        # Chevron: "total revenues and other income" adds the profit of affiliates.
        (
            {"Revenues": 189.0, CONTRACT: 184.4, "IncomeLossFromEquityMethodInvestments": 3},
            "not available",
        ),
        ({"Revenues": 189, CONTRACT: 184, "IncomeLossFromEquityMethodInvestments": 1}, "$189.00M"),
        # KeyCorp, U.S. Bancorp: a "tax-equivalent" total that is not in the income statement.
        (
            {"Revenues": 7513, "InterestIncomeExpenseNet": 4636, "NoninterestIncome": 2842},
            "not available",
        ),
        (
            {"Revenues": 7478, "InterestIncomeExpenseNet": 4636, "NoninterestIncome": 2842},
            "$7.48B",
        ),
        # Contract revenue alone is not the total when there is other income beside it.
        ({CONTRACT: 500, "PremiumsEarnedNet": 100}, "not available"),
        ({CONTRACT: 500, "InterestAndDividendIncomeOperating": 100}, "not available"),
    ],
)
def test_the_revenue_rule(monkeypatch, tags, shown):
    facts = {tag: [_year(value * 1e6, END)] for tag, value in tags.items()}
    out = _figures(monkeypatch, [_filing()], {"Assets": [_day(1e9, END)], **facts})
    assert out["revenue"] == shown


def test_research_labels_that_disagree(monkeypatch):
    # Johnson & Johnson 2025: $109M under one label, $14,665M under the other.
    other = "ResearchAndDevelopmentExpenseExcludingAcquiredInProcessCost"
    facts = {"Assets": [_day(1e9, END)], "ResearchAndDevelopmentExpense": [_year(109e6, END)]}
    assert _figures(monkeypatch, [_filing()], facts)["r_and_d_spend"] == "$109.00M"
    facts[other] = [_year(14_665e6, END)]
    assert _figures(monkeypatch, [_filing()], facts)["r_and_d_spend"] == "not available"


@pytest.mark.parametrize("cost, shown", [(12_361e6, "36.3%"), (12_345e6, "not available")])
def test_gross_margin_needs_a_gross_profit_of_the_same_revenue(monkeypatch, cost, shown):
    # Dollar Tree: gross profit is counted on net sales, without the other revenue.
    facts = {"Revenues": 19_411.8e6, "GrossProfit": 7_050.8e6, "CostOfRevenue": cost}
    out = _figures(monkeypatch, [_filing()], {k: [_year(v, END)] for k, v in facts.items()})
    assert out["gross_margin"] == shown


def test_growth_needs_the_year_before_under_the_same_label(monkeypatch):
    out = _figures(
        monkeypatch, [_filing()], {"Revenues": [_year(100e6, END)], CONTRACT: [_year(50e6, BEFORE)]}
    )
    assert out["revenue_growth_yoy"] == "not available"


def test_more_profit_than_revenue_is_not_shown(monkeypatch):
    facts = {"Revenues": [_year(100e6, END)], "NetIncomeLoss": [_year(200e6, END)]}
    out = _figures(monkeypatch, [_filing()], {**facts, "GrossProfit": [_year(570e6, END)]})
    assert out["revenue"] == "$100.00M"
    assert out["net_income"] == out["gross_margin"] == "not available"


def test_growth_too_large_to_believe_is_not_shown(monkeypatch):
    facts = {"Revenues": [_year(100e6, END), _year(1e6, BEFORE)]}
    assert _figures(monkeypatch, [_filing()], facts)["revenue_growth_yoy"] == "not available"


def test_a_failed_download_gives_no_figures(monkeypatch):
    def _down(*args, **kwargs):
        raise RuntimeError("network down")

    monkeypatch.setattr(df.requests, "get", _down)
    assert df.get_financials_from_edgar("1") == {}


def test_no_figures_at_all_is_still_nothing(monkeypatch):
    facts = {"Assets": [_day(5e6, "2017-10-29", OLD)]}
    assert _figures(monkeypatch, [_filing()], facts) == {}
    assert _figures(monkeypatch, [], facts) == {}


# --- the written report ----------------------------------------------------------


def test_confidence_does_not_count_figures_that_are_not_available():
    known = {key: "$1.00B" for key in FIGURES}
    unknown = {**known, "revenue": "not available", "revenue_growth_yoy": "not available"}
    args = {"retrieved_context": ["x"] * 8, "degraded": False, "data_as_of": "2026-12-03"}
    assert synthesis._compute_confidence(unknown, **args) < synthesis._compute_confidence(
        known, **args
    )


@pytest.mark.parametrize(
    "missing, sentence, stays",
    [
        ("revenue", "Revenue was $9.17 billion.", False),
        ("revenue", "Net sales reached 9.17 billion dollars.", False),
        ("revenue_growth_yoy", "Revenue decreased 3.7% year over year.", False),
        ("revenue_growth_yoy", "The top line grew by 4 percent.", False),
        ("revenue_growth_yoy", "Revenue was $9.17 billion.", True),
        ("net_income", "Net income was $0.5 billion.", False),
        ("gross_margin", "The gross margin was 21.0%.", False),
        ("eps", "Earnings per share were $2.10.", False),
        ("debt_ratio", "The debt ratio stands at 40%.", False),
        ("revenue", "Revenue depends on a few large customers.", True),
        ("revenue", "The company was founded in 1891.", True),
    ],
)
def test_the_text_does_not_state_a_figure_that_was_left_out(missing, sentence, stays):
    metrics = {**{key: "$1.00B" for key in FIGURES}, missing: "not available"}
    text = f"Hormel Foods sells food in the U.S. today. {sentence} It has strong brands."
    out = synthesis._without_left_out_figures(text, metrics)
    assert (sentence in out) is stays
    assert "It has strong brands." in out


def test_a_text_with_nothing_left_says_not_available():
    metrics = {"revenue": "not available", "revenue_growth_yoy": "not available"}
    out = synthesis._without_left_out_figures("Revenue fell 3.7%.", metrics)
    assert out == "Not available."


# --- basic or diluted ------------------------------------------------------------


def _eps(monkeypatch, **values):
    facts = {
        f"EarningsPerShare{kind}": [_year(value, END, unit="USD/shares")]
        for kind, value in values.items()
    }
    return _figures(monkeypatch, [_filing()], {"Assets": [_day(5e6, END)], **facts})


@pytest.mark.parametrize(
    "values, name, shown",
    [
        ({"Basic": 14.26, "Diluted": 14.23}, "basic EPS", "$14.26"),
        ({"Diluted": 14.23}, "diluted EPS", "$14.23"),
        ({}, "eps", "not available"),
    ],
)
def test_earnings_per_share_say_which_kind_they_are(monkeypatch, values, name, shown):
    out = _eps(monkeypatch, **values)
    assert {k: v for k, v in out.items() if k in ("eps", "basic EPS", "diluted EPS")} == {
        name: shown
    }


@pytest.mark.parametrize(
    "sentence, basic, diluted, stays",
    [
        ("Diluted EPS was $14.26.", "$14.26", "$14.23", False),
        ("It earned $14.26 per diluted share.", "$14.26", "$14.23", False),
        ("Fully diluted earnings per share were 14.26 dollars.", "$14.26", "$14.23", False),
        ("Basic and diluted EPS were $14.26.", "$14.26", "$14.23", False),
        ("Diluted and basic EPS were $14.26 and $14.23.", "$14.26", "$14.23", False),
        ("Diluted EPS was $14.26.", "$14.26", None, False),
        ("The diluted loss per share was $3.07.", "-$3.07", "-$3.01", False),
        ("Basic EPS was $14.23.", None, "$14.23", False),
        ("Basic EPS was $14.26.", "$14.26", "$14.23", True),
        ("EPS was $14.26.", "$14.26", "$14.23", True),
        ("Diluted EPS was $14.23.", "$14.26", "$14.23", True),
        ("Basic and diluted EPS were $14.26 and $14.23.", "$14.26", "$14.23", True),
        ("EPS was $14.26 basic and $14.23 diluted.", "$14.26", "$14.23", True),
        ("Diluted EPS was $0.92.", "$0.92", "$0.92", True),
        ("Profit was $14.26 billion and EPS was diluted by new shares.", "$14.26", None, True),
    ],
)
def test_a_sentence_with_the_wrong_kind_of_eps_is_removed(sentence, basic, diluted, stays):
    text = f"Home Depot sells tools in the U.S. today. {sentence} It has strong brands."
    out = synthesis._without_misnamed_eps(text, basic, diluted)
    assert (sentence in out) is stays
    assert out.endswith("It has strong brands.") and out.startswith("Home Depot")


def test_the_model_reads_the_kind_of_eps_and_the_report_shows_only_that_one(monkeypatch):
    sample = json.loads(Path("src/samples/320193.json").read_text(encoding="utf-8"))
    sample["financial_snapshot"]["profitability_summary"] = "Good year. Diluted EPS was $14.26."
    sample["recent_developments"] = ["Diluted EPS was $14.26.", "Diluted EPS was $14.23."]
    prompts = []

    def _write(messages, schema, used):
        prompts.append(messages[0]["content"])
        return schema.model_validate(sample)

    monkeypatch.setattr(synthesis, "structured_chat", _write)
    monkeypatch.setattr(synthesis, "get_company_cik", lambda name: "1")
    monkeypatch.setattr(synthesis, "get_latest_10k_date", lambda cik: "2026-12-03")
    metrics = _eps(monkeypatch, Basic=14.26, Diluted=14.23)
    state = {"company_name": "X", "financial_metrics": metrics, "retrieved_context": ["text"]}
    report = synthesis.synthesis_agent(state)["final_report"]
    assert "basic EPS: $14.26" in prompts[0] and "14.23" not in prompts[0]
    shown = report["financial_snapshot"]["key_metrics"]
    assert shown["basic EPS"] == "$14.26" and "$14.23" not in shown.values()
    assert report["financial_snapshot"]["profitability_summary"] == "Good year."
    assert report["recent_developments"] == ["Diluted EPS was $14.23."]


@pytest.mark.parametrize(
    "rows, basic, diluted",
    [
        ([("Basic", [2.0]), ("Diluted", [1.9])], [2.0], [1.9]),
        ([("Net loss per share, basic and diluted", [-3.07])], [-3.07], [-3.07]),
        (
            [
                ("Basic earnings per share:", []),
                ("Continuing operations", [2.1]),
                ("Net income", [2.0]),
                ("Diluted earnings per share:", []),
                ("Net income", [1.9]),
            ],
            [2.1, 2.0],
            [1.9],
        ),
        ([("Earnings per share", [2.0])], [], []),
    ],
)
def test_the_check_reads_basic_and_diluted_apart(rows, basic, diluted):
    found = figures_check._per_share(figures_check.Table(rows, 1e6, ""))
    assert (found["basic EPS"], found["diluted EPS"]) == (basic, diluted)


def test_the_check_calls_a_diluted_figure_under_the_basic_name_wrong():
    on_paper = {"basic EPS": [14.26], "diluted EPS": [14.23]}
    for name, value, found in (
        ("basic EPS", "$14.26", "correct"),
        ("basic EPS", "$14.23", "WRONG"),
        ("diluted EPS", "$14.26", "WRONG"),
    ):
        assert figures_check._judge({name: value}, on_paper)["eps"]["verdict"] == found


def test_per_diluted_share_counts_as_a_left_out_figure():
    text = synthesis._without_left_out_figures("It made $2 per diluted share.", {"eps": NA})
    assert text == "Not available."


# --- saved reports ---------------------------------------------------------------


def test_a_saved_report_that_does_not_say_which_eps_is_not_shown_again(tmp_path, monkeypatch):
    monkeypatch.setattr(report_store, "_path", lambda cik: str(tmp_path / f"{cik}.json"))
    for key, value, usable in (
        ("eps", "$14.26", False),
        ("eps", NA, True),
        ("basic EPS", "$14.26", True),
        ("diluted EPS", "$14.23", True),
    ):
        report_store.save("1", _saved({"fiscal_year_end": END, key: value}))
        assert (report_store.load("1") is not None) is usable, (key, value)


def _saved(metrics):
    report = json.loads(Path("src/samples/320193.json").read_text(encoding="utf-8"))
    report["financial_snapshot"]["key_metrics"] = metrics
    return report


def test_a_saved_report_without_a_fiscal_year_is_not_shown_again(tmp_path, monkeypatch):
    monkeypatch.setattr(report_store, "_path", lambda cik: str(tmp_path / f"{cik}.json"))
    report_store.save("1", _saved({"revenue": "$9.17B"}))
    assert report_store.load("1") is None
    report_store.save("1", _saved({"revenue": "$12.06B", "fiscal_year_end": END}))
    assert report_store.load("1")


def test_a_change_to_the_10k_is_noticed(monkeypatch):
    _figures(monkeypatch, [_amendment(), _filing()], {})
    assert df.changed_10k_since("1", "2027-02-01")
    assert not df.changed_10k_since("1", "2027-02-02")
    _figures(monkeypatch, [_filing()], {})
    assert not df.changed_10k_since("1", "2026-01-01")


def test_the_built_in_samples_say_which_year_their_figures_are_from():
    for sample in Path("src/samples").glob("*.json"):
        assert report_store._read(str(sample)), sample
