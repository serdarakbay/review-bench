"""`graph query`: named Cypher files in queries/ (adding a .cypher file adds a query), or raw Cypher.

Each file starts with a `// description` line. The store is opened read-only, so Relate refuses any write.
"""

from pathlib import Path

from reviewbench.config import ROOT

QUERIES_DIR = ROOT / "queries"


def available(folder: Path = QUERIES_DIR) -> dict[str, str]:
    """Query name (file stem) -> description (its first `//` line)."""
    out = {}
    for path in sorted(folder.glob("*.cypher")):
        first = path.read_text(encoding="utf-8").splitlines()[0]
        out[path.stem] = first.removeprefix("//").strip()
    return out


def resolve(text: str, folder: Path = QUERIES_DIR) -> str:
    """The Cypher of a named query, or `text` itself when no query has that name."""
    if text in available(folder):
        return (folder / f"{text}.cypher").read_text(encoding="utf-8")
    return text


def run(db, cypher: str) -> list[dict]:
    return [dict(r) for r in db.execute(cypher)]
