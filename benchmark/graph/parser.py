"""Tree-sitter parser for Python source files.

Extracts NodeInfo (functions, classes, files) and EdgeInfo (CALLS, IMPORTS_FROM,
INHERITS, CONTAINS) from a Python file. Python-only — the benchmark scope.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

import tree_sitter_language_pack as tslp


@dataclass
class NodeInfo:
    kind: str  # "File" | "Class" | "Function"
    name: str
    qualified_name: str
    file_path: str
    line_start: int
    line_end: int
    parent_name: str = ""
    params: str = ""
    is_test: bool = False
    extra: dict = field(default_factory=dict)


@dataclass
class EdgeInfo:
    kind: str  # "CALLS" | "IMPORTS_FROM" | "INHERITS" | "CONTAINS"
    source: str  # qualified name
    target: str  # qualified name (may be bare for unresolved)
    file_path: str
    line: int


def _text(node, src: bytes) -> str:
    return src[node.start_byte:node.end_byte].decode("utf-8", errors="replace")


def _make_qn(file_path: str, parent: str, name: str) -> str:
    if parent:
        return f"{file_path}::{parent}.{name}"
    return f"{file_path}::{name}"


class PythonParser:
    """Parses Python files into nodes + edges using tree-sitter."""

    def __init__(self) -> None:
        self.parser = tslp.get_parser("python")

    def parse_file(self, abs_path: Path, repo_root: Path) -> tuple[list[NodeInfo], list[EdgeInfo]]:
        try:
            src = abs_path.read_bytes()
        except OSError:
            return [], []
        rel_path = str(abs_path.relative_to(repo_root))
        tree = self.parser.parse(src)
        nodes: list[NodeInfo] = []
        edges: list[EdgeInfo] = []

        # File node
        file_node = NodeInfo(
            kind="File",
            name=rel_path,
            qualified_name=rel_path,
            file_path=rel_path,
            line_start=1,
            line_end=tree.root_node.end_point[0] + 1,
        )
        nodes.append(file_node)

        is_test_file = abs_path.name.startswith("test_") or abs_path.name.endswith("_test.py")

        self._walk(tree.root_node, src, rel_path, parent="", is_test_file=is_test_file,
                   nodes=nodes, edges=edges, current_func_qn=None)
        return nodes, edges

    def _walk(self, node, src: bytes, rel_path: str, parent: str, is_test_file: bool,
              nodes: list[NodeInfo], edges: list[EdgeInfo], current_func_qn: str | None) -> None:
        for child in node.children:
            t = child.type
            if t == "import_statement" or t == "import_from_statement":
                self._handle_import(child, src, rel_path, edges)
            elif t == "class_definition":
                cls_name_node = child.child_by_field_name("name")
                if cls_name_node is None:
                    continue
                cls_name = _text(cls_name_node, src)
                cls_qn = _make_qn(rel_path, parent, cls_name)
                cls_node = NodeInfo(
                    kind="Class",
                    name=cls_name,
                    qualified_name=cls_qn,
                    file_path=rel_path,
                    line_start=child.start_point[0] + 1,
                    line_end=child.end_point[0] + 1,
                    parent_name=parent,
                )
                nodes.append(cls_node)
                edges.append(EdgeInfo("CONTAINS", source=rel_path, target=cls_qn,
                                      file_path=rel_path, line=cls_node.line_start))
                # Inheritance
                superclasses = child.child_by_field_name("superclasses")
                if superclasses is not None:
                    for sup in superclasses.named_children:
                        sup_text = _text(sup, src).split("(")[0].strip()
                        if sup_text:
                            edges.append(EdgeInfo("INHERITS", source=cls_qn, target=sup_text,
                                                  file_path=rel_path, line=child.start_point[0] + 1))
                body = child.child_by_field_name("body")
                if body is not None:
                    self._walk(body, src, rel_path, parent=cls_name, is_test_file=is_test_file,
                               nodes=nodes, edges=edges, current_func_qn=None)
            elif t == "function_definition":
                fn_name_node = child.child_by_field_name("name")
                if fn_name_node is None:
                    continue
                fn_name = _text(fn_name_node, src)
                fn_qn = _make_qn(rel_path, parent, fn_name)
                params_node = child.child_by_field_name("parameters")
                params = _text(params_node, src) if params_node else "()"
                is_test = is_test_file and fn_name.startswith("test_")
                fn_node = NodeInfo(
                    kind="Function",
                    name=fn_name,
                    qualified_name=fn_qn,
                    file_path=rel_path,
                    line_start=child.start_point[0] + 1,
                    line_end=child.end_point[0] + 1,
                    parent_name=parent,
                    params=params,
                    is_test=is_test,
                )
                nodes.append(fn_node)
                container = _make_qn(rel_path, "", parent) if parent else rel_path
                edges.append(EdgeInfo("CONTAINS", source=container, target=fn_qn,
                                      file_path=rel_path, line=fn_node.line_start))
                body = child.child_by_field_name("body")
                if body is not None:
                    # Inside a function: collect calls under this function's qn
                    self._walk(body, src, rel_path, parent=parent, is_test_file=is_test_file,
                               nodes=nodes, edges=edges, current_func_qn=fn_qn)
            elif t == "call":
                if current_func_qn is not None:
                    target = self._call_target(child, src)
                    if target:
                        edges.append(EdgeInfo("CALLS", source=current_func_qn, target=target,
                                              file_path=rel_path, line=child.start_point[0] + 1))
                # Recurse to find nested calls (e.g., args containing calls)
                self._walk(child, src, rel_path, parent=parent, is_test_file=is_test_file,
                           nodes=nodes, edges=edges, current_func_qn=current_func_qn)
            else:
                self._walk(child, src, rel_path, parent=parent, is_test_file=is_test_file,
                           nodes=nodes, edges=edges, current_func_qn=current_func_qn)

    def _call_target(self, call_node, src: bytes) -> str:
        fn_node = call_node.child_by_field_name("function")
        if fn_node is None:
            return ""
        text = _text(fn_node, src)
        # Take only the dotted name; strip any parentheses or args inside
        return text.strip().split("(")[0]

    def _handle_import(self, node, src: bytes, rel_path: str, edges: list[EdgeInfo]) -> None:
        # Best-effort: record import target as bare module name
        text = _text(node, src).strip()
        line = node.start_point[0] + 1
        if text.startswith("from "):
            # from X import Y, Z
            try:
                parts = text.split()
                module = parts[1]
                edges.append(EdgeInfo("IMPORTS_FROM", source=rel_path, target=module,
                                      file_path=rel_path, line=line))
            except IndexError:
                return
        elif text.startswith("import "):
            for mod in text[len("import "):].split(","):
                mod = mod.strip().split(" as ")[0].strip()
                if mod:
                    edges.append(EdgeInfo("IMPORTS_FROM", source=rel_path, target=mod,
                                          file_path=rel_path, line=line))


def discover_python_files(repo_root: Path) -> list[Path]:
    """List .py files under repo_root, skipping common ignore dirs."""
    skip = {"__pycache__", ".venv", "venv", ".git", ".pytest_cache", "node_modules",
            "dist", "build", ".code-review-graph"}
    out: list[Path] = []
    for p in repo_root.rglob("*.py"):
        if any(part in skip for part in p.parts):
            continue
        out.append(p)
    return sorted(out)
