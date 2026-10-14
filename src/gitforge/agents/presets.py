"""How to launch an agent: built-in presets, a custom command, or a scripted fake agent."""

import sys
from collections.abc import Callable

from gitforge.config import AgentConfig, ConfigError

# Tools a Claude Code agent may use without prompting: file tools plus running tests.
CLAUDE_CODE_TOOLS = "Read,Edit,Write,Glob,Grep,Bash(python -m pytest:*)"


def claude_code(agent: AgentConfig) -> list[str]:
    """Headless Claude Code (``claude -p``), auto-accepting file edits in its worktree."""
    command = [
        "claude", "-p", agent.task,
        "--permission-mode", "acceptEdits",
        "--allowedTools", CLAUDE_CODE_TOOLS,
    ]  # fmt: skip
    if agent.model:
        command += ["--model", agent.model]
    return command


PRESETS: dict[str, Callable[[AgentConfig], list[str]]] = {
    "claude-code": claude_code,
}


def build_command(agent: AgentConfig) -> list[str]:
    """The argv that launches ``agent``. Raises ``ConfigError`` for unknown presets."""
    if agent.script is not None:
        return [sys.executable, "-m", "gitforge.agents.scripted", str(agent.script)]
    if agent.preset is not None:
        if agent.preset not in PRESETS:
            raise ConfigError(
                f"agent {agent.id}: unknown preset {agent.preset!r} (known: {sorted(PRESETS)})"
            )
        return PRESETS[agent.preset](agent)
    if agent.command is not None:
        values = {"{task}": agent.task, "{agent_id}": agent.id, "{model}": agent.model or ""}
        return [_fill(arg, values) for arg in agent.command]
    raise ConfigError(f"agent {agent.id}: no preset, command or script")


def _fill(arg: str, values: dict[str, str]) -> str:
    for placeholder, value in values.items():
        arg = arg.replace(placeholder, value)
    return arg
