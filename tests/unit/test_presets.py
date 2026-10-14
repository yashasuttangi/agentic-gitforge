import sys
from pathlib import Path

import pytest

from gitforge.agents.presets import CLAUDE_CODE_TOOLS, build_command
from gitforge.config import AgentConfig, ConfigError


def test_claude_code_preset() -> None:
    agent = AgentConfig(id="dev-1", task="Fix it", preset="claude-code", model="m")
    assert build_command(agent) == [
        "claude", "-p", "Fix it", "--permission-mode", "acceptEdits",
        "--allowedTools", CLAUDE_CODE_TOOLS, "--model", "m",
    ]  # fmt: skip


def test_custom_command_placeholders() -> None:
    agent = AgentConfig(id="a1", task="do {x}", command=("tool", "--id={agent_id}", "{task}"))
    assert build_command(agent) == ["tool", "--id=a1", "do {x}"]


def test_scripted_agent() -> None:
    agent = AgentConfig(id="bot", script=Path("/s.yaml"))
    assert build_command(agent) == [sys.executable, "-m", "gitforge.agents.scripted", "/s.yaml"]


def test_unknown_preset() -> None:
    with pytest.raises(ConfigError, match="unknown preset"):
        build_command(AgentConfig(id="a", task="t", preset="nope"))
