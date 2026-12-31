import src.ui.app as app


class _Recorder:
    """Stands in for the streamlit module and records what got rendered."""

    def __init__(self) -> None:
        self.calls: list[tuple[str, str]] = []

    def __getattr__(self, name):
        def call(*args, **kwargs):
            self.calls.append((name, " ".join(str(a) for a in args)))
            return self

        return call

    def columns(self, spec):
        return [self] * (spec if isinstance(spec, int) else len(spec))

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


def _render(report: dict, monkeypatch) -> list[tuple[str, str]]:
    rec = _Recorder()
    monkeypatch.setattr(app, "st", rec)
    app.render_report(report)
    return rec.calls


def test_a_degraded_report_says_so_in_the_ui(monkeypatch):
    base = {"company_name": "X", "investment_signal": "HOLD", "confidence_score": 0.4}

    degraded = _render({**base, "degraded": True}, monkeypatch)
    assert any(name == "warning" and "degraded" in text.lower() for name, text in degraded)

    clean = _render({**base, "degraded": False}, monkeypatch)
    assert not any(name == "warning" for name, _ in clean)


NOTE = (
    "Experimental. This signal can change between runs and has not been checked against "
    "real outcomes. Not investment advice."
)


def test_the_signal_is_labelled_experimental_right_beside_it(monkeypatch):
    report = {"company_name": "X", "investment_signal": "BUY", "confidence_score": 0.9}
    texts = [text for _, text in _render(report, monkeypatch)]
    signal = next(i for i, text in enumerate(texts) if "BUY" in text)
    assert NOTE in texts[signal + 1], "nothing may come between the signal and its warning"


def _web_fact(**changes):
    fact = {
        "fact": "It’s paid $5 to a](https://evil.example) *b*",
        "risk": True,
        "category": "Legal",
        "severity": "HIGH",
        "event_date": "",
        "title": "t",
        "url": "https://x.example/a_(b)",
        "label": "Reported by x.example, not verified",
    }
    return fact | changes


def test_web_facts_stand_apart_with_label_date_and_link(monkeypatch):
    risk = {"category": "Filing risk", "description": "d", "severity": "LOW"}
    facts = [_web_fact(), _web_fact(event_date="December 1, 2026")]
    calls = _render({"risk_factors": [risk], "web_facts": facts}, monkeypatch)
    texts = [text for _, text in calls]
    start = next(i for i, text in enumerate(texts) if "not verified" in text)
    assert start > texts.index("Competitive Position"), "a section of its own, after the filing's"
    lines = [text for text in texts[start:] if "x.example" in text]
    assert len(lines) == 2
    for line in lines:
        assert "[Reported by x.example, not verified](https://x.example/a_%28b%29)" in line
        assert (
            "It’s paid" in line and "a](" not in line and "$5" not in line.replace(r"\$5", "")
        ), "a stranger's text"
    assert "date not given" in lines[0] and "December 1, 2026" in lines[1]


def test_the_page_shows_the_year_of_the_figures_and_what_is_missing(monkeypatch):
    metrics = {"fiscal_year_end": "2026-10-25", "revenue": "not available"}
    calls = _render({"financial_snapshot": {"key_metrics": metrics}}, monkeypatch)
    table = next(text for name, text in calls if name == "table")
    assert "2026-10-25" in table and "not available" in table
    assert any("Key Metrics, fiscal year ended 2026-10-25" in text for _, text in calls)


def test_the_page_says_beside_the_summary_that_ai_wrote_it(monkeypatch):
    calls = _render({"executive_summary": "S.", "investment_signal": "HOLD"}, monkeypatch)
    texts = [text for _, text in calls]
    assert texts[texts.index("S.") + 1] == (
        "Written by AI from the filing. The text can contain mistakes. "
        "The key figures are taken from SEC data."
    )
