"""ClaudeCodeAgent — runs each (task × approach) cell via the `claude` CLI.

Why: lets the benchmark run on the user's Claude subscription (keychain OAuth)
instead of pay-per-token API. Also exercises the real plugin / MCP delivery
mechanism for caveman + code-review-graph as their authors intended.

Approach configuration is done via CLI flags (no plugins are installed into
~/.claude — the user's environment is left untouched):

  baseline       — --disable-slash-commands --strict-mcp-config --mcp-config '{}'
  caveman        — baseline + --append-system-prompt "<SKILL.md content>"
  graph          — baseline + --mcp-config '{"mcpServers": {"code-review-graph": {...}}}'
  caveman+graph  — graph + --append-system-prompt "<SKILL.md content>"

Per-turn token capture comes from the `--output-format stream-json` event
stream: each `assistant` event carries `message.usage`; the final `result`
event carries cumulative usage + `num_turns` + `total_cost_usd`.
"""

from __future__ import annotations

import json
import shutil
import subprocess
import sys
import time
from pathlib import Path

from benchmark.agent import RunResult, TurnUsage
from benchmark.approaches import CC_GRAPH_SYSTEM_PROMPT, Approach
from benchmark.caveman import CAVEMAN_SYSTEM_PROMPT

DEFAULT_TIMEOUT_SECONDS = 600
DEFAULT_BUDGET_USD = 5.50
CLAUDE_BIN = shutil.which("claude") or "claude"


class ClaudeCodeAgent:
    def __init__(
        self,
        approach: Approach,
        task_id: str,
        task_description: str,
        workdir: Path,
        graph_repo_root: Path | None = None,
        model: str | None = None,
        timeout_seconds: int = DEFAULT_TIMEOUT_SECONDS,
        budget_usd: float = DEFAULT_BUDGET_USD,
        cli_path: str = CLAUDE_BIN,
    ) -> None:
        self.approach = approach
        self.task_id = task_id
        self.task_description = task_description
        self.workdir = workdir
        self.graph_repo_root = graph_repo_root or workdir
        self.model = model
        self.timeout_seconds = timeout_seconds
        self.budget_usd = budget_usd
        self.cli_path = cli_path

    def _build_command(self) -> tuple[list[str], dict[str, str] | None]:
        """Return (argv, extra_env). The mcp.json is written to disk inside
        workdir and referenced by path so it appears in stream-json events.
        """
        cmd: list[str] = [
            self.cli_path,
            "--print",
            "--output-format", "stream-json",
            "--verbose",  # required for stream-json
            "--permission-mode", "bypassPermissions",
            "--disable-slash-commands",
            "--strict-mcp-config",
            "--max-budget-usd", str(self.budget_usd),
        ]

        # MCP config (always present, may be empty)
        mcp_servers: dict[str, dict] = {}
        if self.approach.uses_graph:
            crg = shutil.which("code-review-graph") or "code-review-graph"
            mcp_servers["code-review-graph"] = {
                "command": crg,
                "args": ["serve"],
                "env": {"CRG_REPO_ROOT": str(self.graph_repo_root)},
            }
        mcp_path = self.workdir / ".bench-mcp.json"
        mcp_path.write_text(json.dumps({"mcpServers": mcp_servers}))
        # NOTE: several CLI flags are variadic (--mcp-config <configs...>,
        # --add-dir <directories...>) and would greedily consume any trailing
        # positional. We deliberately do NOT pass the prompt as a positional;
        # it goes via stdin (see run()).
        cmd += ["--mcp-config", str(mcp_path)]
        cmd += ["--add-dir", str(self.workdir)]

        if self.model:
            cmd += ["--model", self.model]
        if self.approach.uses_caveman:
            cmd += ["--append-system-prompt", CAVEMAN_SYSTEM_PROMPT]
        if self.approach.uses_graph:
            cmd += ["--append-system-prompt", CC_GRAPH_SYSTEM_PROMPT]

        return cmd, None

    def _list_files_snapshot(self) -> set[str]:
        out: set[str] = set()
        for p in self.workdir.rglob("*"):
            if any(part.startswith(".") for part in p.relative_to(self.workdir).parts):
                continue
            if p.is_file():
                out.add(str(p.relative_to(self.workdir)))
        return out

    def run(self) -> RunResult:
        start = time.monotonic()
        cmd, _ = self._build_command()
        before = self._list_files_snapshot()

        turns: list[TurnUsage] = []
        cumulative_usage: dict[str, int] = {}
        num_turns = 0
        total_cost_usd = 0.0
        observed_model = self.model or ""
        error = ""

        try:
            proc = subprocess.Popen(
                cmd,
                cwd=self.workdir,
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                bufsize=1,
            )
        except FileNotFoundError as exc:
            return RunResult(
                task_id=self.task_id,
                approach=self.approach.value,
                runner="claude-code",
                model=self.model or "",
                success=None,
                turns=[],
                edited_files=[],
                elapsed_seconds=time.monotonic() - start,
                error=f"claude_cli_not_found: {exc}",
            )

        # Send the task description via stdin (avoids variadic-flag arg-eating).
        assert proc.stdin is not None
        try:
            proc.stdin.write(self.task_description)
            proc.stdin.close()
        except BrokenPipeError:
            pass

        # Read stream-json events line by line
        assert proc.stdout is not None
        try:
            for line in proc.stdout:
                line = line.strip()
                if not line:
                    continue
                try:
                    event = json.loads(line)
                except json.JSONDecodeError:
                    # Non-JSON lines (rare) — skip but keep last for diagnostics
                    error = f"non_json_line: {line[:200]}"
                    continue

                etype = event.get("type")
                if etype == "system" and event.get("subtype") == "init":
                    observed_model = event.get("model", observed_model)

                elif etype == "assistant":
                    msg = event.get("message", {}) or {}
                    usage = msg.get("usage", {}) or {}
                    if msg.get("model") == "<synthetic>":
                        # Synthetic messages (e.g., auth failures) — surface as error
                        text_blocks = [b.get("text", "") for b in msg.get("content", [])
                                       if b.get("type") == "text"]
                        if text_blocks:
                            error = f"synthetic_message: {text_blocks[0][:200]}"
                        continue
                    tool_calls = [b.get("name", "") for b in msg.get("content", [])
                                  if b.get("type") == "tool_use"]
                    turns.append(TurnUsage(
                        turn=len(turns) + 1,
                        input_tokens=usage.get("input_tokens", 0) or 0,
                        output_tokens=usage.get("output_tokens", 0) or 0,
                        cache_read_input_tokens=usage.get("cache_read_input_tokens", 0) or 0,
                        cache_creation_input_tokens=usage.get("cache_creation_input_tokens", 0) or 0,
                        stop_reason=msg.get("stop_reason", "") or "",
                        tool_calls=tool_calls,
                    ))

                elif etype == "result":
                    cumulative_usage = event.get("usage", {}) or {}
                    num_turns = event.get("num_turns", num_turns)
                    total_cost_usd = float(event.get("total_cost_usd", 0.0) or 0.0)
                    if event.get("is_error"):
                        result_text = event.get("result") or ""
                        error = (error + " | " if error else "") + f"result_error: {result_text[:300]}"

            try:
                proc.wait(timeout=self.timeout_seconds)
            except subprocess.TimeoutExpired:
                proc.kill()
                error = (error + " | " if error else "") + "timeout"
        finally:
            if proc.stderr is not None:
                stderr_tail = proc.stderr.read()
                if proc.returncode not in (0, None) and stderr_tail:
                    print(f"[claude stderr]\n{stderr_tail[-1500:]}", file=sys.stderr)

        elapsed = time.monotonic() - start

        # If the per-turn assistant events undercount (some streams omit usage),
        # fall back to the cumulative result event — but only if the cumulative
        # itself shows real activity (non-zero tokens).
        sum_in = sum(t.input_tokens for t in turns)
        sum_out = sum(t.output_tokens for t in turns)
        cum_in = cumulative_usage.get("input_tokens", 0) or 0
        cum_out = cumulative_usage.get("output_tokens", 0) or 0
        if (sum_in == 0 and sum_out == 0) and (cum_in > 0 or cum_out > 0):
            turns.append(TurnUsage(
                turn=len(turns) + 1,
                input_tokens=cumulative_usage.get("input_tokens", 0) or 0,
                output_tokens=cumulative_usage.get("output_tokens", 0) or 0,
                cache_read_input_tokens=cumulative_usage.get("cache_read_input_tokens", 0) or 0,
                cache_creation_input_tokens=cumulative_usage.get("cache_creation_input_tokens", 0) or 0,
                stop_reason="cumulative_only",
                tool_calls=[],
            ))

        # Edited-files diff (best-effort): files that exist now but didn't before,
        # plus files whose mtime is past `start` (for in-place edits).
        after = self._list_files_snapshot()
        edited: list[str] = sorted(after - before)
        for path in sorted(after & before):
            try:
                if (self.workdir / path).stat().st_mtime >= start:
                    edited.append(path)
            except OSError:
                pass

        return RunResult(
            task_id=self.task_id,
            approach=self.approach.value,
            runner="claude-code",
            model=observed_model or (self.model or ""),
            success=None,
            turns=turns,
            edited_files=edited,
            elapsed_seconds=elapsed,
            total_cost_usd=total_cost_usd,
            error=error,
        )
