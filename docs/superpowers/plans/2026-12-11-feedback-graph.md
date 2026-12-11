# Feedback Graph Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Reviews run through `route --review` / `review-diff` are written into the Relate store; `feedback <id> --bug|--ok` labels them so they count in `route` and appear in the graph note.

**Architecture:** New module `reviewbench/feedback.py` owns `data/feedback.jsonl` (source of truth) and the Cypher that writes feedback rows into the store. `graph build` re-imports the file; the CLI writes the live store at the same time. Reads stay read-only.

**Tech Stack:** Python 3.11, relate (embedded Cypher), typer, pytest.

**Spec:** `docs/superpowers/specs/2026-12-11-feedback-graph-design.md`

## Global Constraints
- Windows paths via `pathlib`; `.venv\Scripts\python.exe -m pytest`.
- Feedback never changes benchmark results: `results/` untouched; `route-backtest` ignores feedback tasks.
- Unlabeled feedback (`is_buggy` null) counts nowhere in tp/fn/fp/tn.
- Relate opened read-write only to write; verified: nodes created after `CREATE VECTOR INDEX` are found by `db.index.vector.queryNodes`.
- No Claude attribution in commits.

## Review Focus
1. `feedback` with an unknown id: clear error, exit 1, file and store unchanged.
2. Re-labeling (`--bug` then `--ok`): last label wins in both file and store.
3. `graph build` with no `data/feedback.jsonl`: graph identical to today.
4. PARSE_ERROR or failed review: nothing recorded.
5. Same code reviewed twice: two records, two ids (no crash on duplicate key).

---

### Task 1: feedback module + graph build import

**Files:**
- Create: `reviewbench/feedback.py`
- Modify: `reviewbench/graph.py` (`build`: import feedback rows after REVIEWED edges, before counts)
- Modify: `reviewbench/route.py` (`QUERY_CODE`: `WHERE t.benchmark <> 'local'`)
- Test: `tests/test_feedback.py`

**Interfaces:**
- Produces:
  - `FEEDBACK_FILE = Path("data/feedback.jsonl")` (relative to root), `DATASET = "feedback"`, `WRITER = "local"`, `BENCHMARK = "local"`
  - `new_row(code: str, task: str, reviewer: str, model: str, prompt: str, result: ReviewResult, path: str = "") -> dict`
    keys: id (8 hex chars, sha1 of code + timestamp + random), timestamp, path, task, code, reviewer, model, prompt,
    verdict, line, explanation, cost_usd, latency_s, is_buggy (None)
  - `read_rows(root: Path = ROOT) -> list[dict]` ([] if file missing)
  - `append_row(row: dict, root: Path = ROOT) -> None`
  - `write_rows(db, rows: list[dict]) -> None`: MERGE `(:Writer {name:'local'})`, MERGE `(:Reviewer {name, model})`
    (set model only on create), CREATE `Task {task_id:'local/<id>', benchmark:'local', prompt: task}`,
    CREATE `Sample {key:'feedback:<id>', sample_id:id, dataset:'feedback', is_buggy, bug_line:null, mutation:null,
    adjudication:null, code, embedding: embed(code)}` with WROTE/SOLVES, CREATE `REVIEWED {run_id:'feedback', prompt,
    verdict, reported_line: line, line_hit:null, explanation, cost_usd, latency_s, right_reason:null}`.
  - `label(db, row_id: str, is_buggy: bool, root: Path = ROOT) -> dict`: rewrites the file with the row's is_buggy,
    `SET s.is_buggy` on `Sample {key:'feedback:<id>'}`; raises `KeyError(row_id)` if unknown (file untouched).

- [ ] **Step 1: Write failing tests** in `tests/test_feedback.py` (reuse `_write_jsonl`, `_sample`, `_call` from `tests/test_graph.py`):
  - `test_unlabeled_feedback_counts_nowhere`: build small graph, `write_rows` one BUG review; `route._totals(db)` equals totals before.
  - `test_label_makes_call_count_and_last_label_wins`: after `label(..., True)` the reviewer's tp rises by 1; after `label(..., False)` tp back, fp +1; file row `is_buggy` is False.
  - `test_label_unknown_id_raises_and_changes_nothing`: `pytest.raises(KeyError)`; file bytes unchanged.
  - `test_graph_build_reimports_feedback_file`: `append_row` then `build(db, tmp_path)`; `MATCH (s:Sample {dataset:'feedback'})` count 1, with `is_buggy` from file.
  - `test_build_without_feedback_file_unchanged`: counts equal `test_build_small_graph` expectations.
  - `test_same_code_twice_gets_two_ids`.
- [ ] **Step 2:** Run `.venv\Scripts\python.exe -m pytest tests/test_feedback.py -v` → FAIL (module missing).
- [ ] **Step 3:** Implement `feedback.py`, the `build` import, and the `QUERY_CODE` filter.
- [ ] **Step 4:** Run full `pytest` → all pass (138 + new).
- [ ] **Step 5:** Commit `Feedback store: reviews written to the graph, labeled by id`.

### Task 2: CLI recording + `feedback` command + graph note

**Files:**
- Modify: `reviewbench/__main__.py` (`_review_and_print` returns `ReviewResult | None`; `route --review` and `review-diff` record; new `feedback` command)
- Modify: `reviewbench/graphctx.py` (team-confirmed bugs in the note)
- Test: `tests/test_feedback.py`, `tests/test_graphctx.py`

**Interfaces:**
- Consumes: Task 1 functions.
- Produces: CLI `python -m reviewbench feedback ID (--bug | --ok) [--store PATH]`; prints the Sample's verdict vs label
  ("reviewer was right / false alarm / missed bug"); exit 1 on unknown id or neither/both flags.
- `graph_context` adds, after the existing sections, `"Bugs your team confirmed in similar code:"` + up to 2 explanations
  from `Sample {dataset:'feedback', is_buggy:true}<-[REVIEWED {verdict:'BUG'}]-`, vector-ranked, same `$task` exclusion.

- [ ] **Step 1: Failing tests:**
  - `test_graph_context_shows_team_confirmed_bug`: feedback row BUG + `label True` → note contains "Bugs your team confirmed" and the explanation; unlabeled → absent.
  - `test_feedback_cli_labels_and_reports` (typer `CliRunner`, `--store` tmp file built with `graph build` logic): exit 0, output contains "reviewer was right"; unknown id → exit 1.
- [ ] **Step 2:** Run them → FAIL.
- [ ] **Step 3:** Implement. Recording: after a non-PARSE_ERROR review, `row = new_row(...)`, `append_row`, open store read-write, `write_rows(db, [row])`, close; print `recorded as <id>: python -m reviewbench feedback <id> --bug|--ok`. `review-diff`: collect rows during the loop (store is read-only then), write after it closes; add an `id` column to the table. Prompt stored = the prompt actually used (`p.name`).
- [ ] **Step 4:** Full `pytest` → pass.
- [ ] **Step 5:** Manual check: `route examples-like scratch file --review` with ollama/gemini-lite, then `feedback <id> --bug`, then `route --context` on similar code shows the team line. Restore `reviewbench.rl` (`git checkout reviewbench.rl`) and delete `data/feedback.jsonl` afterwards so the published store stays clean.
- [ ] **Step 6:** Commit `feedback command: team verdicts count in route and show in the graph note`.
