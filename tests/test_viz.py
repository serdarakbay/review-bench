import relate

from reviewbench.graph import build
from reviewbench.route import route
from reviewbench.viz import RIGHT, WRONG, route_graph
from tests.test_graph import _call, _sample, _write_jsonl

CODE = "def f(xs):\n    return sum(xs)\n"


def test_route_graph_shows_the_recommended_reviewers_calls_coloured_by_correctness(tmp_path):
    _write_jsonl(tmp_path / "data/samples_v1.jsonl", [
        {**_sample("HumanEval/0#correct", False), "code": CODE},
        {**_sample("HumanEval/0#off_by_one", True, "off_by_one", 2), "code": CODE}])
    _write_jsonl(tmp_path / "results/ollama-full-v1/calls.jsonl", [
        _call("HumanEval/0#correct", False, "BUG"),  # false alarm: wrong
        _call("HumanEval/0#off_by_one", True, "BUG", 2, 2)])  # catch: right
    db = relate.connect(":memory:")
    build(db, tmp_path)
    result = route(db, CODE, min_calls=1, prior_weight=0.0)
    vg = route_graph(db, "mine.py", result)

    reviewed = {r.target: r.color.as_hex() for r in vg.relationships if r.properties["type"] == "REVIEWED"}
    by_id = {n.id: n.properties for n in vg.nodes}
    assert sorted((by_id[t]["sample_id"], c) for t, c in reviewed.items()) == [
        ("HumanEval/0#correct", WRONG), ("HumanEval/0#off_by_one", RIGHT)]
    assert all("embedding" not in p for p in by_id.values())
    similar = [r for r in vg.relationships if r.properties["type"] == "SIMILAR_TASK"]
    assert [(r.source, by_id[r.target]["task_id"]) for r in similar] == [("query", "HumanEval/0")]


def _feedback(db, tmp_path, labeled):
    from reviewbench.feedback import append_row, label, new_row, write_rows
    from reviewbench.reviewers.base import ReviewResult

    result = ReviewResult(verdict="BUG", line=2, explanation="sum of an empty list", raw_response="{}", latency_s=1.0)
    row = new_row(CODE, "", "gemini", "flash", "neutral", result)
    append_row(row, tmp_path)
    write_rows(db, [row])
    if labeled:
        label(db, row["id"], True, tmp_path)
    return row


def _small(tmp_path):
    _write_jsonl(tmp_path / "data/samples_v1.jsonl", [
        {**_sample("HumanEval/0#correct", False), "code": CODE},
        {**_sample("HumanEval/0#off_by_one", True, "off_by_one", 2), "code": CODE}])
    _write_jsonl(tmp_path / "results/ollama-full-v1/calls.jsonl", [
        _call("HumanEval/0#correct", False, "OK"), _call("HumanEval/0#off_by_one", True, "BUG", 2, 2)])
    db = relate.connect(":memory:")
    build(db, tmp_path)
    return db


def test_route_graph_adds_team_confirmed_bugs_similar_to_the_file(tmp_path):
    from reviewbench.viz import TEAM

    db = _small(tmp_path)
    row = _feedback(db, tmp_path, labeled=True)
    vg = route_graph(db, "mine.py", route(db, CODE, min_calls=1, prior_weight=0.0, available=["ollama"]), CODE)
    by_id = {n.id: n for n in vg.nodes}
    team = [n for n in vg.nodes if n.properties.get("dataset") == "feedback"]
    assert len(team) == 1 and team[0].caption == "team: BUG" and team[0].color.as_hex() == TEAM
    edge = next(r for r in vg.relationships if r.properties["type"] == "REVIEWED" and r.target == team[0].id)
    assert by_id[edge.source].properties["name"] == "gemini" and edge.color.as_hex() == RIGHT
    tasks = {by_id[r.target].properties["task_id"] for r in vg.relationships if r.properties["type"] == "SIMILAR_TASK"}
    assert f"local/{row['id']}" in tasks


def test_route_graph_leaves_out_unlabeled_feedback(tmp_path):
    db = _small(tmp_path)
    _feedback(db, tmp_path, labeled=False)
    vg = route_graph(db, "mine.py", route(db, CODE, min_calls=1, prior_weight=0.0, available=["ollama"]), CODE)
    assert not [n for n in vg.nodes if n.properties.get("dataset") == "feedback"]
