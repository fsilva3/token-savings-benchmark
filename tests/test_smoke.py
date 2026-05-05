"""Offline smoke tests — verify everything works without making API calls."""

from __future__ import annotations

import json
import tempfile
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

from benchmark.agent import BenchmarkAgent
from benchmark.approaches import Approach, build_system_prompt
from benchmark.cc_agent import ClaudeCodeAgent
from benchmark.graph.backend import LocalBackend, UpstreamBackend, make_backend
from benchmark.graph.context import build_graph_for_repo, get_relevant_context
from benchmark.tasks import discover_tasks, materialize_workdir, run_tests
from benchmark.tools import ToolContext, dispatch


def test_three_tasks_discovered():
    tasks = discover_tasks()
    assert len(tasks) >= 3
    ids = {t.id for t in tasks}
    assert "001-base-todo-api" in ids
    assert "002-bug-token-expiry" in ids
    assert "003-feature-item-search" in ids


def test_starting_state_fails_for_each_task(tmp_path):
    for task in discover_tasks():
        wd = tmp_path / task.id
        materialize_workdir(task, wd)
        ok, _ = run_tests(task, wd, timeout=30)
        assert not ok, f"{task.id} starting tests should fail but passed"


def test_graph_finds_relevant_files_for_items_change(tmp_path):
    task = next(t for t in discover_tasks() if t.id == "003-feature-item-search")
    wd = tmp_path / "graph-fixture"
    materialize_workdir(task, wd)
    store = build_graph_for_repo(wd, tmp_path / "g.db")
    ctx = get_relevant_context(store, "search items by name substring")
    files = set(ctx["impacted_files"])
    assert "app/routes/items.py" in files, files
    assert "app/storage.py" in files, files


def test_system_prompts_differ_per_approach():
    seen = {a.value: build_system_prompt(a) for a in Approach}
    assert seen["baseline"] != seen["caveman"]
    assert seen["baseline"] != seen["graph"]
    assert "caveman" in seen["caveman"].lower()
    assert "get_relevant_context" in seen["graph"]
    assert "caveman" in seen["caveman_graph"].lower()
    assert "get_relevant_context" in seen["caveman_graph"]


def test_tool_dispatch_round_trip(tmp_path):
    ctx = ToolContext(workdir=tmp_path)
    assert dispatch(ctx, "list_files", {})["files"] == []

    r = dispatch(ctx, "write_file", {"path": "hello.py", "content": "x = 1\n"})
    assert r["bytes_written"] == 6

    r = dispatch(ctx, "read_file", {"path": "hello.py"})
    assert r["content"] == "x = 1\n"

    r = dispatch(ctx, "bash", {"command": "ls"})
    assert r["exit_code"] == 0
    assert "hello.py" in r["stdout"]

    # Path escape is refused
    r = dispatch(ctx, "read_file", {"path": "../../../etc/passwd"})
    assert "error" in r


def test_local_and_upstream_backends_agree_on_items_change(tmp_path):
    """Both graph backends should surface app/routes/items.py for an items-related
    task. The exact response shape differs, but the impacted-files set should
    overlap meaningfully.
    """
    task = next(t for t in discover_tasks() if t.id == "003-feature-item-search")

    wd_local = tmp_path / "wd-local"
    materialize_workdir(task, wd_local)
    local = make_backend("local", db_path=tmp_path / "g.db")
    local.build(wd_local)
    local_ctx = local.get_relevant_context("search items by name substring")
    assert "app/routes/items.py" in local_ctx["impacted_files"]

    wd_up = tmp_path / "wd-upstream"
    materialize_workdir(task, wd_up)
    upstream = make_backend("upstream")
    upstream.build(wd_up)
    up_ctx = upstream.get_relevant_context("search items by name substring")
    assert "app/routes/items.py" in up_ctx["impacted_files"], up_ctx


def test_agent_loop_with_mocked_client(tmp_path):
    """Run BenchmarkAgent with a mock Anthropic client that simulates the
    write_file → end_turn flow. Verifies token capture and edited_files tracking.
    """
    workdir = tmp_path / "mocked-run"
    workdir.mkdir()

    write_block = SimpleNamespace(
        type="tool_use",
        id="tool_1",
        name="write_file",
        input={"path": "counter.py", "content": "def count(text): return {'words': len(text.split()), 'lines': text.count(chr(10))}\n"},
    )
    bash_block = SimpleNamespace(
        type="tool_use",
        id="tool_2",
        name="bash",
        input={"command": "ls"},
    )
    text_block = SimpleNamespace(type="text", text="Done.")

    responses = [
        SimpleNamespace(
            content=[write_block],
            stop_reason="tool_use",
            usage=SimpleNamespace(input_tokens=1000, output_tokens=80,
                                  cache_read_input_tokens=0,
                                  cache_creation_input_tokens=0),
        ),
        SimpleNamespace(
            content=[bash_block],
            stop_reason="tool_use",
            usage=SimpleNamespace(input_tokens=1100, output_tokens=20,
                                  cache_read_input_tokens=900,
                                  cache_creation_input_tokens=0),
        ),
        SimpleNamespace(
            content=[text_block],
            stop_reason="end_turn",
            usage=SimpleNamespace(input_tokens=1200, output_tokens=10,
                                  cache_read_input_tokens=900,
                                  cache_creation_input_tokens=0),
        ),
    ]
    client = MagicMock()
    client.messages.create.side_effect = responses

    agent = BenchmarkAgent(
        approach=Approach.BASELINE,
        task_id="mock-task",
        task_description="Write a counter module.",
        workdir=workdir,
        client=client,
    )
    result = agent.run()

    assert result.num_turns == 3
    assert result.total_input_tokens == 3300
    assert result.total_output_tokens == 110
    assert result.total_cache_read_tokens == 1800
    assert result.edited_files == ["counter.py"]
    assert (workdir / "counter.py").exists()
    # Round-trip serialization
    d = result.to_dict()
    json.dumps(d)  # no exceptions
    assert d["num_turns"] == 3
