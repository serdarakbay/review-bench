import relate
import pytest

from reviewbench.feedback import FEEDBACK_FILE, append_row, label, new_row, read_rows, write_rows
from reviewbench.graph import build
from reviewbench.reviewers.base import ReviewResult
from reviewbench.route import QUERY_CODE, _totals
from tests.test_graph import _call, _sample, _write_jsonl

CODE = "def f(xs):\n    return xs[len(xs)]\n"


def _graph(tmp_path):
    _write_jsonl(tmp_path / "data/samples_v1.jsonl",
                 [_sample("HumanEval/0#correct", False), _sample("HumanEval/0#off_by_one", True, "off_by_one", 5)])
    _write_jsonl(tmp_path / "results/ollama-full-v1/calls.jsonl", [
        _call("HumanEval/0#correct", False, "OK"), _call("HumanEval/0#off_by_one", True, "BUG", line=5, bug_line=5)])
    db = relate.connect(":memory:")
    build(db, tmp_path)
    return db


def _row(verdict="BUG", code=CODE):
    result = ReviewResult(verdict=verdict, line=2, explanation="index out of range", raw_response="{}",
                          latency_s=1.5, cost_usd=0.001)
    return new_row(code, "", "ollama", "qwen", "neutral", result, path="x.py")


def _recorded(db, tmp_path, **kw):
    row = _row(**kw)
    append_row(row, tmp_path)
    write_rows(db, [row])
    return row


def test_unlabeled_feedback_counts_nowhere(tmp_path):
    db = _graph(tmp_path)
    before = _totals(db)
    row = _recorded(db, tmp_path)
    assert _totals(db) == before
    assert row["is_buggy"] is None
    n = db.execute("MATCH (:Writer {name: 'local'})-[:WROTE]->(s:Sample {dataset: 'feedback'})-[:SOLVES]->"
                   "(:Task {benchmark: 'local'}) RETURN count(s) AS n").single()["n"]
    assert n == 1


def test_label_makes_call_count_and_last_label_wins(tmp_path):
    db = _graph(tmp_path)
    before = _totals(db)["ollama/neutral"]
    row = _recorded(db, tmp_path)
    label(db, row["id"], True, tmp_path)
    after = _totals(db)["ollama/neutral"]
    assert (after["tp"], after["fp"]) == (before["tp"] + 1, before["fp"])
    label(db, row["id"], False, tmp_path)
    after = _totals(db)["ollama/neutral"]
    assert (after["tp"], after["fp"]) == (before["tp"], before["fp"] + 1)
    assert read_rows(tmp_path)[0]["is_buggy"] is False


def test_label_unknown_id_raises_and_changes_nothing(tmp_path):
    db = _graph(tmp_path)
    _recorded(db, tmp_path)
    raw = (tmp_path / FEEDBACK_FILE).read_bytes()
    with pytest.raises(KeyError):
        label(db, "nope", True, tmp_path)
    assert (tmp_path / FEEDBACK_FILE).read_bytes() == raw


def test_graph_build_reimports_feedback_file(tmp_path):
    db = _graph(tmp_path)
    row = _recorded(db, tmp_path)
    label(db, row["id"], True, tmp_path)
    fresh = relate.connect(":memory:")
    counts = build(fresh, tmp_path)
    assert counts["Sample"] == 3 and counts["Writer"] == 2
    s = fresh.execute("MATCH (s:Sample {dataset: 'feedback'}) RETURN s.is_buggy AS b, s.sample_id AS id").single()
    assert s["b"] is True and s["id"] == row["id"]


def test_build_without_feedback_file_unchanged(tmp_path):
    db = _graph(tmp_path)
    assert db.execute("MATCH (s:Sample) RETURN count(s) AS n").single()["n"] == 2
    assert read_rows(tmp_path) == []


def test_same_code_twice_gets_two_ids(tmp_path):
    db = _graph(tmp_path)
    a, b = _recorded(db, tmp_path), _recorded(db, tmp_path)
    assert a["id"] != b["id"]
    assert db.execute("MATCH (s:Sample {dataset: 'feedback'}) RETURN count(s) AS n").single()["n"] == 2


def test_backtest_queries_skip_feedback_tasks(tmp_path):
    db = _graph(tmp_path)
    row = _recorded(db, tmp_path)
    label(db, row["id"], True, tmp_path)
    assert [r["task"] for r in db.execute(QUERY_CODE)] == ["HumanEval/0"]
