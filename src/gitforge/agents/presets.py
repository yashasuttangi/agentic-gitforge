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
CLAUDE_CODE_TOOLS = ",".join(
    ["Read", "Edit", "Write", "Glob", "Grep", "Bash(python -m pytest:*)"]
    + [f"mcp__{SERVER_NAME}__{name}" for name in TOOL_NAMES]
)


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
        "--append-system-prompt", INSTRUCTIONS,
        "--permission-mode", "acceptEdits",
        "--allowedTools", CLAUDE_CODE_TOOLS,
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
