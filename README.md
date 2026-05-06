# token-savings-benchmark

Benchmark comparing four Claude Code approaches on token efficiency vs accuracy:

1. **Baseline** — pure Claude Code, default behavior
2. **Caveman** — system prompt that compresses output (~65% output token reduction)
3. **Code-review-graph** — Tree-sitter graph + BFS blast radius for input token reduction
4. **Caveman + Code-review-graph** — both combined

The graph approach has two interchangeable backends:
- `local` — our minimal Tree-sitter + SQLite + BFS implementation (default)
- `upstream` — the actual [`code-review-graph`](https://github.com/tirth8205/code-review-graph) package from PyPI

Tasks form a sequential narrative on the same FastAPI items API:
- **001-base-todo-api** — build it
- **002-bug-token-expiry** — fix a JWT expiry bug seeded into the fixture
- **003-feature-item-search** — add `/items/search?q=…` to the fixture

## Setup

Requires Python 3.11 (tree-sitter-language-pack does not yet ship 3.14 wheels).

```bash
python3.11 -m venv .venv && source .venv/bin/activate
pip install -e .
```

There are **two ways to run** the benchmark:

### Option A — pay-per-token (Anthropic API key)

```bash
export ANTHROPIC_API_KEY=sk-ant-...
python -m benchmark.runner --runner sdk ...
```

Uses the Anthropic Python SDK directly. Tools and approaches are implemented in
`benchmark/`; the local graph backend works fully offline.

### Option B — subscription billing (Claude Code CLI)

Requires `claude` CLI installed and logged in via `claude login` (uses macOS
keychain OAuth). No `ANTHROPIC_API_KEY` needed.

```bash
python -m benchmark.runner --runner claude-code ...
```

This spawns `claude --print --output-format stream-json` per run. Per-approach
behavior is configured via CLI flags rather than installed plugins (your
`~/.claude/` is left untouched):

| Approach | Flags applied |
|---|---|
| baseline | `--disable-slash-commands --strict-mcp-config --mcp-config '{}'` |
| caveman | baseline + `--append-system-prompt "<caveman SKILL.md>"` |
| graph | baseline + `--mcp-config '{"mcpServers": {"code-review-graph": {...}}}'` |
| caveman + graph | both |

Tokens come from the stream-json `usage` blocks (per assistant turn + cumulative
result event). Cost in USD is also captured. Subject to your subscription's
rate limits — pace `--runs` accordingly.

## Run

Single (task × approach × 1 run):

```bash
python -m benchmark.runner --task 002-bug-token-expiry --approach baseline
```

Full matrix (3 tasks × 4 approaches × 3 runs = 36 runs), **subscription**:

```bash
# Each run writes results/run-<timestamp>.json automatically
python -m benchmark.runner --runner claude-code --runs 3
python -m analysis.compare results/run-*.json
```

Comparing different models:
```bash
# Run once per model; each gets its own timestamped file
python -m benchmark.runner --runner claude-code --model claude-sonnet-4-6 --runs 3
python -m benchmark.runner --runner claude-code --model claude-opus-4-7   --runs 1
python -m analysis.compare results/run-*.json
```

Same matrix on the **API**:

```bash
python -m benchmark.runner --runner sdk --runs 1
python -m analysis.compare results/run-*.json
```

A/B compare local vs upstream graph backends (sdk runner only):

```bash
python -m benchmark.runner --runner sdk --graph-impl local
python -m benchmark.runner --runner sdk --graph-impl upstream
python -m analysis.compare results/run-*.json
```

> **Tip:** pass `--output results/my-label.json` to give a run a memorable name instead of a timestamp.

## Offline tests

Verify the harness without API calls:

```bash
python -m pytest tests/ -q
```

## Layout

- `benchmark/` — agentic loop, approach implementations, graph engine
- `tasks/` — task corpus (description + fixture + tests per task)
- `fixtures/` — shared Python apps used by feature/bug-fix tasks
- `results/` — JSON output of runs
- `analysis/` — comparison and reporting scripts
