from src.evaluation.model_bench import table
from src.utils.quotes import quote_in_text

FILING = ["The Company's operations could be harmed by rising interest rates and weaker demand."]


def test_only_words_really_in_the_filing_count_as_a_quote():
    copied = "Item 1A: operations could be harmed by rising interest rates and weaker demand"
    assert quote_in_text(copied, FILING)
    reworded = "Item 1A: rising interest rates and weaker demand could harm the operations badly"
    assert not quote_in_text(reworded, FILING)
    assert not quote_in_text("SEC 10-K", FILING)


def test_failures_stay_in_the_table():
    base = {"model": "a/b:free", "step": "risk", "company": "X", "seconds": 5.0}
    rows = [
        {**base, "valid": True, "quotes": 4, "quotes_found": 3},
        {**base, "valid": False, "error": "TimeoutError: too slow"},
    ]
    line = table(rows).splitlines()[-1]
    assert "| 1/2 |" in line and "3/4 (75%)" in line and "TimeoutError x1" in line
