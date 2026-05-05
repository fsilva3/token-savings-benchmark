"""Context-selection facade — what the agent's `get_relevant_context` tool calls.

Builds a graph from a fixture repo, then answers queries by combining keyword
search (to find seed nodes) with bidirectional BFS (to expand the blast radius).
"""

from __future__ import annotations

import re
from pathlib import Path

from benchmark.graph.parser import PythonParser, discover_python_files
from benchmark.graph.store import GraphStore

# Words ignored when extracting seed terms from a free-form task description.
_STOPWORDS = {
    "a", "an", "the", "and", "or", "but", "in", "on", "to", "of", "for", "with",
    "from", "by", "as", "is", "are", "was", "were", "be", "been", "being",
    "this", "that", "these", "those", "it", "its", "into", "add", "fix", "bug",
    "feature", "implement", "create", "make", "new", "should", "must", "need",
    "can", "will", "would", "use", "using", "uses", "via", "when", "where",
    "what", "which", "who", "how", "why", "all", "any", "some", "more", "less",
    "test", "tests", "testing", "code", "function", "method", "class",
    "file", "files", "module",
}


def build_graph_for_repo(repo_root: Path, db_path: Path) -> GraphStore:
    """Parse every Python file under repo_root into a fresh SQLite graph."""
    store = GraphStore(db_path)
    parser = PythonParser()
    for py_file in discover_python_files(repo_root):
        nodes, edges = parser.parse_file(py_file, repo_root)
        if nodes:
            store.upsert_file(nodes[0].file_path, nodes, edges)
    return store


def _extract_terms(text: str) -> list[str]:
    """Pull candidate identifier-like terms from prose.

    Keeps:
    - snake_case / camelCase / PascalCase tokens
    - quoted strings (often function names from prose)
    - words >3 chars not in stopwords
    """
    terms: list[str] = []
    # Backtick-quoted identifiers first
    for m in re.findall(r"`([^`]+)`", text):
        terms.append(m.strip())
    # camelCase / snake_case / PascalCase
    for m in re.findall(r"\b[A-Za-z_][A-Za-z0-9_]*\b", text):
        if len(m) <= 2 or m.lower() in _STOPWORDS:
            continue
        terms.append(m)
    # Dedup preserving order
    seen: set[str] = set()
    out: list[str] = []
    for t in terms:
        key = t.lower()
        if key not in seen:
            seen.add(key)
            out.append(t)
    return out


def get_relevant_context(store: GraphStore, task_description: str,
                         max_seeds: int = 8, max_depth: int = 2,
                         max_nodes: int = 200) -> dict:
    """Return a JSON-friendly subgraph relevant to the task description.

    Strategy:
    1. Extract candidate identifier terms from the prose
    2. Find matching nodes by name (keyword search)
    3. Use those as seeds for a bidirectional BFS up to max_depth hops
    4. Return file skeletons (signatures, not bodies) for impacted files
    """
    terms = _extract_terms(task_description)
    seeds: list[str] = []
    matched_terms: list[str] = []
    for term in terms:
        rows = store.search_nodes_by_name(term, limit=3)
        for r in rows:
            if r["qualified_name"] not in seeds:
                seeds.append(r["qualified_name"])
        if rows:
            matched_terms.append(term)
        if len(seeds) >= max_seeds:
            break

    # If no seeds found, fall back to listing all files (degenerate case)
    if not seeds:
        files = store.list_files()
        return {
            "matched_terms": [],
            "seed_qualified_names": [],
            "impacted_files": files,
            "file_skeletons": [store.file_skeleton(f) for f in files[:20]],
            "note": "no name matches; returning top-level file list",
        }

    radius = store.impact_radius(seeds, max_depth=max_depth, max_nodes=max_nodes)
    skeletons = [store.file_skeleton(f) for f in radius["files"]]
    return {
        "matched_terms": matched_terms,
        "seed_qualified_names": seeds,
        "impacted_files": radius["files"],
        "impacted_nodes": radius["nodes"],
        "file_skeletons": skeletons,
    }
