"""The desktop sidecar's runtime: its PATH, and how the frozen binary launches agents."""

import os
import sys
from pathlib import Path

import pytest

from gitforge.agents.presets import LaunchContext, build_command
from gitforge.app.environment import adopt_login_path, login_shell_path
from gitforge.config import AgentConfig


def fake_shell(tmp_path: Path, path_value: str) -> str:
    shell = tmp_path / "shell"
    # Called as `shell -l -c <command>`; prints a banner first, as login shells may.
    shell.write_text(f'#!/bin/sh\necho "login banner"\nPATH="{path_value}" exec /bin/sh -c "$3"\n')
    shell.chmod(0o755)
    return str(shell)


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX shells")
def test_login_shell_path(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    shell = fake_shell(tmp_path, "/opt/tools/bin:/usr/bin:/bin")
    assert login_shell_path(shell) == "/opt/tools/bin:/usr/bin:/bin"
    assert login_shell_path(str(tmp_path / "missing")) is None
    monkeypatch.setenv("SHELL", shell)
    monkeypatch.setenv("PATH", "/usr/bin:/bin:/sbin")
    adopt_login_path()
    assert os.environ["PATH"] == "/opt/tools/bin:/usr/bin:/bin:/sbin"


def test_frozen_binary_launches_scripted_agents_through_itself(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    agent = AgentConfig(id="bot", script=tmp_path / "bot.yaml")
    ctx = LaunchContext(base_url="http://x", mcp_url="http://x/mcp")
    assert build_command(agent, ctx)[1:3] == ["-m", "gitforge.agents.scripted"]
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    assert build_command(agent, ctx) == [
        sys.executable,
        "scripted-agent",
        str(tmp_path / "bot.yaml"),
    ]
