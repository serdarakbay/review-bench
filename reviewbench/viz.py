"""`route --html`: the route decision as an interactive graph (neo4j-viz via Relate's `relate.viz` helper).

Shown: the reviewed file -> the similar tasks route scored the recommended reviewer + prompt on (its own nearest
tasks; the k most similar tasks after the global fallback) -> the samples it reviewed there (and their injected bug
types), with every call it made: green if right (BUG on buggy code, OK on correct code), red if wrong. So the
picture is the evidence behind the recommendation. Bugs the team confirmed in similar code (feedback.py, top 2 by
vector similarity, any reviewer) are added in their own color, as in the graph note.
"""

from pathlib import Path

VIEW = """
MATCH (v:Reviewer {name: $reviewer})-[r:REVIEWED {prompt: $prompt}]->(s:Sample)-[so:SOLVES]->(t:Task)
WHERE t.task_id IN $tasks
OPTIONAL MATCH (s)-[hb:HAS_BUG]->(b:BugType)
RETURN s, so, t, hb, b, v, r
UNION
MATCH (v:Reviewer)-[r:REVIEWED]->(s:Sample {dataset: 'feedback'})-[so:SOLVES]->(t:Task)
WHERE t.task_id IN $team AND s.is_buggy IS NOT NULL
OPTIONAL MATCH (s)-[hb:HAS_BUG]->(b:BugType)
RETURN s, so, t, hb, b, v, r
"""
TEAM_TASKS = """
CALL db.index.vector.queryNodes('sample_embedding', $n, $vector) YIELD node, score
WHERE node.dataset = 'feedback' AND node.is_buggy = true
MATCH (node)-[:SOLVES]->(t:Task)
RETURN t.task_id AS task, score AS similarity ORDER BY similarity DESC, task LIMIT $k
"""
CAPTIONS = {"Sample": "sample_id", "Task": "task_id", "Reviewer": "name", "BugType": "name"}
RIGHT, WRONG, QUERY, TEAM = "#2e7d32", "#c62828", "#f9a825", "#00897b"


def route_graph(db, file_name: str, result: dict, code: str | None = None, n_team: int = 2):
    """neo4j_viz.VisualizationGraph of the route result (needs a recommendation)."""
    from neo4j_viz import Node, Relationship

    from relate.viz import to_visualization_graph

    rec = result["recommendation"]
    shown = list(rec["tasks"] or result["neighbours"])
    team = []
    if code is not None:
        from reviewbench.graph import embed

        n = db.execute("MATCH (s:Sample) RETURN count(s) AS n").single()["n"]
        team = [dict(t) for t in db.execute(TEAM_TASKS, {"n": n, "vector": embed(code), "k": n_team})]
    shown += [t for t in team if t["task"] not in {s["task"] for s in shown}]
    tasks = [n["task"] for n in shown]
    vg = to_visualization_graph(db.execute(VIEW, {"tasks": tasks, "reviewer": rec["reviewer"],
                                                  "prompt": rec["prompt"], "team": [t["task"] for t in team]}),
                                node_caption=CAPTIONS)
    nodes = {n.id: n for n in vg.nodes}
    for n in vg.nodes:
        n.properties.pop("embedding", None)  # 256 floats per sample: no use on screen
        if n.properties.get("dataset") == "feedback":  # a review the team labeled (feedback.py)
            n.color, n.caption = TEAM, f"team: {({True: 'BUG', False: 'OK'}).get(n.properties['is_buggy'], '?')}"
    for r in vg.relationships:
        if r.properties["type"] == "REVIEWED":
            right = (r.properties["verdict"] == "BUG") == nodes[r.target].properties["is_buggy"]
            r.color, r.caption, r.width = (RIGHT if right else WRONG), r.properties["verdict"], 2
    task_ids = {n.properties.get("task_id"): n.id for n in vg.nodes if "Task" in n.properties["labels"]}
    vg.nodes.append(Node(id="query", caption=file_name, color=QUERY, size=40,
                         properties={"labels": ["File"], "file": file_name}))
    for i, nb in enumerate(n for n in shown if n["task"] in task_ids):
        vg.relationships.append(Relationship(id=f"similar-{i}", source="query", target=task_ids[nb["task"]],
                                             caption=f"{nb['similarity']:.3f}", color=QUERY,
                                             properties={"type": "SIMILAR_TASK", "similarity": nb["similarity"]}))
    return vg


def write_html(vg, out: Path) -> None:
    out.write_text(vg.render(height="900px").data, encoding="utf-8")
