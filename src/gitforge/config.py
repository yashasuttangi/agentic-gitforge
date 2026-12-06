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
    merge:
      engine: weave                       # or "git" (plain git merge drivers)
      verify: [python, -m, pytest, -q]    # test command run on every merge result
      timeout: 600
      resolver:                           # optional agent for same-entity conflicts
        preset: claude-code
    layers:                               # switch layers off, e.g. to measure them (phase 6)
      claims: true                        # offer the claim tools
      notices: true                       # inject staleness notices (false: only recorded)
      gate: true                          # reject merges that fail the tests (false: record only)
    coordination:
      wait_timeout: 300                   # seconds wait_for_release waits before giving up
      coordinator:                        # optional agent for deadlocks, long waits, requests
        preset: claude-code
        model: claude-haiku-5-5
      timeout: 600                        # seconds the coordinator may take per case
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

AGENT_ID_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$")
"""Agent ids become URL segments, branch names and directory names. They start with a letter
or digit, so they never collide with GitForge's own directories (e.g. ``_integration``)."""

COORDINATORS = ("weave", "memory")
MERGE_ENGINES = ("weave", "git")
DEFAULT_VERIFY_COMMAND = ("python", "-m", "pytest", "-q")
RESOLVER_ID = "resolver"
COORDINATOR_ID = "coordinator"
"""Claim stores: Weave in the main repo, or in-memory (tests, machines without Weave)."""

RUN_FILE_KEYS = {
    "repo", "target_branch", "coordinator", "proxy", "perception", "agents", "merge", "layers",
    "coordination",
}  # fmt: skip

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
    instructions: str = ""  # appended system prompt; from the role unless set
    tools: tuple[str, ...] | None = None  # GitForge MCP tools allowed; None: from the role


@dataclass(frozen=True)
class MergeSettings:
    engine: str = "weave"
    verify_command: tuple[str, ...] = DEFAULT_VERIFY_COMMAND
    verify_timeout_s: float = 600.0
    resolver: AgentConfig | None = None


@dataclass(frozen=True)
class LayerSettings:
    """Which of GitForge's layers act on agents. Perception always runs, so a run with
    ``notices`` off still records the staleness it would have reported."""

    claims: bool = True
    notices: bool = True
    gate: bool = True


@dataclass(frozen=True)
class CoordinationSettings:
    """How agents blocked by each other's claims are unblocked (ADR 0015)."""

    wait_timeout_s: float = 300.0  # how long wait_for_release waits for a claim
    coordinator: AgentConfig | None = None  # decides what waiting cannot settle
    timeout_s: float = 600.0  # how long the coordinator may take per case


@dataclass(frozen=True)
class RunConfig:
    repo: Path
    agents: tuple[AgentConfig, ...]
    target_branch: str = "main"
    coordinator: str = "weave"
    proxy: ProxySettings = field(default_factory=ProxySettings)
    perception: PerceptionSettings = field(default_factory=PerceptionSettings)
    merge: MergeSettings = field(default_factory=MergeSettings)
    layers: LayerSettings = field(default_factory=LayerSettings)
    coordination: CoordinationSettings = field(default_factory=CoordinationSettings)


def load_run_config(path: Path) -> RunConfig:
    """Parse and validate a run file. Relative paths resolve against the file's directory."""
    try:
        data = yaml.safe_load(path.read_text())
    except yaml.YAMLError as exc:
        raise ConfigError(f"{path}: invalid YAML: {exc}") from exc
    if not isinstance(data, dict):
        raise ConfigError(f"{path}: expected a mapping at the top level")
    return parse_run_config(data, base_dir=path.parent.resolve())


def parse_run_config(
    data: Mapping[str, Any], base_dir: Path, require_agents: bool = True
) -> RunConfig:
    """Validate run-file data. ``require_agents=False`` parses settings only (e.g. a
    project's settings, whose agents come from an issue plan)."""
    _check_keys(
        "run file",
        data,
        RUN_FILE_KEYS,
    )
    if "repo" not in data:
        raise ConfigError("run file: 'repo' is required")
    agents_data = data.get("agents", [] if not require_agents else None)
    if not isinstance(agents_data, list) or (require_agents and not agents_data):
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
    layers_data = dict(data.get("layers") or {})
    _check_keys("layers", layers_data, {"claims", "notices", "gate"})
    if not all(isinstance(v, bool) for v in layers_data.values()):
        raise ConfigError("layers: values must be true or false")

    return RunConfig(
        repo=(base_dir / str(data["repo"])).resolve(),
        agents=agents,
        target_branch=str(data.get("target_branch", "main")),
        coordinator=coordinator,
        proxy=proxy,
        perception=PerceptionSettings(**perception_data),
        merge=_parse_merge(dict(data.get("merge") or {}), base_dir, set(ids)),
        layers=LayerSettings(**layers_data),
        coordination=_parse_coordination(dict(data.get("coordination") or {}), base_dir, set(ids)),
    )


def _parse_coordination(
    data: dict[str, Any], base_dir: Path, agent_ids: set[str]
) -> CoordinationSettings:
    _check_keys("coordination", data, {"wait_timeout", "coordinator", "timeout"})
    defaults = CoordinationSettings()
    wait_timeout = float(data.get("wait_timeout", defaults.wait_timeout_s))
    timeout = float(data.get("timeout", defaults.timeout_s))
    if wait_timeout <= 0 or timeout <= 0:
        raise ConfigError("coordination: wait_timeout and timeout must be positive")
    coordinator = None
    if data.get("coordinator") is not None:
        coordinator_data = {
            "id": COORDINATOR_ID, "role": "coordinator", "task": "(case prompt)",
            **data["coordinator"],
        }  # fmt: skip
        coordinator = _parse_agent(coordinator_data, base_dir)
        if coordinator.id in agent_ids | {RESOLVER_ID}:
            raise ConfigError(f"coordinator id {coordinator.id!r} clashes with another agent id")
    return CoordinationSettings(
        wait_timeout_s=wait_timeout, coordinator=coordinator, timeout_s=timeout
    )


def _parse_merge(data: dict[str, Any], base_dir: Path, agent_ids: set[str]) -> MergeSettings:
    _check_keys("merge", data, {"engine", "verify", "timeout", "resolver"})
    engine = str(data.get("engine", "weave"))
    if engine not in MERGE_ENGINES:
        raise ConfigError(f"merge.engine must be one of {MERGE_ENGINES}, got {engine!r}")
    verify = data.get("verify", list(DEFAULT_VERIFY_COMMAND))
    if not isinstance(verify, list) or not verify or not all(isinstance(v, str) for v in verify):
        raise ConfigError("merge.verify must be a non-empty list of strings")
    resolver = None
    if data.get("resolver") is not None:
        resolver_data = {
            "id": RESOLVER_ID, "role": "resolver", "task": "(resolution prompt)", **data["resolver"]
        }  # fmt: skip
        resolver = _parse_agent(resolver_data, base_dir)
        if resolver.id in agent_ids:
            raise ConfigError(f"resolver id {resolver.id!r} clashes with an agent id")
    return MergeSettings(
        engine=engine,
        verify_command=tuple(verify),
        verify_timeout_s=float(data.get("timeout", 600)),
        resolver=resolver,
    )


def _parse_agent(data: Any, base_dir: Path) -> AgentConfig:
    if not isinstance(data, dict):
        raise ConfigError(f"each agent must be a mapping, got {data!r}")
    allowed = {"id", "task", "role", "preset", "command", "script", "model", "env"}
    agent_id = str(data.get("id", ""))
    _check_keys(f"agent {agent_id or '?'}", data, allowed)
    if not AGENT_ID_PATTERN.match(agent_id):
        raise ConfigError(
            f"invalid agent id {agent_id!r} (letters, digits, '-', '_'; starting alphanumeric)"
        )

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
