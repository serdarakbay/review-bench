"""Graph layer: every sample, writer, task, bug type and reviewer call as one Relate (embedded Cypher) store.

Schema:
    (:Writer {name})-[:WROTE]->(:Sample {key, sample_id, dataset, is_buggy, bug_line, mutation, adjudication,
                                         code, embedding})   vector index `sample_embedding` (see embed())
    (:Sample)-[:SOLVES]->(:Task {task_id, benchmark, prompt})
    (:Sample)-[:HAS_BUG]->(:BugType {name})            buggy samples only
    (:Reviewer {name, model})-[:REVIEWED {run_id, prompt, verdict, reported_line, line_hit,
                                          explanation, cost_usd, latency_s, right_reason}]->(:Sample)
    (:Sample)-[:SIMILAR_TO {score}]->(:Sample)        the 5 most similar Samples of other tasks (link_similar)

`sample_id` is unique only inside one dataset (Claude and Gemini both have `Mbpp/6#writer_ok`), so a
Sample is keyed by `dataset:sample_id` and each run is mapped to its dataset explicitly (RUNS).
Smoke runs and the repeatability run (`samples-v2-repeat`) are left out; calls with an `error` too.
"""

import ast
import json
import math
import re
import zlib
from pathlib import Path

from reviewbench.config import ROOT
from reviewbench.feedback import read_rows, write_rows

# run_id -> the samples file it reviewed (checked: each run's sample ids fall in exactly this file)
RUNS = {
    "claude-full-v1": "samples_v1", "gemini-full-v1": "samples_v1", "gemini-lite-full-v1": "samples_v1",
    "gemini-argon-full-v1": "samples_v1", "ollama-full-v1": "samples_v1", "personas-v1": "samples_v1",
    "samples-v2": "samples_v2", "personas-v2-synth": "samples_v2",
    "samples-v3": "samples_v3",
    "natural-plus-v1": "natural_plus_v1", "personas-v2-plus": "natural_plus_v1",
    "natural-mbpp-v1": "natural_mbpp_v1", "personas-v2-mbpp": "natural_mbpp_v1",
    "natural-mbpp-gemini-v1": "natural_mbpp_gemini_v1",
}
ADJUDICATION = {
    "samples_v2": "docs/samples_v2_adjudication.json",
    "natural_plus_v1": "docs/natural_plus_v1_adjudication.json",
    "natural_mbpp_v1": "docs/natural_mbpp_v1_adjudication.json",
    "natural_mbpp_gemini_v1": "docs/natural_mbpp_gemini_v1_adjudication.json",
}
REFERENCE_WRITER = "reference"  # canonical solutions and the mutants injected into them

# --- right-reason grades, parsed from the per-sample tables of docs/right_reason_review.md ---
RIGHT_REASON_DOC = "docs/right_reason_review.md"
GRADES = {"R": "right", "P": "partial", "W": "wrong"}  # "." = no BUG verdict, nothing to grade
# section heading -> (writer, or None if each row names it; reviewer of the ag/ws/vq persona columns)
SECTIONS = {
    "## Cases": ("claude", None),
    "## Personas (Week 5, Claude Sonnet 5.5)": ("claude", "claude"),
    "## Gemini as writer": ("gemini", None),
    "## Personas, Qwen 3.5 9B": (None, "ollama"),
    "## Personas, Gemini 3.5 Flash-Lite": (None, "gemini-lite"),
}
REVIEWER_ABBR = {"Claude": "claude", "Flash": "gemini", "Argon": "gemini-argon", "Lite": "gemini-lite",
                 "Qwen": "ollama"}
PROMPT_ABBR = {"n": "neutral", "a": "adversarial"}
PERSONA_ABBR = {"ag": "persona-agency-code-reviewer", "ws": "persona-wshobson-security-auditor",
                "vq": "persona-voltagent-qa-expert"}
# writer -> benchmark -> dataset of its natural bugs
WRITER_DATASET = {"claude": {"HumanEval": "natural_plus_v1", "Mbpp": "natural_mbpp_v1"},
                  "gemini": {"Mbpp": "natural_mbpp_gemini_v1"}}
# where a graded call lives: the main run, or the persona batch (its neutral re-run, e.g. "Qwen n (same batch)")
MAIN_RUN = {"natural_plus_v1": "natural-plus-v1", "natural_mbpp_v1": "natural-mbpp-v1",
            "natural_mbpp_gemini_v1": "natural-mbpp-gemini-v1"}
PERSONA_RUN = {"natural_plus_v1": "personas-v2-plus", "natural_mbpp_v1": "personas-v2-mbpp",
               "natural_mbpp_gemini_v1": "natural-mbpp-gemini-v1"}


def _column(header: str, persona_reviewer: str | None) -> tuple[str, str] | None:
    """'Claude n' -> ('claude', 'neutral'); 'ag' -> (persona_reviewer, persona); 'sample'/'defect' -> None."""
    words = re.sub(r"\(.*?\)", "", header).split()
    if len(words) == 1 and words[0] in PERSONA_ABBR:
        return persona_reviewer, PERSONA_ABBR[words[0]]
    if len(words) == 2 and words[0] in REVIEWER_ABBR and words[1] in PROMPT_ABBR:
        return REVIEWER_ABBR[words[0]], PROMPT_ABBR[words[1]]
    return None


def _sample_ids(cell: str) -> tuple[list[str], str | None]:
    """'Mbpp/757, 780, 792 (Claude)' -> (['Mbpp/757', 'Mbpp/780', 'Mbpp/792'], 'claude')."""
    m = re.search(r"\((\w+)\)", cell)
    writer = m.group(1).lower() if m else None
    first, *rest = [p.strip() for p in re.sub(r"\(.*?\)", "", cell).split(",")]
    prefix = first.split("/")[0]
    return [first] + [f"{prefix}/{n}" for n in rest], writer


def parse_right_reason(text: str) -> list[dict]:
    """One dict per graded cell: dataset, sample_id, reviewer, prompt, grade, batch ('main' or 'persona')."""
    grades, section, columns = [], None, []
    for line in text.splitlines():
        if line.startswith("## "):
            section = next((v for k, v in SECTIONS.items() if line.startswith(k)), None)
            continue
        if section is None or not line.startswith("|"):
            continue
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        if cells[0].startswith("sample"):
            columns = [_column(c, section[1]) for c in cells]
            continue
        if not re.match(r"(HumanEval|Mbpp)/\d", cells[0]):
            continue  # separator or summary table
        ids, row_writer = _sample_ids(cells[0])
        writer = section[0] or row_writer
        for col, cell in zip(columns, cells):
            if col is None or cell not in GRADES:
                continue
            for task_id in ids:
                grades.append({
                    "dataset": WRITER_DATASET[writer][task_id.split("/")[0]],
                    "sample_id": f"{task_id}#natural", "reviewer": col[0], "prompt": col[1],
                    "grade": GRADES[cell], "batch": "persona" if section[1] else "main",
                })
    return grades


EMBED_DIM = 256


def embed(code: str) -> list[float]:
    """Structural code vector, no model or API key: AST node types, identifiers and parent>child node pairs,
    feature-hashed (crc32, stable across runs, unlike hash()) into EMBED_DIM buckets and L2-normalized.
    String constants (docstrings) are ignored, so the vector reflects code, not prose."""
    v = [0.0] * EMBED_DIM
    for parent in ast.walk(ast.parse(code)):
        feats = [type(parent).__name__]
        for name in ("id", "attr", "arg", "name"):
            if isinstance(getattr(parent, name, None), str):
                feats.append(f"{name}:{getattr(parent, name)}")
        feats += [f"{type(parent).__name__}>{type(c).__name__}" for c in ast.iter_child_nodes(parent)]
        for f in feats:
            v[zlib.crc32(f.encode()) % EMBED_DIM] += 1.0
    norm = math.sqrt(sum(x * x for x in v)) or 1.0
    return [x / norm for x in v]


def _read_jsonl(path: Path) -> list[dict]:
    with path.open(encoding="utf-8") as f:
        return [json.loads(line) for line in f if line.strip()]


def load(root: Path = ROOT) -> tuple[list[dict], list[dict]]:
    """Samples (with dataset, writer, adjudication) and scored calls (with run_id, right_reason)."""
    samples = []
    for dataset in sorted(set(RUNS.values())):
        if not (root / "data" / f"{dataset}.jsonl").exists():
            continue
        adj_path = root / ADJUDICATION[dataset] if dataset in ADJUDICATION else None
        adjudication = json.loads(adj_path.read_text(encoding="utf-8")) if adj_path else {}
        for s in _read_jsonl(root / "data" / f"{dataset}.jsonl"):
            samples.append({**s, "dataset": dataset, "key": f"{dataset}:{s['sample_id']}",
                            "writer": s.get("writer_model", REFERENCE_WRITER),
                            "adjudication": adjudication.get(s["sample_id"])})

    calls = []
    for run_id, dataset in RUNS.items():
        path = root / "results" / run_id / "calls.jsonl"
        if not path.exists():
            continue
        for c in _read_jsonl(path):
            if c.get("error") is None:
                calls.append({**c, "run_id": run_id, "key": f"{dataset}:{c['sample_id']}", "right_reason": None})

    by_call = {(c["run_id"], c["sample_id"], c["reviewer"], c["prompt_name"]): c for c in calls}
    doc = root / RIGHT_REASON_DOC
    for g in parse_right_reason(doc.read_text(encoding="utf-8")) if doc.exists() else []:
        runs = [PERSONA_RUN[g["dataset"]], MAIN_RUN[g["dataset"]]] if g["batch"] == "persona" \
            else [MAIN_RUN[g["dataset"]]]
        call = next((by_call[k] for r in runs if (k := (r, g["sample_id"], g["reviewer"], g["prompt"])) in by_call),
                    None)
        if call is None or call["verdict"] != "BUG":
            raise ValueError(f"right-reason grade without a BUG call: {g}")
        if call["right_reason"] not in (None, g["grade"]):
            raise ValueError(f"conflicting right-reason grades: {g}")
        call["right_reason"] = g["grade"]
    return samples, calls


def _line_hit(c: dict) -> bool | None:
    """Reported line within ±1 of the injected bug line (as scoring.localization); None if not applicable."""
    if not (c["is_buggy"] and c["verdict"] == "BUG" and c.get("bug_line") is not None):
        return None
    return c["reported_line"] is not None and abs(c["reported_line"] - c["bug_line"]) <= 1


# Each Sample -> its k nearest Samples of other tasks, by the vector index (m candidates cover the few samples per task).
SIMILAR = """
MATCH (s:Sample)-[:SOLVES]->(t:Task) WHERE $keys IS NULL OR s.key IN $keys
CALL db.index.vector.queryNodes('sample_embedding', $m, s.embedding) YIELD node, score
MATCH (node)-[:SOLVES]->(t2:Task) WHERE t2 <> t
WITH s, node, score ORDER BY score DESC, node.key
WITH s, collect({n: node, score: score})[0..$k] AS top
UNWIND top AS x
WITH s, x.n AS n, x.score AS score
CREATE (s)-[:SIMILAR_TO {score: score}]->(n)
"""


def link_similar(db, keys: list[str] | None = None, k: int = 5, m: int = 25) -> None:
    """SIMILAR_TO edges from the given Samples (None: all) to their k most similar Samples of other tasks."""
    db.execute(SIMILAR, {"keys": keys, "k": k, "m": m})


def build(db, root: Path = ROOT) -> dict[str, int]:
    """Write the whole graph into an empty Relate database; returns node and relationship counts."""
    samples, calls = load(root)
    tasks = {}
    for s in samples:
        tasks.setdefault(s["task_id"], s["task_prompt"])
    reviewers = {c["reviewer"]: c["model"] for c in calls}

    db.execute("CREATE INDEX FOR (s:Sample) ON (s.key)")
    db.execute("CREATE INDEX FOR (t:Task) ON (t.task_id)")
    db.execute("UNWIND $rows AS r CREATE (:Writer {name: r})", {"rows": sorted({s["writer"] for s in samples})})
    db.execute("UNWIND $rows AS r CREATE (:BugType {name: r})",
               {"rows": sorted({s["bug_type"] for s in samples if s["is_buggy"]})})
    db.execute("UNWIND $rows AS r CREATE (:Reviewer {name: r.name, model: r.model})",
               {"rows": [{"name": n, "model": m} for n, m in sorted(reviewers.items())]})
    db.execute("UNWIND $rows AS r CREATE (:Task {task_id: r.id, benchmark: r.benchmark, prompt: r.prompt})",
               {"rows": [{"id": t, "benchmark": t.split("/")[0], "prompt": p} for t, p in tasks.items()]})
    db.execute(
        "UNWIND $rows AS r "
        "MATCH (w:Writer {name: r.writer}), (t:Task {task_id: r.task_id}) "
        "CREATE (w)-[:WROTE]->(s:Sample {key: r.key, sample_id: r.sample_id, dataset: r.dataset, "
        "is_buggy: r.is_buggy, bug_line: r.bug_line, mutation: r.mutation, adjudication: r.adjudication, "
        "code: r.code, "
        "embedding: r.embedding})-[:SOLVES]->(t)",
        {"rows": [{**{k: s[k] for k in ("writer", "task_id", "key", "sample_id", "dataset", "is_buggy", "bug_line",
                                        "adjudication", "code")}, "mutation": s.get("mutation"),
                   "embedding": embed(s["code"])} for s in samples]})
    db.execute("CREATE VECTOR INDEX sample_embedding FOR (s:Sample) ON (s.embedding) "
               "OPTIONS {indexConfig: {`vector.dimensions`: $dim, `vector.similarity_function`: 'cosine'}}",
               {"dim": EMBED_DIM})
    db.execute("UNWIND $rows AS r MATCH (s:Sample {key: r.key}), (b:BugType {name: r.bug_type}) "
               "CREATE (s)-[:HAS_BUG]->(b)",
               {"rows": [{"key": s["key"], "bug_type": s["bug_type"]} for s in samples if s["is_buggy"]]})
    db.execute(
        "UNWIND $rows AS r MATCH (v:Reviewer {name: r.reviewer}), (s:Sample {key: r.key}) "
        "CREATE (v)-[:REVIEWED {run_id: r.run_id, prompt: r.prompt, verdict: r.verdict, "
        "reported_line: r.reported_line, line_hit: r.line_hit, explanation: r.explanation, "
        "cost_usd: r.cost_usd, latency_s: r.latency_s, right_reason: r.right_reason}]->(s)",
        {"rows": [{"reviewer": c["reviewer"], "key": c["key"], "run_id": c["run_id"], "prompt": c["prompt_name"],
                   "verdict": c["verdict"], "reported_line": c["reported_line"], "line_hit": _line_hit(c),
                   "explanation": c["explanation"], "cost_usd": c["cost_usd"], "latency_s": c["latency_s"],
                   "right_reason": c["right_reason"]} for c in calls]})
    link_similar(db)
    write_rows(db, read_rows(root))  # reviews run through the tool (feedback.py), linked as they are written
    db.execute("CREATE FULLTEXT INDEX review_explanation FOR ()-[r:REVIEWED]-() ON EACH [r.explanation]")  # search.py

    counts = {}
    for label in ("Writer", "Task", "Sample", "BugType", "Reviewer"):
        counts[label] = db.execute(f"MATCH (n:{label}) RETURN count(n) AS c").single()["c"]
    for rel in ("WROTE", "SOLVES", "HAS_BUG", "REVIEWED", "SIMILAR_TO"):
        counts[rel] = db.execute(f"MATCH ()-[r:{rel}]->() RETURN count(r) AS c").single()["c"]
    return counts
