"""The four approaches under benchmark."""

from __future__ import annotations

from enum import Enum

from benchmark.caveman import CAVEMAN_SYSTEM_PROMPT


class Approach(str, Enum):
    BASELINE = "baseline"
    CAVEMAN = "caveman"
    GRAPH = "graph"
    CAVEMAN_GRAPH = "caveman_graph"

    @property
    def uses_caveman(self) -> bool:
        return self in (Approach.CAVEMAN, Approach.CAVEMAN_GRAPH)

    @property
    def uses_graph(self) -> bool:
        return self in (Approach.GRAPH, Approach.CAVEMAN_GRAPH)


BASE_AGENT_SYSTEM = """You are a software engineering agent.
You have tools to read files, write files, list directories, and run shell commands in a working directory.
Make the changes required by the user's task. When done, run the test suite to confirm correctness.
Stop when tests pass or when you cannot make further progress.
"""


GRAPH_SYSTEM_PROMPT = (
    "A `get_relevant_context` tool is available. Call it FIRST with the task "
    "description to get a minimal subgraph of the codebase (files, function "
    "signatures, call relationships) relevant to the change. Only read full file "
    "contents when the subgraph is insufficient."
)

# For the claude-code runner the graph is served by the upstream code-review-graph
# MCP server, whose entry-point tool is named get_minimal_context_tool (not
# get_relevant_context). Reference the correct name so Claude actually uses it.
CC_GRAPH_SYSTEM_PROMPT = (
    "A `get_minimal_context_tool` MCP tool is available. Call it FIRST with the "
    "task description to get a compact subgraph of the codebase (files, function "
    "signatures, call relationships) relevant to the change. Only read full file "
    "contents when the subgraph is insufficient."
)


def build_system_prompt(approach: Approach) -> str:
    parts = [BASE_AGENT_SYSTEM]
    if approach.uses_caveman:
        parts.append(CAVEMAN_SYSTEM_PROMPT)
    if approach.uses_graph:
        parts.append(GRAPH_SYSTEM_PROMPT)
    return "\n\n".join(parts)
