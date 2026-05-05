"""Orchestrate the (task × approach × runs) matrix.

Usage:
    python -m benchmark.runner --task 001-from-scratch-counter-cli --approach baseline
    python -m benchmark.runner --all --runs 3 --output results/run.json
"""

from __future__ import annotations

import argparse
import json
import shutil
import subprocess
import sys
import tempfile
import time
import traceback
from datetime import datetime
from pathlib import Path

from benchmark.agent import DEFAULT_MODEL, SDKAgent
from benchmark.approaches import Approach
from benchmark.cc_agent import ClaudeCodeAgent
from benchmark.graph.backend import make_backend
from benchmark.tasks import (
    REPO_ROOT,
    Task,
    discover_tasks,
    load_task,
    materialize_workdir,
    run_tests,
)

# Per-run workdirs live under ./temp/ inside the repo so they're easy to inspect
# (vs. /var/folders/...). Each run gets its own subdirectory — runs never share
# state. Set BENCH_CLEAN=1 to wipe a workdir after its run completes.
TEMP_ROOT = REPO_ROOT / "temp"


def _mk_workdir(task_id: str, approach: str, run_idx: int) -> Path:
    TEMP_ROOT.mkdir(parents=True, exist_ok=True)
    base = Path(tempfile.mkdtemp(
        prefix=f"bench-{task_id}-{approach}-{run_idx}-",
        dir=str(TEMP_ROOT),
    ))
    return base


def _crg_build(workdir: Path, timeout: int = 120) -> tuple[float, str]:
    """Pre-build the code-review-graph index in workdir so the MCP server can
    serve queries from a populated graph on turn 1 (matches upstream's
    documented `install -> build -> serve` workflow). Returns (elapsed_s, err).
    Failures are non-fatal — the MCP server will fall back to lazy build.
    """
    crg = shutil.which("code-review-graph")
    if crg is None:
        return 0.0, "code-review-graph_not_on_path"
    t0 = time.monotonic()
    try:
        proc = subprocess.run(
            [crg, "build"],
            cwd=workdir,
            capture_output=True,
            timeout=timeout,
        )
    except subprocess.TimeoutExpired:
        return time.monotonic() - t0, "build_timeout"
    elapsed = time.monotonic() - t0
    if proc.returncode != 0:
        tail = proc.stderr.decode("utf-8", errors="replace")[-300:]
        return elapsed, f"build_rc={proc.returncode}: {tail}"
    return elapsed, ""


def run_one(task: Task, approach: Approach, run_idx: int, model: str,
            graph_impl: str = "local", runner: str = "sdk") -> dict:
    workdir = _mk_workdir(task.id, approach.value, run_idx)
    print(f"  [{task.id} | {approach.value} | run {run_idx} | runner={runner} | "
          f"graph={graph_impl}] workdir={workdir}", file=sys.stderr, flush=True)
    try:
        materialize_workdir(task, workdir)

        if runner == "sdk":
            graph_backend = None
            if approach.uses_graph:
                graph_backend = make_backend(graph_impl, db_path=workdir / ".graph.db")
                graph_backend.build(workdir)
            agent = SDKAgent(
                approach=approach,
                task_id=task.id,
                task_description=task.description,
                workdir=workdir,
                graph_backend=graph_backend,
                model=model,
            )
        elif runner == "claude-code":
            # graph_impl is ignored — claude-code always uses the upstream
            # MCP server (`code-review-graph serve`). We pre-build the graph
            # here so the MCP server queries a populated index on turn 1
            # rather than triggering a hidden lazy build that would inflate
            # the agent's measured token usage.
            agent = ClaudeCodeAgent(
                approach=approach,
                task_id=task.id,
                task_description=task.description,
                workdir=workdir,
                model=model if model != DEFAULT_MODEL else None,  # let CLI pick default
            )
        else:
            raise ValueError(f"unknown runner: {runner}")

        # Pre-build the graph for graph-using approaches so build cost stays
        # out of the model's token budget and is recorded separately.
        build_seconds = 0.0
        build_err = ""
        if approach.uses_graph and (runner == "claude-code" or graph_impl == "upstream"):
            build_seconds, build_err = _crg_build(workdir)
            if build_err:
                print(f"    [crg build warning] {build_err}",
                      file=sys.stderr, flush=True)

        run_result = agent.run()
        run_result.graph_build_seconds = build_seconds
        if build_err and not run_result.error:
            run_result.error = f"crg_build: {build_err}"

        # Evaluate
        passed, output = run_tests(task, workdir)
        run_result.success = passed
        result = run_result.to_dict()
        result["test_output_tail"] = output[-2000:]
        result["run_idx"] = run_idx
        result["workdir"] = str(workdir)
        result["graph_impl"] = graph_impl if approach.uses_graph else None
        return result
    except Exception as exc:
        traceback.print_exc()
        return {
            "task_id": task.id,
            "approach": approach.value,
            "run_idx": run_idx,
            "error": f"runner_error: {type(exc).__name__}: {exc}",
            "success": False,
            "workdir": str(workdir),
        }
    finally:
        # Keep workdirs by default for inspection; runner caller can set BENCH_CLEAN=1 to wipe
        import os
        if os.environ.get("BENCH_CLEAN") == "1":
            shutil.rmtree(workdir, ignore_errors=True)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--task", action="append", default=[],
                    help="Task id to run (repeatable). Default: all.")
    ap.add_argument("--approach", action="append", default=[],
                    choices=[a.value for a in Approach],
                    help="Approach to run (repeatable). Default: all four.")
    ap.add_argument("--runs", type=int, default=1, help="Runs per (task,approach).")
    ap.add_argument("--model", default=DEFAULT_MODEL)
    ap.add_argument("--graph-impl", choices=["local", "upstream"], default="local",
                    help="Graph backend (sdk runner only): 'local' (our minimal "
                         "impl) or 'upstream' (the actual code-review-graph package). "
                         "claude-code runner always uses the upstream MCP server.")
    ap.add_argument("--runner", choices=["sdk", "claude-code"], default="sdk",
                    help="'sdk' uses the Anthropic Python SDK (requires "
                         "ANTHROPIC_API_KEY, pay-per-token). 'claude-code' spawns "
                         "the `claude` CLI (uses your subscription via keychain "
                         "OAuth, runs caveman + code-review-graph as their "
                         "authors deploy them).")
    ap.add_argument("--output", type=Path, default=None,
                    help="Write JSON results to this file (default: results/<ts>.json).")
    args = ap.parse_args()

    tasks = discover_tasks()
    if args.task:
        wanted = set(args.task)
        tasks = [t for t in tasks if t.id in wanted]
        missing = wanted - {t.id for t in tasks}
        if missing:
            print(f"unknown task(s): {missing}", file=sys.stderr)
            return 2
    if not tasks:
        print("no tasks found", file=sys.stderr)
        return 2

    approaches = [Approach(a) for a in args.approach] if args.approach else list(Approach)

    # Startup check: if any selected approach uses the graph and we'll be
    # invoking the upstream MCP server, fail loudly when the binary is missing
    # rather than silently letting `claude` spawn a non-existent command.
    needs_crg = any(a.uses_graph for a in approaches) and (
        args.runner == "claude-code" or args.graph_impl == "upstream"
    )
    if needs_crg and shutil.which("code-review-graph") is None:
        print("error: `code-review-graph` not found on PATH but a graph approach "
              "is selected. Install with `pip install -e .` (it's a project "
              "dependency) or `pip install code-review-graph`.", file=sys.stderr)
        return 2

    out_path = args.output or (REPO_ROOT / "results" /
                               f"run-{datetime.now().strftime('%Y%m%d-%H%M%S')}.json")
    out_path.parent.mkdir(parents=True, exist_ok=True)

    results: list[dict] = []
    for task in tasks:
        for approach in approaches:
            for i in range(1, args.runs + 1):
                r = run_one(task, approach, i, args.model,
                            graph_impl=args.graph_impl,
                            runner=args.runner)
                results.append(r)
                # Write incrementally so a crash mid-run still leaves usable data
                out_path.write_text(json.dumps({
                    "model": args.model,
                    "results": results,
                }, indent=2))
                tag = "PASS" if r.get("success") else "FAIL"
                tok = r.get("total_input_tokens", 0) + r.get("total_output_tokens", 0)
                model_used = r.get("model", "") or args.model
                build_s = r.get("graph_build_seconds", 0) or 0
                graph_build_str = f" | graph_build={build_s:.1f}s" if build_s else ""
                print(f"  -> {tag} | model={model_used} | tokens={tok} | "
                      f"turns={r.get('num_turns', 0)} | {graph_build_str}",
                      file=sys.stderr, flush=True)

    print(f"\nresults written to {out_path}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
