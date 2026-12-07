import pytest

from reviewbench.route import _f1, paired_pick, rank_candidates


def _row(task, sim, reviewer, prompt="neutral", tp=0, fn=0, fp=0, tn=0, cost=0.0):
    return {"task": task, "sim": sim, "reviewer": reviewer, "prompt": prompt,
            "tp": tp, "fn": fn, "fp": fp, "tn": tn, "cost": cost}


def test_f1_matches_scoring_definition():
    assert _f1(8, 2, 2) == pytest.approx(0.8)
    assert _f1(0, 5, 3) is None  # no true positive: undefined, as scoring.f1


def test_rank_candidates_grows_each_candidate_until_min_calls_and_drops_thin_ones():
    rows = [
        _row("T1", 0.99, "a", tp=1, fn=0, fp=0, tn=1),
        _row("T2", 0.98, "a", tp=1, fn=0, fp=1, tn=0),
        _row("T3", 0.90, "a", tp=0, fn=5, fp=5, tn=0),  # not reached: "a" already has 2 buggy + 2 correct
        _row("T1", 0.99, "b", tp=1, fn=0, fp=0, tn=1),  # "b" never reaches 2 + 2
    ]
    cands = rank_candidates(rows, min_calls=2)
    assert [c["reviewer"] for c in cands] == ["a/neutral"]
    a = cands[0]
    assert (a["n_buggy"], a["n_correct"], a["n_tasks"]) == (2, 2, 2)
    assert a["false_alarm_rate"] == 0.5


def test_shrinkage_stops_a_few_lucky_local_calls_from_winning():
    rows = [_row("T1", 0.99, "lucky", tp=2, fn=0, fp=0, tn=2), _row("T1", 0.99, "solid", tp=2, fn=0, fp=1, tn=1)]
    prior = {"lucky/neutral": {"catch_rate": 0.3, "false_alarm_rate": 0.5},
             "solid/neutral": {"catch_rate": 0.9, "false_alarm_rate": 0.1}}
    assert rank_candidates(rows, 2)[0]["reviewer"] == "lucky/neutral"
    assert rank_candidates(rows, 2, prior, prior_weight=50)[0]["reviewer"] == "solid/neutral"


def _counts(tp, fn, fp, tn, cost=0.0):
    return {"tp": tp, "fn": fn, "fp": fp, "tn": tn, "cost": cost}


def test_paired_pick_compares_only_on_shared_samples():
    # "x/adversarial" looks best overall, but only ran on an easy set; on the samples it shares with the base it
    # is no better, so the base (best neutral) stays.
    totals = {"a/neutral": _counts(70, 30, 10, 90), "b/neutral": _counts(60, 40, 10, 90),
              "x/adversarial": _counts(19, 1, 0, 20)}
    paired = {("a/neutral", "x/adversarial"): {"T1": (_counts(9, 1, 0, 10), _counts(9, 1, 0, 10))},
              ("a/neutral", "b/neutral"): {"T1": (_counts(70, 30, 10, 90), _counts(60, 40, 10, 90))}}
    assert paired_pick(totals, paired, 0.02)[0] == "a/neutral"

    paired[("a/neutral", "x/adversarial")] = {"T1": (_counts(5, 5, 2, 8), _counts(9, 1, 0, 10))}
    name, reason = paired_pick(totals, paired, 0.02)
    assert name == "x/adversarial" and "both reviewed" in reason
    assert paired_pick(totals, paired, 0.02, exclude_task="T1")[0] == "a/neutral"  # held-out task removed
