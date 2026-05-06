"""Agentic loops instrumented for token capture.

Two interchangeable agent implementations (selected by `--runner`):
- SDKAgent — uses the Anthropic Python SDK directly (requires ANTHROPIC_API_KEY,
  pay-per-token). Fully self-contained tool dispatch via benchmark/tools.py.
- ClaudeCodeAgent — spawns the `claude` CLI in non-interactive mode (uses the
  user's logged-in subscription via keychain OAuth). Tools are Claude Code's
  built-in ones; per-approach behavior is configured via CLI flags
  (--mcp-config, --append-system-prompt, --disable-slash-commands).

Both produce a RunResult with the same shape so the runner/analyzer don't care
which agent ran.
"""

from __future__ import annotations

import json
import time
from dataclasses import dataclass, field
from pathlib import Path

import anthropic

from benchmark.approaches import Approach, build_system_prompt
from benchmark.caveman import apply_caveman_to_user_message
from benchmark.graph.backend import GraphBackend
from benchmark.tools import (
    ToolContext,
    base_tool_schemas,
    dispatch,
    graph_tool_schema,
)

DEFAULT_MODEL = "claude-opus-4-7"
MAX_TURNS = 40
MAX_OUTPUT_TOKENS = 4096


@dataclass
class TurnUsage:
    turn: int
    input_tokens: int
    output_tokens: int
    cache_read_input_tokens: int = 0
    cache_creation_input_tokens: int = 0
    stop_reason: str = ""
    tool_calls: list[str] = field(default_factory=list)


@dataclass
class RunResult:
    task_id: str
    approach: str
    model: str
    success: bool | None
    turns: list[TurnUsage]
    edited_files: list[str]
    elapsed_seconds: float
    runner: str = "sdk"
    total_cost_usd: float = 0.0
    graph_build_seconds: float = 0.0
    error: str = ""

    @property
    def total_input_tokens(self) -> int:
        return sum(t.input_tokens for t in self.turns)

    @property
    def total_output_tokens(self) -> int:
        return sum(t.output_tokens for t in self.turns)

    @property
    def total_cache_read_tokens(self) -> int:
        return sum(t.cache_read_input_tokens for t in self.turns)

    @property
    def total_cache_creation_tokens(self) -> int:
        return sum(t.cache_creation_input_tokens for t in self.turns)

    @property
    def num_turns(self) -> int:
        return len(self.turns)

    def to_dict(self) -> dict:
        return {
            "task_id": self.task_id,
            "approach": self.approach,
            "runner": self.runner,
            "model": self.model,
            "success": self.success,
            "num_turns": self.num_turns,
            "total_input_tokens": self.total_input_tokens,
            "total_output_tokens": self.total_output_tokens,
            "total_cache_read_tokens": self.total_cache_read_tokens,
            "total_cache_creation_tokens": self.total_cache_creation_tokens,
            "total_cost_usd": round(self.total_cost_usd, 6),
            "elapsed_seconds": round(self.elapsed_seconds, 2),
            "graph_build_seconds": round(self.graph_build_seconds, 2),
            "edited_files": self.edited_files,
            "turns": [t.__dict__ for t in self.turns],
            "error": self.error,
        }


class SDKAgent:
    def __init__(
        self,
        approach: Approach,
        task_id: str,
        task_description: str,
        workdir: Path,
        graph_backend: GraphBackend | None = None,
        model: str = DEFAULT_MODEL,
        client: anthropic.Anthropic | None = None,
    ) -> None:
        self.approach = approach
        self.task_id = task_id
        self.task_description = task_description
        self.workdir = workdir
        self.model = model
        self.client = client or anthropic.Anthropic()
        self.tool_ctx = ToolContext(
            workdir=workdir,
            use_graph=approach.uses_graph,
            graph_backend=graph_backend if approach.uses_graph else None,
        )

    def _tool_schemas(self) -> list[dict]:
        schemas = base_tool_schemas()
        if self.approach.uses_graph:
            schemas.insert(0, graph_tool_schema())
        return schemas

    def _user_content(self, raw: str) -> str:
        if self.approach.uses_caveman:
            return apply_caveman_to_user_message(raw)
        return raw

    def run(self) -> RunResult:
        start = time.monotonic()
        system = build_system_prompt(self.approach)
        tools = self._tool_schemas()
        messages: list[dict] = [
            {"role": "user", "content": self._user_content(self.task_description)}
        ]
        turns: list[TurnUsage] = []
        error = ""

        for turn_idx in range(1, MAX_TURNS + 1):
            try:
                resp = self.client.messages.create(
                    model=self.model,
                    max_tokens=MAX_OUTPUT_TOKENS,
                    system=system,
                    tools=tools,
                    messages=messages,
                )
            except Exception as exc:
                error = f"api_error: {type(exc).__name__}: {exc}"
                break

            usage = resp.usage
            tool_calls_in_turn: list[str] = []

            # Append assistant message to history
            messages.append({"role": "assistant", "content": resp.content})

            if resp.stop_reason == "tool_use":
                # Build tool_result blocks for every tool_use block
                tool_results: list[dict] = []
                for block in resp.content:
                    if block.type == "tool_use":
                        tool_calls_in_turn.append(block.name)
                        result = dispatch(self.tool_ctx, block.name, block.input or {})
                        tool_results.append({
                            "type": "tool_result",
                            "tool_use_id": block.id,
                            "content": json.dumps(result)[:MAX_OUTPUT_TOKENS * 4],
                        })
                messages.append({"role": "user", "content": tool_results})
            elif resp.stop_reason in ("end_turn", "stop_sequence"):
                turns.append(TurnUsage(
                    turn=turn_idx,
                    input_tokens=usage.input_tokens,
                    output_tokens=usage.output_tokens,
                    cache_read_input_tokens=getattr(usage, "cache_read_input_tokens", 0) or 0,
                    cache_creation_input_tokens=getattr(usage, "cache_creation_input_tokens", 0) or 0,
                    stop_reason=resp.stop_reason,
                    tool_calls=tool_calls_in_turn,
                ))
                break
            elif resp.stop_reason == "max_tokens":
                # Continue — push a user nudge to keep going
                messages.append({"role": "user",
                                 "content": self._user_content("Continue.")})
            else:
                error = f"unexpected stop_reason: {resp.stop_reason}"
                turns.append(TurnUsage(
                    turn=turn_idx,
                    input_tokens=usage.input_tokens,
                    output_tokens=usage.output_tokens,
                    cache_read_input_tokens=getattr(usage, "cache_read_input_tokens", 0) or 0,
                    cache_creation_input_tokens=getattr(usage, "cache_creation_input_tokens", 0) or 0,
                    stop_reason=resp.stop_reason,
                    tool_calls=tool_calls_in_turn,
                ))
                break

            turns.append(TurnUsage(
                turn=turn_idx,
                input_tokens=usage.input_tokens,
                output_tokens=usage.output_tokens,
                cache_read_input_tokens=getattr(usage, "cache_read_input_tokens", 0) or 0,
                cache_creation_input_tokens=getattr(usage, "cache_creation_input_tokens", 0) or 0,
                stop_reason=resp.stop_reason,
                tool_calls=tool_calls_in_turn,
            ))
        else:
            error = f"hit MAX_TURNS={MAX_TURNS}"

        elapsed = time.monotonic() - start
        return RunResult(
            task_id=self.task_id,
            approach=self.approach.value,
            runner="sdk",
            model=self.model,
            success=None,  # filled in by evaluator
            turns=turns,
            edited_files=list(self.tool_ctx.edited_files),
            elapsed_seconds=elapsed,
            error=error,
        )


# Back-compat alias — older code/tests use BenchmarkAgent
BenchmarkAgent = SDKAgent
