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


def test_graph_context_shows_team_confirmed_bug(tmp_path):
    from reviewbench.graphctx import graph_context

    db = _graph(tmp_path)
    row = _recorded(db, tmp_path)
    assert "Bugs your team confirmed" not in graph_context(db, CODE, exclude_task="")  # unlabeled: not shown
    label(db, row["id"], True, tmp_path)
    ctx = graph_context(db, CODE, exclude_task="")
    assert "Bugs your team confirmed in similar code:\n- index out of range" in ctx
    label(db, row["id"], False, tmp_path)  # a false alarm is not a confirmed bug
    assert "Bugs your team confirmed" not in graph_context(db, CODE, exclude_task="")


def test_feedback_cli_labels_and_reports(tmp_path, monkeypatch):
    from typer.testing import CliRunner

    import reviewbench.__main__ as cli

    _graph(tmp_path).close()
    store = tmp_path / "store.rl"
    db = relate.connect(str(store))
    build(db, tmp_path)
    row = _recorded(db, tmp_path)
    db.close()
    monkeypatch.setattr(cli, "ROOT", tmp_path)
    runner = CliRunner()

    ok = runner.invoke(cli.app, ["feedback", row["id"], "--bug", "--store", str(store)])
    assert ok.exit_code == 0, ok.output
    assert "reviewer was right" in ok.output
    assert read_rows(tmp_path)[0]["is_buggy"] is True
    fa = runner.invoke(cli.app, ["feedback", row["id"], "--ok", "--store", str(store)])
    assert "false alarm" in fa.output
    assert runner.invoke(cli.app, ["feedback", "nope", "--bug", "--store", str(store)]).exit_code == 1
    assert runner.invoke(cli.app, ["feedback", row["id"], "--store", str(store)]).exit_code == 1  # no label
    assert runner.invoke(cli.app, ["feedback", row["id"], "--bug", "--ok", "--store", str(store)]).exit_code == 1


def _two_task_graph(tmp_path):
    rows, calls = [], []
    for t in ("HumanEval/0", "HumanEval/1"):
        rows += [{**_sample(f"{t}#correct", False), "code": CODE}, {**_sample(f"{t}#off_by_one", True, "off_by_one", 2),
                                                                  "code": CODE}]
        calls += [_call(f"{t}#correct", False, "OK"), _call(f"{t}#off_by_one", True, "BUG", line=2, bug_line=2)]
    _write_jsonl(tmp_path / "data/samples_v1.jsonl", rows)
    _write_jsonl(tmp_path / "results/ollama-full-v1/calls.jsonl", calls)
    _write_jsonl(tmp_path / "results/gemini-full-v1/calls.jsonl", [{**c, "reviewer": "gemini"} for c in calls])
    db = relate.connect(":memory:")
    build(db, tmp_path)
    return db


def test_backtest_unchanged_by_labeled_feedback(tmp_path):
    from reviewbench.route import backtest

    db = _two_task_graph(tmp_path)
    before = backtest(db, [(1, 0.0)])  # tie: both reviewers perfect, gemini picked by name order
    miss = ReviewResult(verdict="OK", line=None, explanation="e", raw_response="{}", latency_s=1.0)
    row = new_row(CODE, "", "gemini", "flash", "neutral", miss)  # gemini missed a bug in near-identical code
    append_row(row, tmp_path)
    write_rows(db, [row])
    label(db, row["id"], True, tmp_path)
    assert backtest(db, [(1, 0.0)]) == before


def test_unlabeled_feedback_is_not_a_route_neighbour(tmp_path):
    from reviewbench.route import route

    db = _two_task_graph(tmp_path)
    row = _recorded(db, tmp_path)
    tasks = [n["task"] for n in route(db, CODE, min_calls=1)["neighbours"]]
    assert f"local/{row['id']}" not in tasks
    label(db, row["id"], True, tmp_path)
    assert f"local/{row['id']}" in [n["task"] for n in route(db, CODE, min_calls=1)["neighbours"]]


def test_graph_note_records_base_prompt_and_context_flag(tmp_path):
    db = _graph(tmp_path)
    result = ReviewResult(verdict="BUG", line=2, explanation="e", raw_response="{}", latency_s=1.0)
    row = new_row(CODE, "", "ollama", "qwen", "neutral", result, context=True)
    write_rows(db, [row])
    r = db.execute("MATCH ()-[r:REVIEWED {run_id: 'feedback'}]->() RETURN r.prompt AS p, r.context AS c").single()
    assert (r["p"], r["c"]) == ("neutral", True)


def test_benchmark_graph_notes_never_include_team_bugs(tmp_path):
    from reviewbench.graphctx import add_context

    db = _graph(tmp_path)
    label(db, _recorded(db, tmp_path)["id"], True, tmp_path)
    _write_jsonl(tmp_path / "in.jsonl", [{**_sample("HumanEval/9#correct", False), "code": CODE}])
    out = add_context(db, tmp_path / "in.jsonl", tmp_path / "out.jsonl")
    assert "team confirmed" not in out[0]["context"]


def test_feedback_cli_refuses_missing_store_and_keeps_store_bytes_on_unknown_id(tmp_path, monkeypatch):
    from typer.testing import CliRunner

    import reviewbench.__main__ as cli

    store = tmp_path / "store.rl"
    db = relate.connect(str(store))
    build(db, _graph(tmp_path) and tmp_path)
    row = _recorded(db, tmp_path)
    db.close()
    monkeypatch.setattr(cli, "ROOT", tmp_path)
    runner = CliRunner()
    raw = store.read_bytes()
    assert runner.invoke(cli.app, ["feedback", "nope", "--bug", "--store", str(store)]).exit_code == 1
    assert store.read_bytes() == raw
    missing = tmp_path / "missing.rl"
    assert runner.invoke(cli.app, ["feedback", row["id"], "--bug", "--store", str(missing)]).exit_code == 1
    assert not missing.exists() and read_rows(tmp_path)[0]["is_buggy"] is None


def test_graph_build_links_each_sample_to_similar_samples_of_other_tasks(tmp_path):
    db = _two_task_graph(tmp_path)
    rows = list(db.execute("MATCH (a:Sample)-[r:SIMILAR_TO]->(b:Sample), (a)-[:SOLVES]->(ta), (b)-[:SOLVES]->(tb) "
                           "RETURN ta.task_id AS ta, tb.task_id AS tb, r.score AS score"))
    assert len(rows) == 8  # 4 samples x the 2 samples of the other task (fewer than k=5 exist)
    assert all(r["ta"] != r["tb"] and r["score"] > 0.99 for r in rows)


def test_feedback_rows_link_to_similar_code_and_report_who_caught_it(tmp_path):
    from reviewbench.feedback import similar_samples

    db = _two_task_graph(tmp_path)
    row = _recorded(db, tmp_path)
    near = similar_samples(db, row["id"])
    assert len(near) == 4 and {n["task"] for n in near} == {"HumanEval/0", "HumanEval/1"}
    buggy = next(n for n in near if n["is_buggy"])
    assert (buggy["bug_type"], buggy["reviews"], buggy["flagged"]) == ("off_by_one", 2, 2)  # ollama + gemini


def test_feedback_cli_shows_similar_code(tmp_path, monkeypatch):
    from typer.testing import CliRunner

    import reviewbench.__main__ as cli

    store = tmp_path / "store.rl"
    _two_task_graph(tmp_path).close()
    db = relate.connect(str(store))
    build(db, tmp_path)
    row = _recorded(db, tmp_path)
    db.close()
    monkeypatch.setattr(cli, "ROOT", tmp_path)
    out = CliRunner().invoke(cli.app, ["feedback", row["id"], "--bug", "--store", str(store)], env={"COLUMNS": "200"})
    assert out.exit_code == 0, out.output
    assert "Similar code in the graph" in out.output and "HumanEval/1#off_by_one" in out.output
