"""Layer configurations compared by the evaluation (DEVELOPMENT.md §8, phase 6).

Each one adds a layer to the previous. Perception runs in all of them, so staleness an agent
was never told about is still measured.
"""

from dataclasses import dataclass


@dataclass(frozen=True)
class Configuration:
    name: str
    description: str
    engine: str  # merge engine: "git" or "weave"
    coordinator: str  # claim store: "memory" or "weave"
    claims: bool  # claim tools offered
    notices: bool  # staleness notices injected
    gate: bool  # merges must pass the tests to land
    resolver: bool  # same-entity conflicts go to the scenario's resolver, if it has one

    @property
    def needs_weave(self) -> bool:
        return "weave" in (self.engine, self.coordinator)


NONE = Configuration(
    "none", "plain git merges, nothing else", "git", "memory", False, False, False, False
)
WEAVE = Configuration(
    "weave", "Weave merges and claims", "weave", "weave", True, False, False, False
)
WEAVE_PERCEPTION = Configuration(
    "weave+perception",
    "Weave plus staleness notices and claim warnings",
    "weave",
    "weave",
    True,
    True,
    False,
    False,
)
ALL = Configuration(
    "all",
    "every layer: plus the test gate and the resolver",
    "weave",
    "weave",
    True,
    True,
    True,
    True,
)

CONFIGURATIONS = {c.name: c for c in (NONE, WEAVE, WEAVE_PERCEPTION, ALL)}
