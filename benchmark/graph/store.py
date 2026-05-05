"""SQLite-backed graph store with bidirectional BFS for blast-radius queries.

Schema follows the design from tirth8205/code-review-graph but minimal: just nodes,
edges, and a recursive CTE for impact radius.
"""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path

from benchmark.graph.parser import EdgeInfo, NodeInfo

SCHEMA = """
CREATE TABLE IF NOT EXISTS nodes (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    kind TEXT NOT NULL,
    name TEXT NOT NULL,
    qualified_name TEXT UNIQUE NOT NULL,
    file_path TEXT NOT NULL,
    line_start INTEGER NOT NULL,
    line_end INTEGER NOT NULL,
    parent_name TEXT DEFAULT '',
    params TEXT DEFAULT '',
    is_test INTEGER DEFAULT 0,
    extra TEXT DEFAULT '{}'
);
CREATE INDEX IF NOT EXISTS idx_nodes_file ON nodes(file_path);
CREATE INDEX IF NOT EXISTS idx_nodes_kind ON nodes(kind);
CREATE INDEX IF NOT EXISTS idx_nodes_name ON nodes(name);

CREATE TABLE IF NOT EXISTS edges (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    kind TEXT NOT NULL,
    source_qualified TEXT NOT NULL,
    target_qualified TEXT NOT NULL,
    file_path TEXT NOT NULL,
    line INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_edges_source ON edges(source_qualified);
CREATE INDEX IF NOT EXISTS idx_edges_target ON edges(target_qualified);
CREATE INDEX IF NOT EXISTS idx_edges_kind ON edges(kind);
"""


class GraphStore:
    def __init__(self, db_path: Path) -> None:
        self.db_path = db_path
        self.conn = sqlite3.connect(db_path)
        self.conn.row_factory = sqlite3.Row
        self.conn.executescript(SCHEMA)

    def close(self) -> None:
        self.conn.close()

    def upsert_file(self, file_path: str, nodes: list[NodeInfo], edges: list[EdgeInfo]) -> None:
        """Atomically replace all nodes/edges for a single file."""
        with self.conn:
            self.conn.execute("DELETE FROM nodes WHERE file_path = ?", (file_path,))
            self.conn.execute("DELETE FROM edges WHERE file_path = ?", (file_path,))
            for n in nodes:
                self.conn.execute(
                    """INSERT OR REPLACE INTO nodes
                    (kind, name, qualified_name, file_path, line_start, line_end,
                     parent_name, params, is_test, extra)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                    (n.kind, n.name, n.qualified_name, n.file_path, n.line_start,
                     n.line_end, n.parent_name, n.params, int(n.is_test), json.dumps(n.extra)),
                )
            for e in edges:
                self.conn.execute(
                    """INSERT INTO edges
                    (kind, source_qualified, target_qualified, file_path, line)
                    VALUES (?, ?, ?, ?, ?)""",
                    (e.kind, e.source, e.target, e.file_path, e.line),
                )

    def list_files(self) -> list[str]:
        rows = self.conn.execute(
            "SELECT DISTINCT file_path FROM nodes WHERE kind = 'File' ORDER BY file_path"
        ).fetchall()
        return [r["file_path"] for r in rows]

    def get_nodes_by_file(self, file_path: str) -> list[sqlite3.Row]:
        return self.conn.execute(
            "SELECT * FROM nodes WHERE file_path = ? ORDER BY line_start", (file_path,)
        ).fetchall()

    def search_nodes_by_name(self, term: str, limit: int = 20) -> list[sqlite3.Row]:
        like = f"%{term}%"
        return self.conn.execute(
            """SELECT * FROM nodes
            WHERE name LIKE ? AND kind != 'File'
            ORDER BY CASE WHEN name = ? THEN 0 ELSE 1 END, length(name) ASC
            LIMIT ?""",
            (like, term, limit),
        ).fetchall()

    def impact_radius(self, seed_qns: list[str], max_depth: int = 2,
                      max_nodes: int = 500) -> dict:
        """Bidirectional BFS from seed qualified names. Returns dict with
        impacted qualified names (with min depth) and the files they live in.
        """
        if not seed_qns:
            return {"nodes": [], "files": []}
        # Use a temp table for seeds (recursive CTE can't take a list directly)
        with self.conn:
            self.conn.execute("DROP TABLE IF EXISTS _seeds")
            self.conn.execute("CREATE TEMP TABLE _seeds (qn TEXT PRIMARY KEY)")
            self.conn.executemany("INSERT OR IGNORE INTO _seeds VALUES (?)",
                                  [(qn,) for qn in seed_qns])
            cur = self.conn.execute(
                """
                WITH RECURSIVE impacted(node_qn, depth) AS (
                    SELECT qn, 0 FROM _seeds
                    UNION
                    SELECT e.target_qualified, i.depth + 1
                    FROM impacted i
                    JOIN edges e ON e.source_qualified = i.node_qn
                    WHERE i.depth < ?
                    UNION
                    SELECT e.source_qualified, i.depth + 1
                    FROM impacted i
                    JOIN edges e ON e.target_qualified = i.node_qn
                    WHERE i.depth < ?
                )
                SELECT node_qn, MIN(depth) AS min_depth
                FROM impacted
                GROUP BY node_qn
                ORDER BY min_depth
                LIMIT ?
                """,
                (max_depth, max_depth, max_nodes),
            )
            rows = cur.fetchall()

        impacted = [{"qualified_name": r["node_qn"], "depth": r["min_depth"]} for r in rows]

        # Resolve files for each impacted node
        files: set[str] = set()
        for r in rows:
            qn = r["node_qn"]
            res = self.conn.execute(
                "SELECT file_path FROM nodes WHERE qualified_name = ?", (qn,)
            ).fetchone()
            if res is not None:
                files.add(res["file_path"])

        return {"nodes": impacted, "files": sorted(files)}

    def file_skeleton(self, file_path: str) -> dict:
        """Compact summary of one file: classes/functions and their signatures."""
        rows = self.get_nodes_by_file(file_path)
        classes = []
        functions = []
        for r in rows:
            if r["kind"] == "Class":
                classes.append({
                    "name": r["name"],
                    "lines": [r["line_start"], r["line_end"]],
                })
            elif r["kind"] == "Function":
                functions.append({
                    "name": r["name"],
                    "parent": r["parent_name"],
                    "params": r["params"],
                    "lines": [r["line_start"], r["line_end"]],
                    "is_test": bool(r["is_test"]),
                })
        return {"file": file_path, "classes": classes, "functions": functions}
