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
    similar = [r for r in vg.relationships if r.properties["type"] == "SIMILAR_TO"]
    assert [(r.source, by_id[r.target]["task_id"]) for r in similar] == [("query", "HumanEval/0")]
