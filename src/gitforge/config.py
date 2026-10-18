"""Engine settings and the YAML run file.

A run file describes one ``gitforge run``: the target repo, the proxy, and the agents.
Project-wide config (``gitforge init``, phase 3) and role files (phase 7) build on this.

Example::

    repo: ../shop                 # target git repo, relative to this file
    target_branch: main
    coordinator: weave            # claim store: weave (default) or memory
    proxy:
      port: 8787
      upstream: https://api.anthropic.com   # or "fake" for $0 scripted runs
    agents:
      - id: dev-1
        preset: claude-code
        model: claude-haiku-5-5
        task: Add a bulk discount to calculate_price.
      - id: dev-2
        command: [my-agent, --task, "{task}"]
        task: Make calculate_tax round half up.
      - id: bot-1
        script: scripts/bot-1.yaml        # scripted fake agent
"""

import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

from gitforge.perception.fingerprint import DEFAULT_MIN_LINE_LENGTH
from gitforge.perception.matcher import DEFAULT_MIN_COVERAGE, DEFAULT_MIN_HITS

STATE_DIR = Path(".gitforge")
"""Per-project runtime data (logs, worktrees, database), relative to the project root."""

AGENT_ID_PATTERN = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
"""Agent ids become URL segments, branch names and directory names."""

COORDINATORS = ("weave", "memory")
"""Claim stores: Weave in the main repo, or in-memory (tests, machines without Weave)."""

FAKE_UPSTREAM = "fake"
"""Special upstream value: answer model calls in-process at $0 (scripted runs, demos)."""


@dataclass(frozen=True)
class ProxySettings:
    upstream_url: str = "https://api.anthropic.com"
    provider: str = "anthropic"
    host: str = "127.0.0.1"
    port: int = 8787
    log_dir: Path = field(default_factory=lambda: STATE_DIR / "logs")
    upstream_timeout_s: float = 600.0


@dataclass(frozen=True)
class PerceptionSettings:
    min_line_length: int = DEFAULT_MIN_LINE_LENGTH
    min_hits: int = DEFAULT_MIN_HITS
    min_coverage: float = DEFAULT_MIN_COVERAGE


class ConfigError(ValueError):
    pass


@dataclass(frozen=True)
class AgentConfig:
    """One agent. Exactly one of ``preset``, ``command`` or ``script`` says how to launch it."""

    id: str
    task: str = ""
    role: str = "dev"
    preset: str | None = None
    command: tuple[str, ...] | None = None  # placeholders: {task} {agent_id} {model}
    script: Path | None = None  # scripted fake agent (absolute path)
    model: str | None = None
    env: Mapping[str, str] = field(default_factory=dict)


@dataclass(frozen=True)
class RunConfig:
    repo: Path
    agents: tuple[AgentConfig, ...]
    target_branch: str = "main"
    coordinator: str = "weave"
    proxy: ProxySettings = field(default_factory=ProxySettings)
    perception: PerceptionSettings = field(default_factory=PerceptionSettings)


def load_run_config(path: Path) -> RunConfig:
    """Parse and validate a run file. Relative paths resolve against the file's directory."""
    try:
        data = yaml.safe_load(path.read_text())
    except yaml.YAMLError as exc:
        raise ConfigError(f"{path}: invalid YAML: {exc}") from exc
    if not isinstance(data, dict):
        raise ConfigError(f"{path}: expected a mapping at the top level")
    return parse_run_config(data, base_dir=path.parent.resolve())


def parse_run_config(data: Mapping[str, Any], base_dir: Path) -> RunConfig:
    _check_keys(
        "run file", data, {"repo", "target_branch", "coordinator", "proxy", "perception", "agents"}
    )
    if "repo" not in data:
        raise ConfigError("run file: 'repo' is required")
    agents_data = data.get("agents")
    if not isinstance(agents_data, list) or not agents_data:
        raise ConfigError("run file: 'agents' must be a non-empty list")

    agents = tuple(_parse_agent(a, base_dir) for a in agents_data)
    ids = [a.id for a in agents]
    if len(ids) != len(set(ids)):
        raise ConfigError(f"agent ids must be unique: {ids}")

    proxy_data = dict(data.get("proxy") or {})
    _check_keys("proxy", proxy_data, {"upstream", "host", "port"})
    defaults = ProxySettings()
    proxy = ProxySettings(
        upstream_url=str(proxy_data.get("upstream", defaults.upstream_url)),
        host=str(proxy_data.get("host", defaults.host)),
        port=int(proxy_data.get("port", defaults.port)),
    )
    coordinator = str(data.get("coordinator", "weave"))
    if coordinator not in COORDINATORS:
        raise ConfigError(f"coordinator must be one of {COORDINATORS}, got {coordinator!r}")
    perception_data = dict(data.get("perception") or {})
    _check_keys("perception", perception_data, {"min_line_length", "min_hits", "min_coverage"})

    return RunConfig(
        repo=(base_dir / str(data["repo"])).resolve(),
        agents=agents,
        target_branch=str(data.get("target_branch", "main")),
        coordinator=coordinator,
        proxy=proxy,
        perception=PerceptionSettings(**perception_data),
    )


def _parse_agent(data: Any, base_dir: Path) -> AgentConfig:
    if not isinstance(data, dict):
        raise ConfigError(f"each agent must be a mapping, got {data!r}")
    allowed = {"id", "task", "role", "preset", "command", "script", "model", "env"}
    agent_id = str(data.get("id", ""))
    _check_keys(f"agent {agent_id or '?'}", data, allowed)
    if not AGENT_ID_PATTERN.match(agent_id):
        raise ConfigError(f"invalid agent id {agent_id!r} (letters, digits, '-', '_')")

    launchers = [k for k in ("preset", "command", "script") if data.get(k) is not None]
    if len(launchers) != 1:
        raise ConfigError(f"agent {agent_id}: set exactly one of preset, command, script")
    command = data.get("command")
    if command is not None and (
        not isinstance(command, list) or not all(isinstance(c, str) for c in command)
    ):
        raise ConfigError(f"agent {agent_id}: 'command' must be a list of strings")
    task = str(data.get("task", ""))
    if data.get("script") is None and not task:
        raise ConfigError(f"agent {agent_id}: 'task' is required")

    return AgentConfig(
        id=agent_id,
        task=task,
        role=str(data.get("role", "dev")),
        preset=data.get("preset"),
        command=tuple(command) if command is not None else None,
        script=(base_dir / data["script"]).resolve() if data.get("script") else None,
        model=data.get("model"),
        env={str(k): str(v) for k, v in (data.get("env") or {}).items()},
    )


def _check_keys(where: str, data: Mapping[str, Any], allowed: set[str]) -> None:
    unknown = set(data) - allowed
    if unknown:
        raise ConfigError(f"{where}: unknown keys {sorted(unknown)}")
