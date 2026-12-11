"""`search`: fulltext search over every reviewer explanation, joined to the graph in the same Cypher query.

The fulltext index `review_explanation` (graph build) finds REVIEWED edges by their explanation text; graph hops then
add who said it, about which code, which injected bug type, and whether the verdict was right. So a phrase becomes
evidence: "when a reviewer says *off by one*, how often is it right, and on which bugs?"
"""

import re

SEARCH = """
CALL db.index.fulltext.queryRelationships('review_explanation', $query) YIELD relationship AS r, score
MATCH (v:Reviewer)-[r]->(s:Sample)-[:SOLVES]->(t:Task)
WHERE $reviewer IS NULL OR v.name = $reviewer
OPTIONAL MATCH (s)-[:HAS_BUG]->(b:BugType)
RETURN v.name AS reviewer, r.prompt AS prompt, r.verdict AS verdict, r.explanation AS explanation,
       r.line_hit AS line_hit, s.is_buggy AS is_buggy, s.dataset AS dataset, s.sample_id AS sample,
       t.task_id AS task, b.name AS bug_type, score
ORDER BY score DESC, dataset, sample, reviewer, prompt
"""


def all_words(query: str) -> str:
    """Plain words must all match ("off by one" -> off AND by AND one; hyphens split): the index default is OR, and
    "one" alone matches thousands of unrelated explanations. A query with AND/OR/NOT, quotes or parentheses is
    passed through as written."""
    if re.search(r"\b(AND|OR|NOT)\b|[()\"]", query):
        return query
    return " AND ".join(re.findall(r"\w+", query))


def search(db, query: str, reviewer: str | None = None) -> dict:
    """Every review whose explanation matches `query` (all plain words, or AND/OR as written; no quoted phrases),
    best first, and per reviewer how many of those verdicts were right. Raises ValueError on query syntax Relate
    rejects."""
    try:
        hits = [dict(h) for h in db.execute(SEARCH, {"query": all_words(query), "reviewer": reviewer})]
    except Exception as e:  # relate reports bad fulltext syntax as a generic error: give the user its message
        if "fulltext" in str(e).lower():
            raise ValueError(str(e)) from e
        raise
    stats: dict[str, dict] = {}
    for h in hits:
        h["right"] = None if h["is_buggy"] is None else (h["verdict"] == "BUG") == h["is_buggy"]
        s = stats.setdefault(h["reviewer"], {"reviewer": h["reviewer"], "hits": 0, "right": 0, "wrong": 0,
                                             "unlabeled": 0})
        s["hits"] += 1
        s[{True: "right", False: "wrong", None: "unlabeled"}[h["right"]]] += 1
    return {"hits": hits, "by_reviewer": sorted(stats.values(), key=lambda s: (-s["hits"], s["reviewer"]))}
