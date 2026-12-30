from src.evaluation.retrieval_bench import changes


def test_gained_and_lost_are_counted_separately():
    before = {"a": 1, "b": None, "c": 3, "d": None}
    after = {"a": 5, "b": 2, "c": None, "d": None}
    assert changes(before, after) == (["b"], ["c"])
