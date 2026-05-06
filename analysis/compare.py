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
        groups[(r["model"], r["approach"], r["task_id"])].append(r)

    table = []
    for (task_id, approach, model), rs in sorted(groups.items()):
        successes = [r for r in rs if r.get("success")]
        in_tokens = [r.get("total_input_tokens", 0) for r in rs]
        out_tokens = [r.get("total_output_tokens", 0) for r in rs]
        cache_read_tokens = [r.get("total_cache_read_tokens", 0) for r in rs]
        cache_creation_tokens = [r.get("total_cache_creation_tokens", 0) for r in rs]
        effective_in = [i + cr + cc for i, cr, cc in
                        zip(in_tokens, cache_read_tokens, cache_creation_tokens)]
        turns = [r.get("num_turns", 0) for r in rs]
        cost_usd = [r.get("total_cost_usd", 0.0) for r in rs]
        table.append({
            "model": model,
            "approach": approach,
            "task_id": task_id,
            "runs": len(rs),
            "pass_rate": round(len(successes) / len(rs), 2) if rs else 0,
            "effective_input_mean": int(statistics.mean(effective_in)) if effective_in else 0,
            "output_mean": int(statistics.mean(out_tokens)) if out_tokens else 0,
            "turns_mean": round(statistics.mean(turns), 1) if turns else 0,
            "cost_usd_mean": round(statistics.mean(cost_usd), 4) if cost_usd else 0.0,
        })
    return {"table": table}


def render(agg: dict) -> str:
    cols = ["task_id", "approach", "model", "runs", "pass_rate",
            "effective_input_mean", "output_mean", "turns_mean", "cost_usd_mean"]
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
