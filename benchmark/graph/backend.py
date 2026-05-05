"""Graph backend abstraction.

Two interchangeable implementations of the same `GraphBackend` interface:

- LocalBackend  — our minimal Tree-sitter + SQLite + BFS implementation
- UpstreamBackend — wraps the `code-review-graph` package as it ships on PyPI

Both expose `build(workdir)` and `get_relevant_context(task_description)`.
The runner picks one via `--graph-impl=local|upstream`.
"""

from __future__ import annotations

import subprocess
from abc import ABC, abstractmethod
from pathlib import Path

from benchmark.graph.context import build_graph_for_repo, get_relevant_context
from benchmark.graph.store import GraphStore


class GraphBackend(ABC):
    name: str

    @abstractmethod
    def build(self, workdir: Path) -> None:
        """Build the graph for the codebase at workdir. Idempotent."""

    @abstractmethod
    def get_relevant_context(self, task_description: str) -> dict:
        """Return a JSON-serializable subgraph relevant to the task."""

    def update_file(self, rel_path: str) -> None:
        """Optional: re-index a single file after the agent writes to it.

        Default: rebuild from scratch. Subclasses can override for efficiency.
        """
        if self._workdir is not None:
            self.build(self._workdir)

    _workdir: Path | None = None


class LocalBackend(GraphBackend):
    """Our minimal in-tree implementation."""
    name = "local"

    def __init__(self, db_path: Path) -> None:
        self.db_path = db_path
        self.store: GraphStore | None = None
        self._workdir = None

    def build(self, workdir: Path) -> None:
        self._workdir = workdir
        if self.store is not None:
            self.store.close()
        self.store = build_graph_for_repo(workdir, self.db_path)

    def get_relevant_context(self, task_description: str) -> dict:
        if self.store is None:
            return {"error": "graph not built"}
        return get_relevant_context(self.store, task_description)

    def update_file(self, rel_path: str) -> None:
        if self.store is None or self._workdir is None:
            return
        if not rel_path.endswith(".py"):
            return
        from benchmark.graph.parser import PythonParser
        abs_path = (self._workdir / rel_path).resolve()
        if not abs_path.exists():
            return
        nodes, edges = PythonParser().parse_file(abs_path, self._workdir)
        if nodes:
            self.store.upsert_file(nodes[0].file_path, nodes, edges)


class UpstreamBackend(GraphBackend):
    """Wraps the actual `code-review-graph` package from PyPI.

    Builds the graph via `build_or_update_graph(full_rebuild=True)`, then answers
    `get_relevant_context(task)` by combining `semantic_search_nodes` (to find
    seed nodes by name) with `get_impact_radius` (to expand via blast-radius BFS).
    Requires a git repository at workdir root — we initialize one if absent.
    """
    name = "upstream"

    def __init__(self) -> None:
        self._workdir: Path | None = None
        self._max_seed_files = 5
        self._max_depth = 2
        self._max_results = 200

    def _ensure_git(self, workdir: Path) -> None:
        """code-review-graph validates that workdir is a project root via .git
        or .code-review-graph. Initialize a git repo if neither exists.
        """
        if (workdir / ".git").exists() or (workdir / ".code-review-graph").exists():
            return
        env_args = ["-c", "user.email=bench@local", "-c", "user.name=bench"]
        subprocess.run(["git", "init", "-q"], cwd=workdir, check=True)
        subprocess.run(["git", *env_args, "add", "-A"], cwd=workdir, check=True)
        subprocess.run(["git", *env_args, "commit", "-q", "--allow-empty",
                        "-m", "bench-init"], cwd=workdir, check=True)

    def build(self, workdir: Path) -> None:
        from code_review_graph.tools.build import build_or_update_graph
        self._workdir = workdir
        self._ensure_git(workdir)
        build_or_update_graph(full_rebuild=True, repo_root=str(workdir),
                              postprocess="minimal")

    def get_relevant_context(self, task_description: str) -> dict:
        if self._workdir is None:
            return {"error": "graph not built"}
        from code_review_graph.tools.query import (
            get_impact_radius,
            semantic_search_nodes,
        )
        from benchmark.graph.context import _extract_terms

        # Upstream's keyword search expects short terms, not full sentences.
        # Tokenize the task description into identifier-like terms first.
        terms = _extract_terms(task_description)
        wd_str = str(self._workdir)
        seed_files: list[str] = []
        seed_nodes: list[dict] = []
        matched_terms: list[str] = []

        for term in terms:
            if len(seed_files) >= self._max_seed_files:
                break
            search = semantic_search_nodes(
                term, repo_root=str(self._workdir),
                limit=3, detail_level="minimal",
            )
            results = search.get("results", []) or []
            if results:
                matched_terms.append(term)
            for n in results:
                fp = n.get("file_path", "")
                rel = fp[len(wd_str):].lstrip("/") if fp.startswith(wd_str) else fp
                seed_nodes.append({
                    "name": n.get("name"),
                    "kind": n.get("kind"),
                    "file_path": rel,
                    "score": n.get("score"),
                    "term": term,
                })
                if rel and rel not in seed_files:
                    seed_files.append(rel)

        if not seed_files:
            return {
                "backend": "upstream",
                "matched_terms": matched_terms,
                "seed_nodes": [],
                "impacted_files": [],
                "note": "upstream search returned no matches",
            }

        radius = get_impact_radius(
            changed_files=seed_files, max_depth=self._max_depth,
            max_results=self._max_results, repo_root=str(self._workdir),
            detail_level="standard",
        )

        # Normalize impacted files to repo-relative paths.
        # detail_level=standard returns changed_nodes + impacted_nodes; each node
        # has a file_path (absolute). Seed files are also included by walking the
        # changed_nodes list. We always start the impacted set with the seeds
        # so the agent at minimum knows which files matched.
        impacted: list[str] = list(seed_files)
        for key in ("changed_nodes", "impacted_nodes"):
            for node in radius.get(key) or []:
                fp = node.get("file_path") or ""
                if fp.startswith(wd_str):
                    fp = fp[len(wd_str):].lstrip("/")
                if fp and fp not in impacted:
                    impacted.append(fp)

        return {
            "backend": "upstream",
            "matched_terms": matched_terms,
            "seed_nodes": seed_nodes,
            "seed_files": seed_files,
            "impacted_files": impacted,
            "upstream_summary": radius.get("summary"),
        }


def make_backend(impl: str, db_path: Path | None = None) -> GraphBackend:
    if impl == "local":
        if db_path is None:
            raise ValueError("local backend requires db_path")
        return LocalBackend(db_path)
    if impl == "upstream":
        return UpstreamBackend()
    raise ValueError(f"unknown graph impl: {impl}")
