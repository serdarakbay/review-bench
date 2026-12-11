import json

import relate
import pytest

from reviewbench.feedback import append_row, new_row, write_rows
from reviewbench.graph import build
from reviewbench.reviewers.base import ReviewResult
from reviewbench.search import search
from tests.test_graph import _call, _sample, _write_jsonl


def _graph(tmp_path):
    _write_jsonl(tmp_path / "data/samples_v1.jsonl", [
        _sample("HumanEval/0#correct", False), _sample("HumanEval/0#off_by_one", True, "off_by_one", 5)])
    _write_jsonl(tmp_path / "results/ollama-full-v1/calls.jsonl", [
        dict(_call("HumanEval/0#correct", False, "BUG"), explanation="The loop is off by one at the end"),
        dict(_call("HumanEval/0#off_by_one", True, "BUG", line=5, bug_line=5), explanation="Off by one in range"),
    ])
    _write_jsonl(tmp_path / "results/gemini-full-v1/calls.jsonl", [
        dict(_call("HumanEval/0#off_by_one", True, "OK"), reviewer="gemini", explanation="Looks correct"),
    ])
    db = relate.connect(":memory:")
    build(db, tmp_path)
    return db


def test_search_joins_hits_to_the_graph_and_scores_reviewers(tmp_path):
    res = search(_graph(tmp_path), "off by one")
    assert len(res["hits"]) == 2
    hit = next(h for h in res["hits"] if h["is_buggy"])
    assert (hit["reviewer"], hit["verdict"], hit["bug_type"], hit["task"], hit["right"]) == \
        ("ollama", "BUG", "off_by_one", "HumanEval/0", True)
    assert res["by_reviewer"] == [{"reviewer": "ollama", "hits": 2, "right": 1, "wrong": 1, "unjudged": 0}]


def test_search_filters_by_reviewer(tmp_path):
    db = _graph(tmp_path)
    assert search(db, "correct", reviewer="ollama")["hits"] == []
    assert [h["reviewer"] for h in search(db, "correct", reviewer="gemini")["hits"]] == ["gemini"]


def test_search_finds_feedback_reviews_as_unlabeled(tmp_path):
    db = _graph(tmp_path)
    result = ReviewResult(verdict="BUG", line=1, explanation="Off by one in the slice", raw_response="{}",
                          latency_s=1.0)
    row = new_row("def f(x):\n    return x[1:]\n", "", "ollama", "qwen", "neutral", result)
    append_row(row, tmp_path)
    write_rows(db, [row])
    res = search(db, "slice")
    assert [h["right"] for h in res["hits"]] == [None]
    assert res["by_reviewer"][0]["unjudged"] == 1


def test_search_matches_quoted_phrases_as_adjacent_words(tmp_path):  # Relate >= 1.6 fulltext phrase terms
    db = _graph(tmp_path)
    assert len(search(db, '"off by one"')["hits"]) == 2
    assert search(db, '"one by off"')["hits"] == []
    assert len(search(db, '"off by one" AND range')["hits"]) == 1


def test_search_cli_prints_reviewer_stats_and_rejects_bad_queries(tmp_path):
    from typer.testing import CliRunner

    from reviewbench.__main__ import app

    store = tmp_path / "s.rl"
    db = relate.connect(str(store))
    build(db, _graph(tmp_path) and tmp_path)
    db.close()
    out = CliRunner().invoke(app, ["search", "off by one", "--store", str(store)], env={"COLUMNS": "200"})
    assert out.exit_code == 0, out.output
    assert "ollama" in out.output and "Off by one in range" in out.output
    phrase = CliRunner().invoke(app, ["search", '"off by one"', "--store", str(store)], env={"COLUMNS": "200"})
    assert phrase.exit_code == 0 and 'say "off by one":' in phrase.output  # quotes are not doubled in the title
    bad = CliRunner().invoke(app, ["search", "off*", "--store", str(store)])
    assert bad.exit_code == 1 and "wildcards" in bad.output


def test_plain_words_must_all_match_and_explicit_or_still_works(tmp_path):
    db = _graph(tmp_path)  # "The loop is off by one at the end", "Off by one in range", "Looks correct"
    assert len(search(db, "off by one")["hits"]) == 2
    assert len(search(db, "off-by-one range")["hits"]) == 1  # hyphens split into words, all required
    assert len(search(db, "range OR correct")["hits"]) == 2


def test_search_judges_natural_bugs_by_the_manual_adjudication(tmp_path):
    _write_jsonl(tmp_path / "data/natural_mbpp_v1.jsonl", [
        dict(_sample(f"Mbpp/{n}#natural", True, "natural"), writer_model="claude-sonnet-5-5") for n in (1, 2, 3)])
    _write_jsonl(tmp_path / "results/natural-mbpp-v1/calls.jsonl", [
        dict(_call(f"Mbpp/{n}#natural", True, "BUG"), explanation="empty list crashes") for n in (1, 2, 3)])
    (tmp_path / "docs").mkdir()
    (tmp_path / "docs/natural_mbpp_v1_adjudication.json").write_text(json.dumps(
        {"Mbpp/1#natural": "claude_bug", "Mbpp/2#natural": "reference_bug", "Mbpp/3#natural": "arguable"}),
        encoding="utf-8")
    db = relate.connect(":memory:")
    build(db, tmp_path)
    res = search(db, "empty list")
    assert {h["sample"]: h["right"] for h in res["hits"]} == {
        "Mbpp/1#natural": True, "Mbpp/2#natural": False, "Mbpp/3#natural": None}
    assert res["by_reviewer"] == [{"reviewer": "ollama", "hits": 3, "right": 1, "wrong": 1, "unjudged": 1}]


@pytest.mark.parametrize("query", ["", "!!!", "-"])
def test_search_without_words_says_so(tmp_path, query):
    with pytest.raises(ValueError, match="no words"):
        search(_graph(tmp_path), query)


@pytest.mark.parametrize("query", ["foo*", "fo?", "a:b", "C++", "loop~"])
def test_search_rejects_wildcards_and_fields_instead_of_dropping_them(tmp_path, query):
    with pytest.raises(ValueError, match="not supported"):
        search(_graph(tmp_path), query)


def test_search_rejects_an_unknown_reviewer(tmp_path):
    with pytest.raises(ValueError, match="unknown reviewer"):
        search(_graph(tmp_path), "loop", reviewer="nobody")
