import json

import relate

from reviewbench.graph import build
from reviewbench.insights import bug_type_catch, html, markdown, real_bug_finders, writer_reviewer
from tests.test_graph import _call, _sample, _write_jsonl


def _graph(tmp_path, store=":memory:"):
    natural = [dict(_sample(f"Mbpp/{n}#natural", True, "natural"), writer_model="claude-sonnet-5-5")
               for n in (16, 17)]
    _write_jsonl(tmp_path / "data/natural_mbpp_v1.jsonl", natural)
    _write_jsonl(tmp_path / "data/samples_v1.jsonl", [_sample("HumanEval/0#off_by_one", True, "off_by_one", 2),
                                                     _sample("HumanEval/1#off_by_one", True, "off_by_one", 2)])
    _write_jsonl(tmp_path / "results/natural-mbpp-v1/calls.jsonl", [
        _call("Mbpp/16#natural", True, "BUG"), _call("Mbpp/17#natural", True, "OK"),
        dict(_call("Mbpp/17#natural", True, "BUG"), reviewer="gemini")])
    _write_jsonl(tmp_path / "results/ollama-full-v1/calls.jsonl", [
        _call("HumanEval/0#off_by_one", True, "BUG", 2, 2), _call("HumanEval/1#off_by_one", True, "OK")])
    (tmp_path / "docs").mkdir()
    (tmp_path / "docs/natural_mbpp_v1_adjudication.json").write_text(
        json.dumps({"Mbpp/16#natural": "claude_bug", "Mbpp/17#natural": "claude_bug"}), encoding="utf-8")
    (tmp_path / "docs/right_reason_review.md").write_text(
        "## Cases\n| sample | Qwen n | Flash n |\n|---|---|---|\n| Mbpp/16 | R | . |\n| Mbpp/17 | . | W |\n",
        encoding="utf-8")
    db = relate.connect(store)
    build(db, tmp_path)
    return db


def test_bug_type_catch_counts_injected_bugs_per_reviewer(tmp_path):
    assert bug_type_catch(_graph(tmp_path)) == [{"reviewer": "ollama", "bug_type": "off_by_one", "n": 2, "caught": 1}]


def test_real_bug_finders_lists_who_flagged_and_who_was_right(tmp_path):
    rows = real_bug_finders(_graph(tmp_path))
    assert [(r["sample"], r["flagged"], r["right"]) for r in rows] == [
        ("Mbpp/17#natural", ["gemini"], []), ("Mbpp/16#natural", ["ollama"], ["ollama"])]


def test_writer_reviewer_counts_real_bugs_flagged_and_right(tmp_path):
    assert writer_reviewer(_graph(tmp_path)) == [
        {"writer": "claude-sonnet-5-5", "reviewer": "gemini", "bugs": 1, "flagged": 1, "right": 0},
        {"writer": "claude-sonnet-5-5", "reviewer": "ollama", "bugs": 2, "flagged": 1, "right": 1}]


def test_markdown_states_the_blind_spot_summary(tmp_path):
    md = markdown(_graph(tmp_path))
    assert "found for the right reason by no reviewer: 1 of 2" in md
    assert "| ollama | 1 |" in md  # only right-reason finder of one real bug


def test_html_shows_the_summary_tiles_and_one_row_per_real_bug(tmp_path):
    page = html(_graph(tmp_path))
    assert page.startswith("<!DOCTYPE html>")
    assert '<div class="n">2</div><div class="l">real writer bugs</div>' in page
    assert '<div class="n">1</div><div class="l">named by no reviewer</div>' in page
    assert page.count('<tr class="bug">') == 2
    assert 'title="ollama named the bug (right reason)"' in page  # Mbpp/16
    assert 'title="gemini flagged BUG, not for the right reason"' in page  # Mbpp/17
    assert 'title="ollama missed it"' in page  # Mbpp/17


def test_html_heatmap_shades_misses_and_escapes_text(tmp_path):
    page = html(_graph(tmp_path))
    assert 'title="ollama, off_by_one: caught 1 of 2, missed 1"' in page
    assert "<script" not in page


def test_graph_insights_cli_writes_the_html_page(tmp_path):
    from typer.testing import CliRunner

    from reviewbench.__main__ import app

    _graph(tmp_path, str(tmp_path / "s.rl")).close()
    result = CliRunner().invoke(app, ["graph", "insights", "--store", str(tmp_path / "s.rl"),
                                      "--out", str(tmp_path / "i.md"), "--html", str(tmp_path / "i.html")])
    assert result.exit_code == 0, result.output
    assert (tmp_path / "i.html").read_text(encoding="utf-8").startswith("<!DOCTYPE html>")
    assert (tmp_path / "i.md").exists()
