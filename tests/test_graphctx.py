import relate

from reviewbench.graph import build
from reviewbench.graphctx import graph_context
from reviewbench.reviewers.base import Prompt
from tests.test_graph import _call, _sample, _write_jsonl

CODE = "def f(xs):\n    total = 0\n    for i in range(len(xs)):\n        total += xs[i]\n    return total\n"


def _mutant(task, mutation):
    return {**_sample(f"{task}#off_by_one", True, "off_by_one", 3), "code": CODE, "mutation": mutation}


def test_graph_context_excludes_own_task_and_keeps_right_reason_catches(tmp_path):
    _write_jsonl(tmp_path / "data/samples_v1.jsonl", [_mutant("HumanEval/0", "own task"),
                                                      _mutant("HumanEval/1", "range stop: 'n' -> 'n - 1'")])
    _write_jsonl(tmp_path / "results/ollama-full-v1/calls.jsonl", [
        dict(_call("HumanEval/1#off_by_one", True, "BUG", line=3, bug_line=3), explanation="stops one early"),
        dict(_call("HumanEval/0#off_by_one", True, "BUG", line=3, bug_line=3), explanation="leaked answer"),
    ])
    db = relate.connect(":memory:")
    build(db, tmp_path)
    ctx = graph_context(db, CODE, exclude_task="HumanEval/0")
    assert "off_by_one: range stop: 'n' -> 'n - 1'" in ctx
    assert "stops one early" in ctx
    assert "own task" not in ctx and "leaked answer" not in ctx


def test_graphctx_prompt_is_neutral_plus_context():
    neutral, ctx = Prompt.load("neutral_v1"), Prompt.load("graphctx_v1")
    rendered = ctx.render("Sum a list.", "x = 1\n", "- off_by_one: example")
    assert "- off_by_one: example" in rendered
    assert neutral.render("Sum a list.", "x = 1\n", "- ignored") == neutral.render("Sum a list.", "x = 1\n")
    assert rendered.replace(rendered[rendered.index("Notes from"):rendered.index("Review this code")], "") \
        == neutral.render("Sum a list.", "x = 1\n")


def test_with_context_turns_neutral_into_graphctx_and_keeps_other_prompts_intact():
    from reviewbench.graphctx import with_context

    assert with_context(Prompt.load("neutral_v1")).template == Prompt.load("graphctx_v1").template
    adv = with_context(Prompt.load("adversarial_v1"))
    assert adv.name == "adversarial+graphctx"
    assert adv.render("t", "x = 1\n", "").count("Notes from") == 1
    assert adv.template.replace(adv.template[adv.template.index("Notes from"):adv.template.index("This code may")], "") \
        == Prompt.load("adversarial_v1").template
    persona = with_context(Prompt.load("persona-agency-code-reviewer_v1"))
    assert persona.system == Prompt.load("persona-agency-code-reviewer_v1").system
