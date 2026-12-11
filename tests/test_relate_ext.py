import json
import shutil
import subprocess

import pytest
import relate

from reviewbench.config import ROOT
from reviewbench.graph import build
from reviewbench.relate_ext import McpDb, walk


class FakeClient:
    """Records tool calls; with a database, answers them the way the `relate run` host does."""

    def __init__(self, db=None):
        self.db, self.calls = db, []

    def call(self, tool, arguments):
        self.calls.append((tool, arguments))
        if self.db is None:
            return {"rows": [{"c": 7}]} if tool == "read_cypher" else {}
        if tool == "report_output":
            return {}
        rows = [dict(r) for r in self.db.execute(arguments["statement"], arguments.get("parameters") or {})]
        return {"rows": rows} if tool == "read_cypher" else {"created": []}


def test_schema_statements_go_to_update_schema_with_parameters_inlined():
    client = FakeClient()
    db = McpDb(client)
    db.execute("CREATE INDEX FOR (s:Sample) ON (s.key)")
    db.execute("CREATE VECTOR INDEX v FOR (s:Sample) ON (s.e) OPTIONS {indexConfig: {`vector.dimensions`: $dim}}",
               {"dim": 256})
    db.execute("CREATE FULLTEXT INDEX f FOR ()-[r:REVIEWED]-() ON EACH [r.explanation]")
    assert [t for t, _ in client.calls] == ["update_schema"] * 3
    assert client.calls[1][1] == {"statement": "CREATE VECTOR INDEX v FOR (s:Sample) ON (s.e) "
                                               "OPTIONS {indexConfig: {`vector.dimensions`: 256}}"}


def test_writes_are_split_into_chunks_the_host_accepts():
    client = FakeClient()
    McpDb(client).execute("UNWIND $rows AS r CREATE (:W {name: r})", {"rows": list(range(2500)), "x": 1})
    assert [t for t, _ in client.calls] == ["write_cypher"] * 3
    assert [len(a["parameters"]["rows"]) for _, a in client.calls] == [1000, 1000, 500]
    assert all(a["parameters"]["x"] == 1 for _, a in client.calls)
    assert sum((a["parameters"]["rows"] for _, a in client.calls), []) == list(range(2500))


def test_write_chunks_stay_under_the_line_cap():
    client = FakeClient()
    McpDb(client, max_bytes=10_000).execute("UNWIND $rows AS r CREATE (:W {code: r})", {"rows": ["x" * 3000] * 7})
    sizes = [len(json.dumps(a["parameters"]["rows"])) for _, a in client.calls]
    assert [len(a["parameters"]["rows"]) for _, a in client.calls] == [3, 3, 1] and max(sizes) < 10_000


def test_a_write_without_rows_is_one_call_and_reads_answer_rows():
    client = FakeClient()
    db = McpDb(client)
    db.execute("MATCH (s:Sample) CREATE (s)-[:SIMILAR_TO]->(s)", {"keys": None})
    assert db.execute("MATCH (n:Writer) RETURN count(n) AS c").single()["c"] == 7
    assert [t for t, _ in client.calls] == ["write_cypher", "read_cypher"]
    assert client.calls[0][1]["parameters"] == {"keys": None}


@pytest.mark.filterwarnings("ignore:invalid escape sequence:DeprecationWarning")  # in published sample code
def test_build_through_the_mcp_tools_gives_the_same_graph_as_build():
    direct = build(relate.connect(":memory:"), ROOT)
    assert build(McpDb(FakeClient(relate.connect(":memory:"))), ROOT) == direct


@pytest.mark.filterwarnings("ignore:invalid escape sequence:DeprecationWarning")
def test_walk_builds_and_reports_counts_and_starter_queries():
    client = FakeClient(relate.connect(":memory:"))
    walk(client, {})
    tool, report = client.calls[-1]
    assert tool == "report_output"
    assert "15,283 REVIEWED" in report["text"] and "5,045 SIMILAR_TO" in report["text"]
    assert any("queryNodes" in s for s in report["starters"])


@pytest.mark.skipif(shutil.which("relate") is None, reason="relate CLI not installed")
def test_relate_run_reviewbench_builds_the_published_graph(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    subprocess.run(["relate", "extension", "install", "reviewbench", "--from", str(ROOT / "relate-extension")],
                   check=True, capture_output=True, cwd=ROOT)
    store = tmp_path / "ext.rl"
    run = subprocess.run(["relate", "run", "reviewbench", "-d", str(store)], capture_output=True, text=True,
                         cwd=ROOT, timeout=300)
    assert run.returncode == 0, run.stderr
    assert "15,283 REVIEWED" in run.stdout
    out = subprocess.run(["relate", "query", "-d", str(store), "--mode", "csv",
                          "MATCH ()-[r:SIMILAR_TO]->() RETURN count(r) AS n"],
                         capture_output=True, text=True, check=True)
    assert out.stdout.splitlines()[1] == "5045"


@pytest.mark.skipif(shutil.which("sh") is None, reason="needs a POSIX shell")
def test_unix_launcher_starts_the_folder_venv_python_on_the_extension(tmp_path):
    """macOS/Linux launcher: line 2 execs $PWD/.venv/bin/python on the file. Stand-in venv python here."""
    import sys

    bin_dir = tmp_path / ".venv" / "bin"
    bin_dir.mkdir(parents=True)
    (bin_dir / "python").write_text(f'#!/bin/sh\nPYTHONPATH="{ROOT.as_posix()}" exec '
                                    f'"{sys.executable.replace(chr(92), "/")}" "$@"\n', encoding="utf-8", newline="\n")
    (bin_dir / "python").chmod(0o755)
    launcher = (ROOT / "relate-extension" / "unix" / "reviewbench").as_posix()
    run = subprocess.run(["sh", launcher], input="{}\n", capture_output=True, text=True, cwd=tmp_path, timeout=60)
    first = json.loads(run.stdout.splitlines()[0])
    assert first["method"] == "initialize" and first["params"]["clientInfo"]["name"] == "reviewbench"


def test_both_launchers_share_one_manifest_but_their_executable():
    win = json.loads((ROOT / "relate-extension" / "extension.json").read_text(encoding="utf-8"))
    unix = json.loads((ROOT / "relate-extension" / "unix" / "extension.json").read_text(encoding="utf-8"))
    assert {**win, "executable": "reviewbench"} == unix
