from pathlib import Path

import pytest

from gitforge.config import ConfigError, load_run_config, parse_run_config


def test_load_run_file(tmp_path: Path) -> None:
    run_file = tmp_path / "run.yaml"
    run_file.write_text(
        """
repo: ../shop
proxy: {port: 9000, upstream: fake}
agents:
  - id: dev-1
    preset: claude-code
    model: claude-haiku-5-5
    task: Add a bulk discount.
  - id: bot-1
    script: scripts/bot.yaml
    env: {FOO: 1}
"""
    )
    config = load_run_config(run_file)
    assert config.repo == (tmp_path / "../shop").resolve()
    assert config.target_branch == "main"
    assert (config.proxy.port, config.proxy.upstream_url) == (9000, "fake")
    dev, bot = config.agents
    assert (dev.preset, dev.model, dev.role) == ("claude-code", "claude-haiku-5-5", "dev")
    assert bot.script == tmp_path / "scripts/bot.yaml"
    assert bot.env == {"FOO": "1"}


@pytest.mark.parametrize(
    ("data", "message"),
    [
        ({"agents": [{"id": "a", "task": "t", "preset": "p"}]}, "'repo' is required"),
        ({"repo": ".", "agents": []}, "non-empty list"),
        ({"repo": ".", "agents": [{"id": "a b", "task": "t", "preset": "p"}]}, "invalid agent id"),
        ({"repo": ".", "agents": [{"id": "a", "task": "t"}]}, "exactly one of"),
        ({"repo": ".", "agents": [{"id": "a", "preset": "p"}]}, "'task' is required"),
        ({"repo": ".", "agents": [{"id": "a", "task": "t", "command": "x"}]}, "list of strings"),
        ({"repo": ".", "agents": [{"id": "a", "task": "t", "preset": "p"}] * 2}, "unique"),
        ({"repo": ".", "colour": 1, "agents": [{"id": "a", "task": "t", "preset": "p"}]},
         "unknown keys"),
    ],
)  # fmt: skip
def test_invalid_run_files(data: dict[str, object], message: str) -> None:
    with pytest.raises(ConfigError, match=message):
        parse_run_config(data, base_dir=Path("."))


def test_coordinator_option() -> None:
    agents = [{"id": "a", "task": "t", "preset": "p"}]
    assert parse_run_config({"repo": ".", "agents": agents}, Path(".")).coordinator == "weave"
    config = parse_run_config({"repo": ".", "coordinator": "memory", "agents": agents}, Path("."))
    assert config.coordinator == "memory"
    with pytest.raises(ConfigError, match="coordinator must be one of"):
        parse_run_config({"repo": ".", "coordinator": "redis", "agents": agents}, Path("."))


def test_merge_section(tmp_path: Path) -> None:
    agents = [{"id": "a", "task": "t", "preset": "p"}]
    default = parse_run_config({"repo": ".", "agents": agents}, tmp_path).merge
    assert (default.engine, default.verify_command, default.resolver) == (
        "weave", ("python", "-m", "pytest", "-q"), None,
    )  # fmt: skip
    merge = {"engine": "git", "verify": ["make", "test"], "timeout": 30,
             "resolver": {"script": "resolve.yaml"}}  # fmt: skip
    config = parse_run_config({"repo": ".", "agents": agents, "merge": merge}, tmp_path).merge
    assert (config.engine, config.verify_command, config.verify_timeout_s) == (
        "git", ("make", "test"), 30.0,
    )  # fmt: skip
    assert config.resolver is not None
    assert (config.resolver.id, config.resolver.script) == ("resolver", tmp_path / "resolve.yaml")


@pytest.mark.parametrize(
    ("merge", "message"),
    [
        ({"engine": "svn"}, "merge.engine must be one of"),
        ({"verify": "pytest"}, "non-empty list of strings"),
        ({"resolver": {"id": "a", "preset": "p", "task": "t"}}, "clashes with an agent id"),
        ({"retries": 3}, "unknown keys"),
    ],
)
def test_invalid_merge_section(merge: dict[str, object], message: str) -> None:
    agents = [{"id": "a", "task": "t", "preset": "p"}]
    with pytest.raises(ConfigError, match=message):
        parse_run_config({"repo": ".", "agents": agents, "merge": merge}, Path("."))


def test_agent_ids_must_start_alphanumeric() -> None:
    agents = [{"id": "_hidden", "task": "t", "preset": "p"}]
    with pytest.raises(ConfigError, match="invalid agent id"):
        parse_run_config({"repo": ".", "agents": agents}, Path("."))


def test_layers_default_on_and_can_be_switched_off() -> None:
    agents = [{"id": "a", "task": "t", "preset": "claude-code"}]
    default = parse_run_config({"repo": ".", "agents": agents}, Path("."))
    assert (default.layers.claims, default.layers.notices, default.layers.gate) == (True,) * 3
    off = parse_run_config(
        {"repo": ".", "agents": agents, "layers": {"notices": False, "gate": False}}, Path(".")
    )
    assert (off.layers.claims, off.layers.notices, off.layers.gate) == (True, False, False)


@pytest.mark.parametrize(
    ("layers", "message"),
    [({"perception": False}, "unknown keys"), ({"gate": "no"}, "true or false")],
)
def test_invalid_layers(layers: dict[str, object], message: str) -> None:
    data = {"repo": ".", "agents": [{"id": "a", "task": "t", "preset": "p"}], "layers": layers}
    with pytest.raises(ConfigError, match=message):
        parse_run_config(data, Path("."))


def test_coordination_section() -> None:
    base: dict[str, object] = {"repo": ".", "agents": [{"id": "a", "script": "a.yaml"}]}
    assert parse_run_config(base, Path("/x")).coordination.wait_timeout_s == 300.0
    config = parse_run_config({**base, "coordination": {"wait_timeout": 30}}, Path("/x"))
    assert config.coordination.wait_timeout_s == 30.0
    with pytest.raises(ConfigError, match="must be positive"):
        parse_run_config({**base, "coordination": {"timeout": -1}}, Path("/x"))
    with pytest.raises(ConfigError, match="must be positive"):
        parse_run_config({**base, "coordination": {"wait_timeout": 0}}, Path("/x"))
    with pytest.raises(ConfigError, match="unknown keys"):
        parse_run_config({**base, "coordination": {"nope": 1}}, Path("/x"))


def test_coordinator_agent() -> None:
    base: dict[str, object] = {"repo": ".", "agents": [{"id": "dev-1", "script": "a.yaml"}]}
    coordination = {"coordinator": {"preset": "claude-code", "model": "m"}, "timeout": 90}
    config = parse_run_config({**base, "coordination": coordination}, Path("/x"))
    coordinator = config.coordination.coordinator
    assert coordinator is not None
    assert (coordinator.id, coordinator.role, coordinator.model) == (
        "coordinator",
        "coordinator",
        "m",
    )
    assert config.coordination.timeout_s == 90.0
    clash = {"coordinator": {"id": "dev-1", "script": "c.yaml"}}
    with pytest.raises(ConfigError, match="clashes"):
        parse_run_config({**base, "coordination": clash}, Path("/x"))
