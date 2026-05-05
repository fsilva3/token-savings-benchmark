"""Agent tool definitions and dispatchers.

Tools are scoped to a working directory passed in by the runner. Every tool
returns a JSON-serializable dict that becomes the `content` of a tool_result
message back to Claude.
"""

from __future__ import annotations

import shlex
import subprocess
from dataclasses import dataclass, field
from pathlib import Path

from benchmark.graph.backend import GraphBackend

MAX_FILE_BYTES = 200_000
MAX_BASH_BYTES = 50_000
BASH_TIMEOUT_SECS = 60


def base_tool_schemas() -> list[dict]:
    return [
        {
            "name": "list_files",
            "description": "List all files in the working directory (relative paths).",
            "input_schema": {
                "type": "object",
                "properties": {
                    "subdir": {"type": "string", "description": "Optional subdirectory."}
                },
                "required": [],
            },
        },
        {
            "name": "read_file",
            "description": "Read a file's contents as text. Returns at most 200 KB.",
            "input_schema": {
                "type": "object",
                "properties": {"path": {"type": "string"}},
                "required": ["path"],
            },
        },
        {
            "name": "write_file",
            "description": "Write text to a file (overwrites if exists). Creates parent dirs.",
            "input_schema": {
                "type": "object",
                "properties": {
                    "path": {"type": "string"},
                    "content": {"type": "string"},
                },
                "required": ["path", "content"],
            },
        },
        {
            "name": "bash",
            "description": (
                "Run a shell command in the working directory. 60s timeout. "
                "Output truncated to 50 KB. Use this to run tests (e.g., 'pytest -x')."
            ),
            "input_schema": {
                "type": "object",
                "properties": {"command": {"type": "string"}},
                "required": ["command"],
            },
        },
    ]


def graph_tool_schema() -> dict:
    return {
        "name": "get_relevant_context",
        "description": (
            "Return a minimal subgraph of the codebase relevant to a task. "
            "Returns matched terms, impacted file list, and file skeletons "
            "(class/function signatures with line ranges). Call this FIRST to "
            "narrow down which files matter, then use read_file selectively."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "task_description": {
                    "type": "string",
                    "description": "Free-form description of the change you intend to make.",
                },
                "max_depth": {
                    "type": "integer",
                    "description": "BFS depth in the graph (default 2).",
                },
            },
            "required": ["task_description"],
        },
    }


@dataclass
class ToolContext:
    workdir: Path
    use_graph: bool = False
    graph_backend: GraphBackend | None = None
    edited_files: list[str] = field(default_factory=list)

    def rebuild_graph_for_file(self, rel_path: str) -> None:
        """Re-index a single file in the active graph backend after a write."""
        if self.graph_backend is None:
            return
        self.graph_backend.update_file(rel_path)


def _safe_path(ctx: ToolContext, raw: str) -> Path:
    """Resolve a tool-provided path against workdir; refuse escapes."""
    p = (ctx.workdir / raw).resolve()
    workdir_resolved = ctx.workdir.resolve()
    if not str(p).startswith(str(workdir_resolved)):
        raise ValueError(f"Path escapes working directory: {raw}")
    return p


def dispatch(ctx: ToolContext, name: str, args: dict) -> dict:
    """Run a single tool call and return its result dict."""
    try:
        if name == "list_files":
            return _list_files(ctx, args.get("subdir") or "")
        if name == "read_file":
            return _read_file(ctx, args["path"])
        if name == "write_file":
            return _write_file(ctx, args["path"], args["content"])
        if name == "bash":
            return _bash(ctx, args["command"])
        if name == "get_relevant_context":
            return _get_context(ctx, args["task_description"],
                                args.get("max_depth", 2))
        return {"error": f"unknown tool: {name}"}
    except Exception as exc:  # surface tool errors back to the model
        return {"error": f"{type(exc).__name__}: {exc}"}


def _list_files(ctx: ToolContext, subdir: str) -> dict:
    base = _safe_path(ctx, subdir) if subdir else ctx.workdir
    if not base.exists():
        return {"error": f"path does not exist: {subdir}"}
    skip = {"__pycache__", ".venv", "venv", ".git", ".pytest_cache",
            "node_modules", ".code-review-graph"}
    entries: list[str] = []
    for p in sorted(base.rglob("*")):
        if any(part in skip for part in p.parts):
            continue
        if p.is_file():
            entries.append(str(p.relative_to(ctx.workdir)))
    return {"files": entries}


def _read_file(ctx: ToolContext, path: str) -> dict:
    p = _safe_path(ctx, path)
    if not p.exists():
        return {"error": f"file not found: {path}"}
    if p.is_dir():
        return {"error": f"is a directory: {path}"}
    data = p.read_bytes()
    truncated = False
    if len(data) > MAX_FILE_BYTES:
        data = data[:MAX_FILE_BYTES]
        truncated = True
    return {
        "path": path,
        "content": data.decode("utf-8", errors="replace"),
        "truncated": truncated,
    }


def _write_file(ctx: ToolContext, path: str, content: str) -> dict:
    p = _safe_path(ctx, path)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(content)
    rel = str(p.relative_to(ctx.workdir))
    if rel not in ctx.edited_files:
        ctx.edited_files.append(rel)
    if ctx.use_graph:
        ctx.rebuild_graph_for_file(rel)
    return {"path": path, "bytes_written": len(content.encode("utf-8"))}


def _bash(ctx: ToolContext, command: str) -> dict:
    try:
        proc = subprocess.run(
            ["bash", "-lc", command],
            cwd=ctx.workdir,
            capture_output=True,
            timeout=BASH_TIMEOUT_SECS,
        )
    except subprocess.TimeoutExpired:
        return {"error": f"timeout after {BASH_TIMEOUT_SECS}s"}
    out = proc.stdout.decode("utf-8", errors="replace")
    err = proc.stderr.decode("utf-8", errors="replace")
    truncated = False
    combined_len = len(out) + len(err)
    if combined_len > MAX_BASH_BYTES:
        # Trim equally
        budget = MAX_BASH_BYTES // 2
        out = out[:budget]
        err = err[:budget]
        truncated = True
    return {
        "command": command,
        "exit_code": proc.returncode,
        "stdout": out,
        "stderr": err,
        "truncated": truncated,
    }


def _get_context(ctx: ToolContext, task_description: str, max_depth: int) -> dict:
    if ctx.graph_backend is None:
        return {"error": "graph not enabled for this run"}
    # max_depth is honored only by the local backend; upstream uses its own default.
    return ctx.graph_backend.get_relevant_context(task_description)
