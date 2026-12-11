import json

import pytest
import relate

from reviewbench.graph import EMBED_DIM, build, embed, parse_right_reason


def test_embed_is_stable_normalized_and_ignores_docstrings():
    a = embed('def f(xs):\n    """Sum."""\n    return sum(x for x in xs)\n')
    b = embed('def f(xs):\n    """Something else entirely."""\n    return sum(x for x in xs)\n')
    c = embed("def g(s):\n    while s:\n        s = s[1:]\n    return s\n")
    assert len(a) == EMBED_DIM and a == b  # same code, different docstring
    assert sum(x * x for x in a) == pytest.approx(1.0)
    assert sum(x * y for x, y in zip(a, c)) < 0.9

DOC = """\
## Cases
| sample | defect | Claude n | Qwen a |
|---|---|---|---|
| Mbpp/16 | regex | R | . |
| Claude Sonnet 5.5 | neutral | 4 | 4 |
## Personas, Qwen 3.5 9B
| sample (writer) | Qwen n (same batch) | ag |
|---|---|---|
| Mbpp/757, 780 (Gemini) | W | P |
## Result
| sample | Claude n |
| Mbpp/1 | R |
"""


def test_parse_right_reason_maps_columns_writers_and_ranges():
    grades = parse_right_reason(DOC)
    key = lambda g: (g["dataset"], g["sample_id"], g["reviewer"], g["prompt"], g["grade"], g["batch"])
    assert sorted(map(key, grades)) == sorted([
        ("natural_mbpp_v1", "Mbpp/16#natural", "claude", "neutral", "right", "main"),
        ("natural_mbpp_gemini_v1", "Mbpp/757#natural", "ollama", "neutral", "wrong", "persona"),
        ("natural_mbpp_gemini_v1", "Mbpp/780#natural", "ollama", "neutral", "wrong", "persona"),
        ("natural_mbpp_gemini_v1", "Mbpp/757#natural", "ollama", "persona-agency-code-reviewer", "partial", "persona"),
        ("natural_mbpp_gemini_v1", "Mbpp/780#natural", "ollama", "persona-agency-code-reviewer", "partial", "persona"),
    ])  # "## Result" is not a graded section, "." is not a grade


def _write_jsonl(path, rows):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("".join(json.dumps(r) + "\n" for r in rows), encoding="utf-8")


def _sample(sid, buggy, bug_type=None, bug_line=None):
    return {"sample_id": sid, "task_id": sid.split("#")[0], "task_prompt": "p", "code": "c",
            "is_buggy": buggy, "bug_type": bug_type, "bug_line": bug_line}


def _call(sid, buggy, verdict, line=None, bug_line=None, error=None):
    return {"sample_id": sid, "is_buggy": buggy, "bug_line": bug_line, "reviewer": "ollama", "model": "qwen",
            "prompt_name": "neutral", "verdict": verdict, "reported_line": line, "explanation": "e",
            "cost_usd": 0.0, "latency_s": 1.0, "error": error}


def test_build_small_graph(tmp_path):
    _write_jsonl(tmp_path / "data/samples_v1.jsonl",
                 [_sample("HumanEval/0#correct", False), _sample("HumanEval/0#off_by_one", True, "off_by_one", 5)])
    _write_jsonl(tmp_path / "results/ollama-full-v1/calls.jsonl", [
        _call("HumanEval/0#correct", False, "BUG"),
        _call("HumanEval/0#off_by_one", True, "BUG", line=6, bug_line=5),
        _call("HumanEval/0#off_by_one", True, None, error="quota"),  # errored calls are left out
    ])
    db = relate.connect(":memory:")
    counts = build(db, tmp_path)
    assert counts == {"Writer": 1, "Task": 1, "Sample": 2, "BugType": 1, "Reviewer": 1,
                      "WROTE": 2, "SOLVES": 2, "HAS_BUG": 1, "REVIEWED": 2,
                      "SIMILAR_TO": 0}  # one task: no other task to link to
    row = db.execute("MATCH (:Reviewer)-[r:REVIEWED]->(s:Sample)-[:HAS_BUG]->(:BugType {name: 'off_by_one'}) "
                     "RETURN r.line_hit AS hit, s.key AS key").single()
    assert row["hit"] is True and row["key"] == "samples_v1:HumanEval/0#off_by_one"
    fa = db.execute("MATCH (:Writer {name: 'reference'})-[:WROTE]->(s:Sample {is_buggy: false})"
                    "<-[r:REVIEWED {verdict: 'BUG'}]-(v) RETURN count(r) AS n").single()["n"]
    assert fa == 1


def test_grade_without_bug_call_fails(tmp_path):
    _write_jsonl(tmp_path / "data/natural_mbpp_v1.jsonl", [_sample("Mbpp/16#natural", True, "natural")])
    _write_jsonl(tmp_path / "results/natural-mbpp-v1/calls.jsonl", [_call("Mbpp/16#natural", True, "OK")])
    (tmp_path / "docs").mkdir()
    (tmp_path / "docs/natural_mbpp_v1_adjudication.json").write_text("{}", encoding="utf-8")
    (tmp_path / "docs/right_reason_review.md").write_text("## Cases\n| sample | Qwen n |\n| Mbpp/16 | R |\n",
                                                           encoding="utf-8")
    with pytest.raises(ValueError, match="without a BUG call"):
        build(relate.connect(":memory:"), tmp_path)
