"""One contract, two implementations: InMemoryCoordinator and WeaveCoordinator (real Weave)."""

from collections.abc import Callable
from pathlib import Path

import pytest

from gitforge.intent.coordinator import Coordinator, InMemoryCoordinator
from gitforge.intent.weave import WeaveCoordinator, WeaveError
from tests.conftest import requires_weave

PRICE = "shop/pricing.py::calculate_price"
TAX = "shop/pricing.py::calculate_tax"
ADD_ITEM = "shop/cart.py::Cart.add_item"

Factory = Callable[[Path], Coordinator]
FACTORIES = [
    pytest.param(lambda repo: InMemoryCoordinator(), id="memory"),
    pytest.param(WeaveCoordinator, id="weave", marks=requires_weave),
]


@pytest.fixture(params=FACTORIES)
def coordinator(request: pytest.FixtureRequest, git_repo: Path) -> Coordinator:
    factory: Factory = request.param
    return factory(git_repo)


def test_claim_is_exclusive(coordinator: Coordinator) -> None:
    assert coordinator.claim("dev-1", PRICE)
    assert coordinator.claim("dev-1", PRICE)  # re-claiming your own claim is fine
    assert not coordinator.claim("dev-2", PRICE)
    assert coordinator.holders(PRICE) == {"dev-1"}
    assert coordinator.holders(TAX) == set()


def test_only_the_holder_can_release(coordinator: Coordinator) -> None:
    coordinator.claim("dev-1", PRICE)
    coordinator.release("dev-2", PRICE)  # not the holder: no effect
    assert coordinator.holders(PRICE) == {"dev-1"}
    coordinator.release("dev-1", PRICE)
    assert coordinator.holders(PRICE) == set()
    assert coordinator.claim("dev-2", PRICE)


def test_claims_of(coordinator: Coordinator) -> None:
    coordinator.claim("dev-1", PRICE)
    coordinator.claim("dev-1", ADD_ITEM)
    coordinator.claim("dev-2", TAX)
    assert coordinator.claims_of("dev-1") == {PRICE, ADD_ITEM}
    assert coordinator.claims_of("dev-3") == set()


@requires_weave
def test_weave_stores_claims_in_the_main_repo(git_repo: Path) -> None:
    WeaveCoordinator(git_repo).claim("dev-1", PRICE)
    assert (git_repo / ".weave/state.automerge").exists()
    # A second coordinator (e.g. after a restart) sees the same store.
    assert WeaveCoordinator(git_repo).holders(PRICE) == {"dev-1"}


@requires_weave
def test_weave_unknown_entity_raises(git_repo: Path) -> None:
    with pytest.raises(WeaveError, match="not found"):
        WeaveCoordinator(git_repo).claim("dev-1", "shop/pricing.py::no_such_function")
