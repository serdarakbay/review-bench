"""Feedback graph: reviews run through the tool (`route --review`, `review-diff`) become graph data.

Each review is one row in data/feedback.jsonl (the source of truth, re-imported by `graph build`) and, at the same
time, nodes in the live store:
    (:Writer {name: 'local'})-[:WROTE]->(:Sample {dataset: 'feedback', is_buggy, code, embedding})
        -[:SOLVES]->(:Task {task_id: 'local/<id>', benchmark: 'local'})
    (:Reviewer)-[:REVIEWED {run_id: 'feedback', verdict, ...}]->(that Sample)
`is_buggy` stays null until `feedback <id> --bug|--ok` sets it. While null, every tp/fn/fp/tn CASE in route gives 0,
so an unconfirmed review is in the graph but counts nowhere; once labeled it counts like a benchmark call.
"""

import hashlib
import json
import os
from datetime import datetime, timezone
from pathlib import Path

from reviewbench.config import ROOT

FEEDBACK_FILE = Path("data/feedback.jsonl")  # relative to the project root
DATASET = "feedback"
WRITER = "local"
BENCHMARK = "local"

WRITE = """
UNWIND $rows AS r
MERGE (w:Writer {name: $writer})
MERGE (v:Reviewer {name: r.reviewer}) ON CREATE SET v.model = r.model
CREATE (t:Task {task_id: $benchmark + '/' + r.id, benchmark: $benchmark, prompt: r.task})
CREATE (w)-[:WROTE]->(s:Sample {key: $dataset + ':' + r.id, sample_id: r.id, dataset: $dataset,
        is_buggy: r.is_buggy, bug_line: null, mutation: null, adjudication: null, code: r.code,
        embedding: r.embedding})-[:SOLVES]->(t)
CREATE (v)-[:REVIEWED {run_id: $dataset, prompt: r.prompt, context: r.context, verdict: r.verdict,
        reported_line: r.line,
        line_hit: null, explanation: r.explanation, cost_usd: r.cost_usd, latency_s: r.latency_s,
        right_reason: null}]->(s)
"""


def new_row(code: str, task: str, reviewer: str, model: str, prompt: str, result, path: str = "",
            context: bool = False) -> dict:
    """One feedback row for a finished review (`result`: ReviewResult); unlabeled (is_buggy None).

    `prompt`: the route candidate's prompt (e.g. "neutral"); `context`: the graph note was added to it. The call
    counts for that candidate either way (the note's measured effect was not significant)."""
    stamp = datetime.now(timezone.utc).isoformat(timespec="seconds")
    row_id = hashlib.sha1(code.encode() + stamp.encode() + os.urandom(8)).hexdigest()[:8]
    return {"id": row_id, "timestamp": stamp, "path": path, "task": task, "code": code, "reviewer": reviewer,
            "model": model, "prompt": prompt, "context": context, "verdict": result.verdict, "line": result.line,
            "explanation": result.explanation, "cost_usd": result.cost_usd, "latency_s": result.latency_s,
            "is_buggy": None}


def read_rows(root: Path = ROOT) -> list[dict]:
    path = root / FEEDBACK_FILE
    if not path.exists():
        return []
    with path.open(encoding="utf-8") as f:
        return [json.loads(line) for line in f if line.strip()]


def _write_file(rows: list[dict], root: Path) -> None:
    path = root / FEEDBACK_FILE
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("".join(json.dumps(r) + "\n" for r in rows), encoding="utf-8", newline="\n")


def append_row(row: dict, root: Path = ROOT) -> None:
    path = root / FEEDBACK_FILE
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8", newline="\n") as f:
        f.write(json.dumps(row) + "\n")


def write_rows(db, rows: list[dict]) -> None:
    """Add feedback rows to a store that already has the benchmark graph (and its vector index)."""
    from reviewbench.graph import embed, link_similar

    if rows:
        db.execute(WRITE, {"rows": [{**r, "embedding": embed(r["code"])} for r in rows], "writer": WRITER,
                           "benchmark": BENCHMARK, "dataset": DATASET})
        link_similar(db, [f"{DATASET}:{r['id']}" for r in rows])


SIMILAR_CODE = """
MATCH (:Sample {key: $key})-[sim:SIMILAR_TO]->(n:Sample)-[:SOLVES]->(t:Task)
OPTIONAL MATCH (n)-[:HAS_BUG]->(b:BugType)
OPTIONAL MATCH (:Reviewer)-[r:REVIEWED]->(n) WHERE r.prompt = 'neutral' AND NOT r.run_id STARTS WITH 'personas'
RETURN n.sample_id AS sample, t.task_id AS task, n.is_buggy AS is_buggy, n.adjudication AS adjudication,
       b.name AS bug_type, sim.score AS score,
       count(r) AS reviews, sum(CASE WHEN r.verdict = 'BUG' THEN 1 ELSE 0 END) AS flagged
ORDER BY score DESC, sample
"""


def similar_samples(db, row_id: str) -> list[dict]:
    """The recorded review's SIMILAR_TO neighbours: what the code is, its injected bug type, and how many reviewers
    (neutral prompt) flagged it."""
    return [dict(r) for r in db.execute(SIMILAR_CODE, {"key": f"{DATASET}:{row_id}"})]


def label(db, row_id: str, is_buggy: bool, root: Path = ROOT) -> dict:
    """Set the team's verdict on a recorded review, in the file and the store; the last label wins."""
    rows = read_rows(root)
    row = next((r for r in rows if r["id"] == row_id), None)
    if row is None:
        raise KeyError(row_id)
    row["is_buggy"] = is_buggy
    _write_file(rows, root)
    db.execute("MATCH (s:Sample {key: $key}) SET s.is_buggy = $b", {"key": f"{DATASET}:{row_id}", "b": is_buggy})
    return row
