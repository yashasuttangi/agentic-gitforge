"""Evaluation scenarios: scripted agents that collide in a known way.

A scenario is a directory under ``eval/scenarios/`` with a ``scenario.yaml``::

    description: dev-2 renames a parameter that dev-1's new code passes by keyword.
    repo: sample-shop                     # see gitforge.eval.repos.REPOS
    collision:                            # the seeded collision, used to classify runs
      kind: semantic
      entities: [shop/pricing.py::calculate_price]
    verify: [python, -m, pytest, -q]      # merge gate and final check ("python": this one)
    agents:
      - {id: dev-1, script: dev-1.yaml, task: Add Cart.discounted_subtotal.}
      - {id: dev-2, script: dev-2.yaml, task: Rename discount_percent to discount.}
    resolver: {script: resolver.yaml}     # optional; used by configurations with a resolver

plus the agent scripts (``gitforge.agents.scripted``) and ``acceptance/``: tests run on the
final target branch that check every agent's intent survived. Agents never see them.
"""

import sys
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml

from gitforge.config import ConfigError, RunConfig, parse_run_config
from gitforge.eval.configs import Configuration
from gitforge.eval.repos import REPOS, RepoSource

SCENARIO_FILE = "scenario.yaml"
DEFAULT_VERIFY = ("python", "-m", "pytest", "-q", "-p", "no:cacheprovider")
TARGET_BRANCH = "main"


@dataclass(frozen=True)
class Collision:
    kind: str
    entities: tuple[str, ...]


@dataclass(frozen=True)
class Scenario:
    name: str
    directory: Path
    description: str
    repo: RepoSource
    collision: Collision
    verify: tuple[str, ...]
    agents: tuple[Mapping[str, Any], ...]
    resolver: Mapping[str, Any] | None

    @property
    def acceptance_dir(self) -> Path:
        return self.directory / "acceptance"

    def run_config(self, repo: Path, configuration: Configuration, port: int) -> RunConfig:
        """The run file this scenario amounts to under ``configuration``."""
        merge: dict[str, Any] = {"engine": configuration.engine, "verify": list(self.verify)}
        if configuration.resolver and self.resolver is not None:
            merge["resolver"] = dict(self.resolver)
        data = {
            "repo": str(repo),
            "target_branch": TARGET_BRANCH,
            "coordinator": configuration.coordinator,
            "proxy": {"upstream": "fake", "port": port},
            "merge": merge,
            "layers": {
                "claims": configuration.claims,
                "notices": configuration.notices,
                "gate": configuration.gate,
            },
            "agents": [dict(a) for a in self.agents],
        }
        return parse_run_config(data, base_dir=self.directory)


def load_scenario(directory: Path) -> Scenario:
    path = directory / SCENARIO_FILE
    data = yaml.safe_load(path.read_text())
    if not isinstance(data, dict):
        raise ConfigError(f"{path}: expected a mapping")
    unknown = set(data) - {"description", "repo", "collision", "verify", "agents", "resolver"}
    if unknown:
        raise ConfigError(f"{path}: unknown keys {sorted(unknown)}")
    repo = str(data.get("repo", ""))
    if repo not in REPOS:
        raise ConfigError(f"{path}: repo must be one of {sorted(REPOS)}, got {repo!r}")
    collision = data.get("collision") or {}
    agents = data.get("agents")
    if not isinstance(agents, list) or not agents:
        raise ConfigError(f"{path}: 'agents' must be a non-empty list")
    verify = [
        sys.executable if arg == "python" else str(arg)
        for arg in data.get("verify", DEFAULT_VERIFY)
    ]
    return Scenario(
        name=directory.name,
        directory=directory.resolve(),
        description=str(data.get("description", "")).strip(),
        repo=REPOS[repo],
        collision=Collision(
            kind=str(collision.get("kind", "")),
            entities=tuple(str(e) for e in collision.get("entities", [])),
        ),
        verify=tuple(verify),
        agents=tuple(agents),
        resolver=data.get("resolver"),
    )


def load_scenarios(root: Path, names: list[str] | None = None) -> list[Scenario]:
    """Scenarios under ``root`` (directories with a scenario.yaml), sorted by name."""
    found = {p.parent.name: p.parent for p in sorted(root.glob(f"*/{SCENARIO_FILE}"))}
    if names:
        missing = sorted(set(names) - set(found))
        if missing:
            raise ConfigError(f"unknown scenarios {missing}; known: {sorted(found)}")
        found = {n: found[n] for n in names}
    return [load_scenario(d) for d in found.values()]
