"""Waiting for claimed entities: queues, hand-overs, deferred releases and deadlocks."""

import threading
import time
from collections.abc import Callable

from gitforge.events.bus import EventBus, EventCollector
from gitforge.events.models import (
    ClaimAcquired,
    ClaimReleaseDeferred,
    ClaimWaitEnded,
    ClaimWaiting,
    DeadlockDetected,
    WaitOutcome,
)
from gitforge.intent.claims import ClaimService, ReleaseStatus, WaitResult
from gitforge.intent.coordinator import InMemoryCoordinator
from gitforge.staleness.engine import StalenessEngine

PRICE = "shop/pricing.py::calculate_price"
TAX = "shop/pricing.py::calculate_tax"
AGENTS = ("dev-1", "dev-2", "dev-3")


def make_service(
    unlanded: set[tuple[str, str]] | None = None,
) -> tuple[ClaimService, EventCollector]:
    bus = EventBus()
    events = EventCollector(bus)
    engine = StalenessEngine(bus)
    for agent in AGENTS:
        engine.add_agent(agent)
    check: Callable[[str, str], bool] | None = None
    if unlanded is not None:
        check = lambda agent, entity: (agent, entity) in unlanded  # noqa: E731
    return ClaimService(InMemoryCoordinator(), engine, bus, has_unlanded_change=check), events


class Waiter:
    """Runs ``wait_for`` on a thread and keeps the result."""

    def __init__(self, service: ClaimService, agent: str, entity: str, timeout_s: float = 5.0):
        self.result: WaitResult | None = None
        self._thread = threading.Thread(
            target=lambda: setattr(self, "result", service.wait_for(agent, entity, timeout_s))
        )
        self._thread.start()
        _until(lambda: service.waits().get(agent) == entity or self.result is not None)

    def join(self) -> WaitResult:
        self._thread.join(5.0)
        assert self.result is not None, "wait did not finish"
        return self.result


def _until(condition: Callable[[], bool], timeout_s: float = 5.0) -> None:
    deadline = time.monotonic() + timeout_s
    while not condition():
        assert time.monotonic() < deadline, "condition not reached"
        time.sleep(0.01)


def test_free_entity_is_claimed_at_once() -> None:
    service, _ = make_service()
    assert service.wait_for("dev-1", PRICE, 1.0).status is WaitOutcome.GRANTED
    assert service.wait_for("dev-1", PRICE, 1.0).status is WaitOutcome.ALREADY_HELD
    assert service.active_claims() == {PRICE: "dev-1"}


def test_release_hands_the_claim_to_the_waiter() -> None:
    service, events = make_service()
    service.claim("dev-2", PRICE)
    waiter = Waiter(service, "dev-1", PRICE)
    assert service.queue(PRICE) == ["dev-1"]
    [waiting] = events.of(ClaimWaiting)
    assert (waiting.holders, waiting.position) == (["dev-2"], 1)

    assert service.request_release("dev-2", PRICE) is ReleaseStatus.RELEASED
    result = waiter.join()
    assert (result.status, result.holders) == (WaitOutcome.GRANTED, ["dev-2"])
    assert service.active_claims() == {PRICE: "dev-1"}
    assert service.queue(PRICE) == [] and service.waits() == {}
    assert [e.agent_id for e in events.of(ClaimAcquired)] == ["dev-2", "dev-1"]
    assert [e.outcome for e in events.of(ClaimWaitEnded)] == [WaitOutcome.GRANTED]


def test_waiters_are_served_in_arrival_order() -> None:
    service, _ = make_service()
    service.claim("dev-1", PRICE)
    second = Waiter(service, "dev-2", PRICE)
    third = Waiter(service, "dev-3", PRICE)
    assert service.queue(PRICE) == ["dev-2", "dev-3"]

    service.release("dev-1", PRICE)
    assert second.join().status is WaitOutcome.GRANTED
    assert third.result is None  # still waiting: dev-2 holds it now
    service.release("dev-2", PRICE)
    assert third.join().status is WaitOutcome.GRANTED


def test_queued_entity_cannot_be_claimed_past_the_queue() -> None:
    service, _ = make_service()
    service.claim("dev-1", PRICE)
    waiter = Waiter(service, "dev-2", PRICE)
    rejected = service.claim("dev-3", PRICE)
    assert (rejected.holders, rejected.waiting) == (["dev-1"], 1)
    service.release("dev-1", PRICE)
    assert waiter.join().status is WaitOutcome.GRANTED


def test_release_of_an_unlanded_change_waits_for_the_landing() -> None:
    unlanded = {("dev-2", PRICE)}
    service, events = make_service(unlanded)
    service.claim("dev-2", PRICE)
    waiter = Waiter(service, "dev-1", PRICE)

    assert service.request_release("dev-2", PRICE) is ReleaseStatus.DEFERRED
    assert service.active_claims() == {PRICE: "dev-2"} and service.deferred() == {PRICE}
    [deferred] = events.of(ClaimReleaseDeferred)
    assert deferred.waiting == ["dev-1"]
    assert service.settle() == []  # not landed yet

    unlanded.clear()  # dev-2's change landed on the target branch
    assert service.settle() == [PRICE]
    assert waiter.join().status is WaitOutcome.GRANTED
    assert service.active_claims() == {PRICE: "dev-1"} and service.deferred() == set()


def test_release_without_waiters_is_immediate_even_when_unlanded() -> None:
    service, _ = make_service({("dev-2", PRICE)})
    service.claim("dev-2", PRICE)
    assert service.request_release("dev-2", PRICE) is ReleaseStatus.RELEASED
    assert service.request_release("dev-2", PRICE) is ReleaseStatus.NOT_HELD


def test_wait_times_out() -> None:
    service, events = make_service()
    service.claim("dev-2", PRICE)
    result = service.wait_for("dev-1", PRICE, 0.05)
    assert (result.status, result.holders) == (WaitOutcome.TIMED_OUT, ["dev-2"])
    assert service.queue(PRICE) == [] and service.waits() == {}
    assert [e.outcome for e in events.of(ClaimWaitEnded)] == [WaitOutcome.TIMED_OUT]


def test_exit_cancels_the_wait_and_passes_claims_on() -> None:
    service, _ = make_service()
    service.claim("dev-1", PRICE)
    service.claim("dev-2", TAX)
    leaving = Waiter(service, "dev-2", PRICE)
    staying = Waiter(service, "dev-3", TAX)

    assert service.agent_exited("dev-2") == [TAX]
    assert leaving.join().status is WaitOutcome.CANCELLED
    assert staying.join().status is WaitOutcome.GRANTED
    assert service.wait_for("dev-2", PRICE, 1.0).status is WaitOutcome.CANCELLED
    service.release("dev-1", PRICE)
    assert service.active_claims() == {TAX: "dev-3"}  # nothing handed to the gone agent


def test_cancel_all_ends_every_wait() -> None:
    service, _ = make_service()
    service.claim("dev-1", PRICE)
    waiter = Waiter(service, "dev-2", PRICE)
    service.cancel_all()
    assert waiter.join().status is WaitOutcome.CANCELLED


def test_wait_that_closes_a_cycle_is_a_deadlock() -> None:
    service, events = make_service()
    service.claim("dev-1", PRICE)
    service.claim("dev-2", TAX)
    first = Waiter(service, "dev-1", TAX)  # dev-1 waits for dev-2

    result = service.wait_for("dev-2", PRICE, 5.0)  # dev-2 would wait for dev-1: refused
    assert (result.status, result.cycle) == (WaitOutcome.DEADLOCK, ["dev-2", "dev-1"])
    [deadlock] = events.of(DeadlockDetected)
    assert (deadlock.agent_id, deadlock.entity_id, deadlock.cycle) == (
        "dev-2", PRICE, ["dev-2", "dev-1"]
    )  # fmt: skip
    assert service.queue(PRICE) == []

    service.release("dev-2", TAX)  # e.g. on a coordinator's decision
    assert first.join().status is WaitOutcome.GRANTED


def test_longer_cycles_are_found() -> None:
    service, _ = make_service()
    entities = ["a.py::f", "a.py::g", "a.py::h"]
    for agent, entity in zip(AGENTS, entities, strict=True):
        service.claim(agent, entity)
    waiters = [Waiter(service, "dev-1", entities[1]), Waiter(service, "dev-2", entities[2])]
    result = service.wait_for("dev-3", entities[0], 5.0)
    assert result.cycle == ["dev-3", "dev-1", "dev-2"]
    service.cancel_all()
    for waiter in waiters:
        waiter.join()


def test_grant_and_prioritize() -> None:
    service, _ = make_service()
    service.claim("dev-1", PRICE)
    second = Waiter(service, "dev-2", PRICE)
    third = Waiter(service, "dev-3", PRICE)

    assert not service.grant("dev-3", PRICE)  # held: dev-3 goes next instead
    service.release("dev-1", PRICE)
    assert third.join().status is WaitOutcome.GRANTED
    assert second.result is None

    service.release("dev-3", PRICE)
    assert second.join().status is WaitOutcome.GRANTED
    service.release("dev-2", PRICE)
    assert service.grant("dev-1", PRICE)  # free: claimed at once
    assert service.active_claims() == {PRICE: "dev-1"}


def test_grant_wakes_a_waiter_of_a_free_entity() -> None:
    service = make_service()[0]
    service.claim("dev-1", PRICE)
    waiter = Waiter(service, "dev-2", PRICE)
    with service._lock:  # simulate an entity freed outside the queue (e.g. a forced release)
        service.coordinator.release("dev-1", PRICE)
        del service._active[PRICE]
    assert service.grant("dev-2", PRICE)
    assert waiter.join().status is WaitOutcome.GRANTED
