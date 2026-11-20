"""Agent roles: what an agent is for, which GitForge tools it gets, and how it is launched.

Built-in roles (``dev``, ``qa``, ``resolver``, ``planner``) are the YAML files next to this
module. A project adds or overrides roles with ``<repo>/.gitforge/roles/<name>.yaml``::

    name: reviewer
    description: Reviews a task's diff before it is submitted.
    tools: [list_claims, submit_work]      # GitForge MCP tools the role may call
    preset: claude-code                    # or command: [...] or script: path (relative here)
    model: claude-haiku-5-5
    instructions: You review ...           # appended to the agent's system prompt
    prompt: |                              # the task prompt; placeholders below
      {task_title}: {task_intent} ({issue_id})

Prompt placeholders: ``{issue_id}``, ``{issue_title}``, ``{issue_body}``, ``{criteria}``,
``{task_title}``, ``{task_intent}``, and ``{ui}`` (how to get screenshots, when the project has
a UI; empty otherwise).
"""

import string
from collections.abc import Mapping
from dataclasses import dataclass, field, replace
from importlib import resources
from pathlib import Path
from typing import Any

import yaml

from gitforge.config import STATE_DIR, AgentConfig, ConfigError

ROLES_DIR = "roles"
PLACEHOLDERS = frozenset(
    {"issue_id", "issue_title", "issue_body", "criteria", "task_title", "task_intent", "ui"}
)
_KEYS = {"name", "description", "tools", "instructions", "prompt", "preset", "command",
         "script", "model", "env"}  # fmt: skip


@dataclass(frozen=True)
class Role:
    name: str
    description: str
    tools: tuple[str, ...]
    instructions: str
    prompt: str
    preset: str | None = None
    command: tuple[str, ...] | None = None
    script: Path | None = None
    model: str | None = None
    env: Mapping[str, str] = field(default_factory=dict)

    def render(self, **values: str) -> str:
        return self.prompt.format_map({p: values.get(p, "") for p in PLACEHOLDERS})

    def agent(self, agent_id: str, task: str, **launcher: Any) -> AgentConfig:
        """An agent in this role. ``launcher`` (preset/command/script/model) overrides the
        role's launcher, e.g. for one task of a plan."""
        chosen = {k: v for k, v in launcher.items() if v is not None}
        if {"preset", "command", "script"} & set(chosen):
            base: dict[str, Any] = {"preset": None, "command": None, "script": None}
        else:
            base = {"preset": self.preset, "command": self.command, "script": self.script}
        values = {**base, "model": self.model, **chosen}
        return AgentConfig(
            id=agent_id,
            task=task,
            role=self.name,
            preset=values["preset"],
            command=tuple(values["command"]) if values["command"] else None,
            script=values["script"],
            model=values["model"],
            env=dict(self.env),
            instructions=self.instructions,
            tools=self.tools,
        )


def load_roles(repo: Path | None = None) -> dict[str, Role]:
    """Built-in roles, overridden or extended by ``<repo>/.gitforge/roles/*.yaml``."""
    roles: dict[str, Role] = {}
    package = resources.files(__name__)
    for entry in sorted(package.iterdir(), key=lambda e: e.name):
        if entry.name.endswith(".yaml"):
            role = parse_role(yaml.safe_load(entry.read_text()), base_dir=None, where=entry.name)
            roles[role.name] = role
    if repo is not None:
        custom = repo / STATE_DIR / ROLES_DIR
        for path in sorted(custom.glob("*.yaml")):
            role = parse_role(yaml.safe_load(path.read_text()), base_dir=custom, where=str(path))
            roles[role.name] = role
    return roles


def parse_role(data: Any, base_dir: Path | None, where: str) -> Role:
    if not isinstance(data, dict):
        raise ConfigError(f"{where}: a role must be a mapping")
    unknown = set(data) - _KEYS
    if unknown:
        raise ConfigError(f"{where}: unknown keys {sorted(unknown)}")
    name = str(data.get("name", ""))
    if not name:
        raise ConfigError(f"{where}: 'name' is required")
    prompt = str(data.get("prompt", "{task_intent}"))
    fields = {f for _, f, _, _ in string.Formatter().parse(prompt) if f}
    if fields - PLACEHOLDERS:
        raise ConfigError(f"{where}: unknown placeholders {sorted(fields - PLACEHOLDERS)}")
    launchers = [k for k in ("preset", "command", "script") if data.get(k) is not None]
    if len(launchers) > 1:
        raise ConfigError(f"{where}: set at most one of preset, command, script")
    script = data.get("script")
    if script is not None and base_dir is None:
        raise ConfigError(f"{where}: built-in roles cannot use scripts")
    return Role(
        name=name,
        description=str(data.get("description", "")),
        tools=tuple(str(t) for t in data.get("tools") or ()),
        instructions=str(data.get("instructions", "")).strip(),
        prompt=prompt,
        preset=data.get("preset"),
        command=tuple(str(c) for c in data["command"]) if data.get("command") else None,
        script=(base_dir / str(script)).resolve() if script is not None and base_dir else None,
        model=data.get("model"),
        env={str(k): str(v) for k, v in (data.get("env") or {}).items()},
    )


def apply_role(agent: AgentConfig, roles: Mapping[str, Role]) -> AgentConfig:
    """Fill an agent's tools and instructions from its role (a run file names only the role)."""
    if agent.role not in roles:
        raise ConfigError(f"agent {agent.id}: unknown role {agent.role!r} (known: {sorted(roles)})")
    role = roles[agent.role]
    return replace(
        agent,
        tools=agent.tools if agent.tools is not None else role.tools,
        instructions=agent.instructions or role.instructions,
    )
