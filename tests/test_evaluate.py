import importlib.util
from pathlib import Path

SCRIPT = Path(__file__).resolve().parent.parent / "scripts" / "evaluate.py"
spec = importlib.util.spec_from_file_location("evaluate", SCRIPT)
evaluate = importlib.util.module_from_spec(spec)
spec.loader.exec_module(evaluate)


def test_recall_counts_any_expected_key():
    results = [["a", "b", "c"], ["x", "y", "z"]]
    expected = [["q", "c"], ["w"]]  # the first question has two acceptable documents; one is enough
    assert evaluate.recall_at_k(results, expected, 3) == 0.5


def test_recall_at_1_vs_3():
    results = [["a", "b", "c"], ["b", "a", "c"]]
    expected = [["a"], ["a"]]
    assert evaluate.recall_at_k(results, expected, 1) == 0.5
    assert evaluate.recall_at_k(results, expected, 3) == 1.0


def test_first_rank_is_one_based_and_none_when_missing():
    assert evaluate.first_rank(["x", "a", "a"], ["a"]) == 2
    assert evaluate.first_rank(["x", "y"], ["a"]) is None


def test_distractor_ranked_above_expected():
    gitlab = "gitlab-handbook/support.md"
    assert evaluate.distractor_above(["co/policy.pdf", gitlab], ["co/policy.pdf"]) is False
    assert evaluate.distractor_above([gitlab, "co/policy.pdf"], ["co/policy.pdf"]) is True
    assert evaluate.distractor_above([gitlab, "other.md"], ["co/policy.pdf"]) is True  # expected never showed up
    assert evaluate.distractor_above(["other.md"], ["co/policy.pdf"]) is False


def test_report_shows_recall_and_lists_questions_not_ranked_first():
    questions = [
        {"id": "q1", "question": "Refund?", "tags": ["version"], "expected_keys": ["a"]},
        {"id": "q2", "question": "Escalate?", "tags": ["gitlab-overlap"], "expected_keys": ["a"]},
    ]
    results = [["a", "b"], ["gitlab-handbook/x.md", "a"]]
    text = evaluate.report(questions, results)
    assert "| 1 | 0.50 (1/2) |" in text
    assert "| 3 | 1.00 (2/2) |" in text
    assert "| q2 |" in text and "| q1 |" not in text
    assert "1 of 1" in text  # gitlab-overlap questions where a GitLab page ranked above the expected one
