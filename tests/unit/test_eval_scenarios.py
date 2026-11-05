"""The evaluation scenarios load, and amount to valid runs under every configuration."""

from pathlib import Path

import pytest
import yaml

from gitforge.eval.configs import ALL, CONFIGURATIONS, NONE
from gitforge.eval.scenarios import load_scenarios
from gitforge.perception.index import FingerprintIndex
from tests.conftest import SAMPLE_REPO

SCENARIOS = Path(__file__).parents[2] / "eval/scenarios"
EXPECTED = {
    "hidden-dependency", "independent", "mi-adjacent-additions", "mi-strict-chunked",
    "same-entity-claimed", "same-entity-unclaimed", "same-file-additions", "stale-behavior",
    "stale-signature",
}  # fmt: skip


def test_all_scenarios_load() -> None:
    scenarios = load_scenarios(SCENARIOS)
    assert {s.name for s in scenarios} == EXPECTED
    for scenario in scenarios:
        assert scenario.description and scenario.collision.kind
        assert list(scenario.acceptance_dir.glob("test_accept_*.py")), scenario.name
        for agent in scenario.agents:
            steps = yaml.safe_load((scenario.directory / agent["script"]).read_text())["steps"]
            assert steps, (scenario.name, agent["id"])


@pytest.mark.parametrize("configuration", list(CONFIGURATIONS.values()), ids=lambda c: c.name)
def test_run_config_per_configuration(configuration: object, tmp_path: Path) -> None:
    for scenario in load_scenarios(SCENARIOS):
        config = scenario.run_config(tmp_path, configuration, port=9999)  # type: ignore[arg-type]
        assert config.proxy.upstream_url == "fake" and config.proxy.port == 9999
        assert config.layers.gate is configuration.gate  # type: ignore[attr-defined]
        has_resolver = configuration is ALL and scenario.resolver is not None
        assert (config.merge.resolver is not None) is has_resolver
        assert all(a.script is not None and a.script.exists() for a in config.agents)


def test_collision_entities_exist_in_the_sample_shop() -> None:
    index = FingerprintIndex.from_repo(SAMPLE_REPO)
    known = {r.id for r in index.entities()}
    for scenario in load_scenarios(SCENARIOS):
        if scenario.repo.name == "sample-shop":
            assert set(scenario.collision.entities) <= known, scenario.name


def test_none_configuration_switches_every_layer_off() -> None:
    assert (NONE.claims, NONE.notices, NONE.gate, NONE.resolver, NONE.needs_weave) == (
        False, False, False, False, False,
    )  # fmt: skip
