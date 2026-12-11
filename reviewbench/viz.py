"""`route --html`: the route decision as an interactive graph (neo4j-viz via Relate's `relate.viz` helper).

Shown: the reviewed file -> the similar tasks route scored the recommended reviewer + prompt on (its own nearest
tasks; the k most similar tasks after the global fallback) -> the samples it reviewed there (and their injected bug
types), with every call it made: green if right (BUG on buggy code, OK on correct code), red if wrong. So the
picture is the evidence behind the recommendation.
"""

from pathlib import Path

VIEW = """
MATCH (v:Reviewer {name: $reviewer})-[r:REVIEWED {prompt: $prompt}]->(s:Sample)-[so:SOLVES]->(t:Task)
WHERE t.task_id IN $tasks
OPTIONAL MATCH (s)-[hb:HAS_BUG]->(b:BugType)
RETURN s, so, t, hb, b, v, r
"""
CAPTIONS = {"Sample": "sample_id", "Task": "task_id", "Reviewer": "name", "BugType": "name"}
RIGHT, WRONG, QUERY = "#2e7d32", "#c62828", "#f9a825"


def route_graph(db, file_name: str, result: dict):
    """neo4j_viz.VisualizationGraph of the route result (needs a recommendation)."""
    from neo4j_viz import Node, Relationship

    from relate.viz import to_visualization_graph

    rec = result["recommendation"]
    shown = rec["tasks"] or result["neighbours"]
    tasks = [n["task"] for n in shown]
    vg = to_visualization_graph(db.execute(VIEW, {"tasks": tasks, "reviewer": rec["reviewer"],
                                                  "prompt": rec["prompt"]}), node_caption=CAPTIONS)
    nodes = {n.id: n for n in vg.nodes}
    for n in vg.nodes:
        n.properties.pop("embedding", None)  # 256 floats per sample: no use on screen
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
                                             properties={"type": "SIMILAR_TO", "similarity": nb["similarity"]}))
    return vg


def write_html(vg, out: Path) -> None:
    out.write_text(vg.render(height="900px").data, encoding="utf-8")
