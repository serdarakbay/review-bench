import pytest
from mcp.server.mcpserver.exceptions import ToolError

from reviewbench.mcp_server import recommend_reviewer, similar_bugs

CODE = "def max_gap(xs):\n    ys = sorted(xs)\n    best = 0\n    for i in range(len(ys) - 2):\n" \
       "        best = max(best, ys[i + 1] - ys[i])\n    return best\n"


def test_recommend_reviewer_reads_the_committed_store_and_stays_short():
    out = recommend_reviewer(CODE)
    assert out["recommendation"]["reviewer"] and "tasks" not in out["recommendation"]
    assert 0 < len(out["candidates"]) <= 5 and all("tasks" not in c for c in out["candidates"])
    assert out["similar_tasks"] and out["bug_types_in_similar_tasks"]


def test_similar_bugs_and_invalid_code():
    assert "Bugs injected into similar functions:" in similar_bugs(CODE)
    with pytest.raises(ToolError, match="not valid Python"):
        recommend_reviewer("def f(:")
