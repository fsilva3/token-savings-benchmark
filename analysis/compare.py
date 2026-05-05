"""Aggregate one or more result JSONs into a comparison table.

Usage:
    python -m analysis.compare results/run-20260503-120000.json
"""

from __future__ import annotations

import argparse
import json
import statistics
from collections import defaultdict
from pathlib import Path


def load(paths: list[Path]) -> list[dict]:
    out: list[dict] = []
    for p in paths:
        data = json.loads(p.read_text())
        out.extend(data["results"])
    return out


def aggregate(results: list[dict]) -> dict:
    """Group by (task_id, approach, model) and compute stats."""
    groups: dict[tuple[str, str, str], list[dict]] = defaultdict(list)
    for r in results:
        groups[(r["task_id"], r["approach"], r["model"])].append(r)

    table = []
    for (task_id, approach, model), rs in sorted(groups.items()):
        successes = [r for r in rs if r.get("success")]
        in_tokens = [r.get("total_input_tokens", 0) for r in rs]
        out_tokens = [r.get("total_output_tokens", 0) for r in rs]
        cache_tokens = [r.get("total_cache_read_tokens", 0) for r in rs]
        turns = [r.get("num_turns", 0) for r in rs]
        # edited_counts = [len(r.get("edited_files") or []) for r in rs]
        # models = sorted({r.get("model") for r in rs if r.get("model")})
        table.append({
            "task_id": task_id,
            "approach": approach,
            "model": model,
            "runs": len(rs),
            "pass_rate": round(len(successes) / len(rs), 2) if rs else 0,
            "input_tokens_mean": int(statistics.mean(in_tokens)) if in_tokens else 0,
            "output_tokens_mean": int(statistics.mean(out_tokens)) if out_tokens else 0,
            "cache_tokens_mean": int(statistics.mean(cache_tokens)) if cache_tokens else 0,
            "total_tokens_mean": int(statistics.mean(in_tokens) + statistics.mean(out_tokens))
                                 if in_tokens else 0,
            "turns_mean": round(statistics.mean(turns), 1) if turns else 0
            # "files_edited_mean": round(statistics.mean(edited_counts), 1) if edited_counts else 0,
        })
    return {"table": table}


def render(agg: dict) -> str:
    cols = ["task_id", "approach", "model", "runs", "pass_rate",
            "input_tokens_mean", "output_tokens_mean", "cache_tokens_mean",
            "total_tokens_mean", "turns_mean",
             # "files_edited_mean"
            ]
    widths = {c: max(len(c), max((len(str(row[c])) for row in agg["table"]), default=0))
              for c in cols}
    header = " | ".join(c.ljust(widths[c]) for c in cols)
    sep = "-+-".join("-" * widths[c] for c in cols)
    rows = []
    for row in agg["table"]:
        rows.append(" | ".join(str(row[c]).ljust(widths[c]) for c in cols))
    return "\n".join([header, sep, *rows])


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("paths", nargs="+", type=Path)
    args = ap.parse_args()
    results = load(args.paths)
    if not results:
        print("no results to summarize")
        return 1
    agg = aggregate(results)
    print(render(agg))
    return 0


if __name__ == "__main__":
    import sys
    sys.exit(main())
