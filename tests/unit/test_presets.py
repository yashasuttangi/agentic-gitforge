import json
import sys
from pathlib import Path

import pytest

from gitforge.agents.presets import CLAUDE_CODE_TOOLS, LaunchContext, build_command
from gitforge.config import AgentConfig, ConfigError
from gitforge.mcp.tools import INSTRUCTIONS

CTX = LaunchContext(base_url="http://p/agents/a1", mcp_url="http://p/agents/a1/mcp")


def test_claude_code_preset() -> None:
    agent = AgentConfig(id="a1", task="Fix it", preset="claude-code", model="m")
    command = build_command(agent, CTX)
    assert command[:3] == ["claude", "-p", "Fix it"]
    mcp_config = json.loads(command[command.index("--mcp-config") + 1])
    assert mcp_config == {"mcpServers": {"gitforge": {"type": "http", "url": CTX.mcp_url}}}
    assert "--strict-mcp-config" in command
    assert command[command.index("--append-system-prompt") + 1] == INSTRUCTIONS
    assert command[command.index("--allowedTools") + 1] == CLAUDE_CODE_TOOLS
    assert command[-2:] == ["--model", "m"]
    assert "mcp__gitforge__claim_entity" in CLAUDE_CODE_TOOLS
    for test_command in ("python -m pytest", "python3 -m pytest", "pytest"):
        assert f"Bash({test_command}:*)" in CLAUDE_CODE_TOOLS.split(",")


def test_custom_command_placeholders() -> None:
    agent = AgentConfig(
        id="a1", task="do {x}", command=("tool", "--id={agent_id}", "--mcp={mcp_url}", "{task}")
    )
    assert build_command(agent, CTX) == ["tool", "--id=a1", f"--mcp={CTX.mcp_url}", "do {x}"]


def test_scripted_agent() -> None:
    agent = AgentConfig(id="bot", script=Path("/s.yaml"))
    assert build_command(agent, CTX) == [
        sys.executable, "-m", "gitforge.agents.scripted", "/s.yaml",
    ]  # fmt: skip


def test_unknown_preset() -> None:
    with pytest.raises(ConfigError, match="unknown preset"):
        build_command(AgentConfig(id="a", task="t", preset="nope"), CTX)
