"""How to launch an agent: built-in presets, a custom command, or a scripted fake agent."""

import json
import sys
from collections.abc import Callable
from dataclasses import dataclass

from gitforge.config import AgentConfig, ConfigError
from gitforge.mcp.tools import INSTRUCTIONS, SERVER_NAME, TOOL_NAMES


@dataclass(frozen=True)
class LaunchContext:
    """Per-agent endpoints, known once the proxy address is fixed."""

    base_url: str  # model API base URL (the agent's proxy prefix)
    mcp_url: str  # GitForge MCP endpoint for this agent


# Tools a Claude Code agent may use without prompting: file tools, tests, GitForge's MCP tools.
# Agents run unattended, so a test command missing here is simply refused: real agents type
# ``python3 -m pytest`` as often as ``python -m pytest``.
TEST_COMMANDS = ("python -m pytest", "python3 -m pytest", "pytest")
FILE_TOOLS = ("Read", "Edit", "Write", "Glob", "Grep", *(f"Bash({c}:*)" for c in TEST_COMMANDS))
CLAUDE_CODE_TOOLS = ",".join([*FILE_TOOLS, *(f"mcp__{SERVER_NAME}__{n}" for n in TOOL_NAMES)])


def claude_code_tools(gitforge_tools: tuple[str, ...] | None) -> str:
    """``--allowedTools``: file tools plus the agent's GitForge tools (all when ``None``)."""
    names = TOOL_NAMES if gitforge_tools is None else gitforge_tools
    return ",".join([*FILE_TOOLS, *(f"mcp__{SERVER_NAME}__{n}" for n in names)])


def claude_code(agent: AgentConfig, ctx: LaunchContext) -> list[str]:
    """Headless Claude Code (``claude -p``) that auto-accepts edits in its worktree.

    Only GitForge's MCP server is loaded (``--strict-mcp-config``), so the user's personal
    MCP servers stay out of agent runs.
    """
    mcp_config = {"mcpServers": {SERVER_NAME: {"type": "http", "url": ctx.mcp_url}}}
    command = [
        "claude", "-p", agent.task,
        "--mcp-config", json.dumps(mcp_config),
        "--strict-mcp-config",
        "--append-system-prompt", agent.instructions or INSTRUCTIONS,
        "--permission-mode", "acceptEdits",
        "--allowedTools", claude_code_tools(agent.tools),
    ]  # fmt: skip
    if agent.model:
        command += ["--model", agent.model]
    return command


PRESETS: dict[str, Callable[[AgentConfig, LaunchContext], list[str]]] = {
    "claude-code": claude_code,
}


def build_command(agent: AgentConfig, ctx: LaunchContext) -> list[str]:
    """The argv that launches ``agent``. Raises ``ConfigError`` for unknown presets."""
    if agent.script is not None:
        if getattr(sys, "frozen", False):  # the desktop binary: no "python -m" available
            return [sys.executable, "scripted-agent", str(agent.script)]
        return [sys.executable, "-m", "gitforge.agents.scripted", str(agent.script)]
    if agent.preset is not None:
        if agent.preset not in PRESETS:
            raise ConfigError(
                f"agent {agent.id}: unknown preset {agent.preset!r} (known: {sorted(PRESETS)})"
            )
        return PRESETS[agent.preset](agent, ctx)
    if agent.command is not None:
        values = {
            "{task}": agent.task,
            "{agent_id}": agent.id,
            "{model}": agent.model or "",
            "{mcp_url}": ctx.mcp_url,
        }
        return [_fill(arg, values) for arg in agent.command]
    raise ConfigError(f"agent {agent.id}: no preset, command or script")


def _fill(arg: str, values: dict[str, str]) -> str:
    for placeholder, value in values.items():
        arg = arg.replace(placeholder, value)
    return arg
