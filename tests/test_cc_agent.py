"""ClaudeCodeAgent tests with a fake `claude` binary that emits canned
stream-json events. No real CLI invocation, no API calls.
"""

from __future__ import annotations

import json
import os
import stat
from pathlib import Path

from benchmark.approaches import Approach
from benchmark.cc_agent import ClaudeCodeAgent


def _make_fake_claude(tmp_path: Path, events: list[dict],
                      write_file: tuple[str, str] | None = None) -> Path:
    """Write an executable Python script that:
    1. Optionally creates a file in the cwd (simulates the model editing files)
    2. Emits the given stream-json events to stdout, one per line
    """
    fake = tmp_path / "fake-claude"
    payload_path = tmp_path / "fake-claude-payload.json"
    payload_path.write_text(json.dumps({"events": events, "write_file": write_file}))
    fake.write_text(
        "#!/usr/bin/env python3\n"
        "import json, os\n"
        f"PAYLOAD = json.loads(open({str(payload_path)!r}).read())\n"
        "if PAYLOAD['write_file']:\n"
        "    name, content = PAYLOAD['write_file']\n"
        "    with open(os.path.join(os.getcwd(), name), 'w') as f:\n"
        "        f.write(content)\n"
        "for ev in PAYLOAD['events']:\n"
        "    print(json.dumps(ev), flush=True)\n"
    )
    st = fake.stat()
    os.chmod(fake, st.st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    return fake


def test_cc_agent_parses_stream_json(tmp_path):
    workdir = tmp_path / "wd"
    workdir.mkdir()

    events = [
        {"type": "system", "subtype": "init",
         "model": "claude-sonnet-4-6", "session_id": "abc",
         "tools": ["Bash", "Read", "Write"], "mcp_servers": []},
        {"type": "assistant",
         "message": {
             "id": "m1", "model": "claude-sonnet-4-6",
             "stop_reason": "tool_use",
             "content": [{"type": "tool_use", "name": "Write", "id": "t1"},
                         {"type": "text", "text": "writing file"}],
             "usage": {"input_tokens": 1500, "output_tokens": 80,
                       "cache_creation_input_tokens": 0,
                       "cache_read_input_tokens": 0},
         }},
        {"type": "user",
         "message": {"content": [{"type": "tool_result", "tool_use_id": "t1",
                                  "content": "ok"}]}},
        {"type": "assistant",
         "message": {
             "id": "m2", "model": "claude-sonnet-4-6",
             "stop_reason": "end_turn",
             "content": [{"type": "text", "text": "done"}],
             "usage": {"input_tokens": 1700, "output_tokens": 30,
                       "cache_creation_input_tokens": 0,
                       "cache_read_input_tokens": 1400},
         }},
        {"type": "result", "subtype": "success", "is_error": False,
         "num_turns": 2, "total_cost_usd": 0.0042,
         "usage": {"input_tokens": 3200, "output_tokens": 110,
                   "cache_creation_input_tokens": 0,
                   "cache_read_input_tokens": 1400}},
    ]
    fake = _make_fake_claude(tmp_path, events,
                             write_file=("counter.py", "print('hi')\n"))

    agent = ClaudeCodeAgent(
        approach=Approach.BASELINE,
        task_id="mock-cc-task",
        task_description="Build a counter",
        workdir=workdir,
        cli_path=str(fake),
    )
    result = agent.run()

    assert result.runner == "claude-code"
    assert result.error == "", result.error
    assert result.num_turns == 2
    assert result.total_input_tokens == 3200  # 1500 + 1700
    assert result.total_output_tokens == 110
    assert result.total_cache_read_tokens == 1400
    assert result.total_cost_usd == 0.0042
    assert result.model == "claude-sonnet-4-6"
    assert "counter.py" in result.edited_files
    # turn metadata captured
    assert result.turns[0].tool_calls == ["Write"]
    assert result.turns[1].stop_reason == "end_turn"
    # serializes cleanly
    json.dumps(result.to_dict())


def test_cc_agent_surfaces_synthetic_auth_error(tmp_path):
    workdir = tmp_path / "wd"
    workdir.mkdir()

    events = [
        {"type": "system", "subtype": "init", "model": "claude-sonnet-4-6"},
        {"type": "assistant",
         "message": {
             "id": "m1", "model": "<synthetic>",
             "stop_reason": "stop_sequence",
             "content": [{"type": "text",
                          "text": "Not logged in · Please run /login"}],
             "usage": {"input_tokens": 0, "output_tokens": 0,
                       "cache_creation_input_tokens": 0,
                       "cache_read_input_tokens": 0},
         },
         "error": "authentication_failed"},
        {"type": "result", "subtype": "success", "is_error": True,
         "num_turns": 1, "total_cost_usd": 0,
         "result": "Not logged in",
         "usage": {"input_tokens": 0, "output_tokens": 0,
                   "cache_creation_input_tokens": 0,
                   "cache_read_input_tokens": 0}},
    ]
    fake = _make_fake_claude(tmp_path, events)

    agent = ClaudeCodeAgent(
        approach=Approach.BASELINE,
        task_id="auth-fail",
        task_description="anything",
        workdir=workdir,
        cli_path=str(fake),
    )
    result = agent.run()
    assert "synthetic_message" in result.error or "Not logged in" in result.error
    assert result.total_input_tokens == 0
    # No real assistant turn; synthetic was filtered
    assert result.num_turns == 0


def test_cc_agent_command_includes_caveman_prompt_for_caveman_approach(tmp_path):
    workdir = tmp_path / "wd"
    workdir.mkdir()
    agent = ClaudeCodeAgent(
        approach=Approach.CAVEMAN,
        task_id="t",
        task_description="do something",
        workdir=workdir,
        cli_path="claude",
    )
    cmd, _ = agent._build_command()
    # caveman content is appended via --append-system-prompt
    assert "--append-system-prompt" in cmd
    idx = cmd.index("--append-system-prompt")
    assert "caveman" in cmd[idx + 1].lower()


def test_cc_agent_command_includes_graph_mcp_server_for_graph_approaches(tmp_path):
    workdir = tmp_path / "wd"
    workdir.mkdir()
    for approach in (Approach.GRAPH, Approach.CAVEMAN_GRAPH):
        agent = ClaudeCodeAgent(
            approach=approach, task_id="t", task_description="x",
            workdir=workdir, cli_path="claude",
        )
        cmd, _ = agent._build_command()
        assert "--mcp-config" in cmd
        idx = cmd.index("--mcp-config")
        mcp_path = Path(cmd[idx + 1])
        cfg = json.loads(mcp_path.read_text())
        assert "code-review-graph" in cfg["mcpServers"], cfg


def test_cc_agent_baseline_has_empty_mcp_config(tmp_path):
    workdir = tmp_path / "wd"
    workdir.mkdir()
    agent = ClaudeCodeAgent(
        approach=Approach.BASELINE, task_id="t", task_description="x",
        workdir=workdir, cli_path="claude",
    )
    cmd, _ = agent._build_command()
    idx = cmd.index("--mcp-config")
    cfg = json.loads(Path(cmd[idx + 1]).read_text())
    assert cfg == {"mcpServers": {}}
    assert "--append-system-prompt" not in cmd
    assert "--disable-slash-commands" in cmd
    assert "--strict-mcp-config" in cmd
