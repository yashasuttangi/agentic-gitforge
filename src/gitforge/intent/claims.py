"""Claim service: the one path through which agents claim and release entities.

It asks the coordinator (Weave or in-memory), publishes claim events, and tells the
staleness engine, which raises *predicted* notices for agents that have the entity in context.

Agents run unattended, so a rejected claim must not be a dead end. An agent can wait for a
held entity (:meth:`ClaimService.wait_for`): waiters queue per entity in arrival order, and
a released claim passes straight to the next waiter. When a holder releases an entity it
changed while others wait for it, the hand-over is deferred until the change has landed on
the target branch (:meth:`ClaimService.settle`), so the next agent builds on it instead of
editing the old version. A wait that would close a cycle of agents waiting on each other is
refused at once as a deadlock (docs/decisions/0015-waiting-and-coordination.md).
"""

import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from enum import StrEnum
from pathlib import Path

from gitforge.events.bus import EventBus
from gitforge.events.models import (
    ClaimAcquired,
    ClaimRejected,
    ClaimReleased,
    ClaimReleaseDeferred,
    ClaimWaitEnded,
    ClaimWaiting,
    DeadlockDetected,
    Event,
    WaitOutcome,
)
from gitforge.intent.coordinator import Coordinator
from gitforge.perception.service import PerceptionService
from gitforge.staleness.engine import StalenessEngine

UnlandedCheck = Callable[[str, str], bool]
"""(agent id, entity id) -> True if the agent changed the entity and that change is not on
the target branch yet."""


class ClaimStatus(StrEnum):
    CLAIMED = "claimed"
    ALREADY_HELD = "already_held"
    REJECTED = "rejected"


class ReleaseStatus(StrEnum):
    RELEASED = "released"
    DEFERRED = "deferred"  # passes to the next waiter once the holder's change lands
    NOT_HELD = "not_held"


@dataclass(frozen=True)
class ClaimResult:
    status: ClaimStatus
    entity_id: str
    holders: list[str] = field(default_factory=list)  # current holders when rejected
    watchers: list[str] = field(default_factory=list)  # other agents with it in context
    waiting: int = 0  # agents already queued for it (when rejected)


@dataclass(frozen=True)
class WaitResult:
    status: WaitOutcome
    entity_id: str
    holders: list[str] = field(default_factory=list)  # who held it when the wait began
    cycle: list[str] = field(default_factory=list)  # deadlock: the waiting agents involved
    waited_s: float = 0.0


@dataclass
class _Moves:
    """Claim changes made under the lock, announced (events, engine) after it is released."""

    released: list[tuple[str, str]] = field(default_factory=list)  # (agent, entity)
    acquired: list[tuple[str, str]] = field(default_factory=list)
    events: list[Event] = field(default_factory=list)


class ClaimService:
    """``announce_watchers=False`` keeps claim results from promising warnings that will not
    be delivered (staleness notices switched off). ``has_unlanded_change`` enables deferred
    hand-overs; without it a released claim passes to the next waiter at once."""

    def __init__(
        self,
        coordinator: Coordinator,
        engine: StalenessEngine,
        bus: EventBus,
        announce_watchers: bool = True,
        has_unlanded_change: UnlandedCheck | None = None,
    ) -> None:
        self.coordinator = coordinator
        self.engine = engine
        self.bus = bus
        self.announce_watchers = announce_watchers
        self.has_unlanded_change = has_unlanded_change
        self._active: dict[str, str] = {}  # entity -> holder, for claims made through here
        self._lock = threading.Lock()
        self._changed = threading.Condition(self._lock)
        self._queues: dict[str, list[str]] = {}  # entity -> waiting agents, in arrival order
        self._waiting: dict[str, str] = {}  # agent -> the entity it waits for
        self._granted: set[tuple[str, str]] = set()  # (agent, entity) handed to a waiter
        self._priority: dict[str, str] = {}  # entity -> agent who gets it next (coordinator)
        self._deferred: set[str] = set()  # entities to hand over once the change lands
        self._gone: set[str] = set()  # agents that exited: never queued or handed claims

    # --- claiming -------------------------------------------------------------------

    def claim(self, agent_id: str, entity_id: str) -> ClaimResult:
        with self._lock:
            already = self._active.get(entity_id) == agent_id
            queued = bool(self._queues.get(entity_id)) and not already
            acquired = not queued and self.coordinator.claim(agent_id, entity_id)
            if acquired:
                self._active[entity_id] = agent_id
            holders = [] if acquired else self._holders(entity_id)
            waiting = len(self._queues.get(entity_id, ()))
        watchers = self._watchers(agent_id, entity_id)

        if not acquired:
            self.bus.publish(ClaimRejected(agent_id=agent_id, entity_id=entity_id, holders=holders))
            return ClaimResult(ClaimStatus.REJECTED, entity_id, holders, watchers, waiting)
        if already:
            return ClaimResult(ClaimStatus.ALREADY_HELD, entity_id, watchers=watchers)
        self.bus.publish(ClaimAcquired(agent_id=agent_id, entity_id=entity_id))
        self.engine.record_claim(agent_id, entity_id)
        return ClaimResult(ClaimStatus.CLAIMED, entity_id, watchers=watchers)

    def wait_for(self, agent_id: str, entity_id: str, timeout_s: float) -> WaitResult:
        """Block until ``agent_id`` holds ``entity_id``, the wait times out, or it is
        cancelled. A free entity is claimed at once; a wait that would deadlock is refused."""
        started = time.monotonic()
        moves = _Moves()
        with self._lock:
            result = self._enqueue(agent_id, entity_id, moves)
        self._announce(moves)
        if result is not None:
            return result

        holders = self._holders_snapshot(entity_id)  # granted: who held it before
        deadline = started + timeout_s
        with self._changed:
            while True:
                if (agent_id, entity_id) in self._granted:
                    self._granted.discard((agent_id, entity_id))
                    outcome = WaitOutcome.GRANTED
                    break
                remaining = deadline - time.monotonic()
                if agent_id in self._gone or remaining <= 0:
                    self._dequeue(agent_id, entity_id)
                    timed_out = agent_id not in self._gone
                    outcome = WaitOutcome.TIMED_OUT if timed_out else WaitOutcome.CANCELLED
                    holders = self._holders(entity_id)  # who still holds it
                    break
                self._changed.wait(remaining)
        waited = time.monotonic() - started
        self.bus.publish(
            ClaimWaitEnded(
                agent_id=agent_id,
                entity_id=entity_id,
                outcome=outcome,
                waited_ms=int(waited * 1000),
            )
        )
        return WaitResult(outcome, entity_id, holders, waited_s=waited)

    # --- releasing ------------------------------------------------------------------

    def release(self, agent_id: str, entity_id: str) -> bool:
        """Release a claim held by ``agent_id`` now, passing it to the next waiter (if any).
        False if it did not hold one."""
        moves = _Moves()
        with self._lock:
            released = self._release(agent_id, entity_id, moves)
        self._announce(moves)
        return released

    def request_release(self, agent_id: str, entity_id: str) -> ReleaseStatus:
        """An agent's ``release_entity``: released now, or (if others wait for an entity the
        agent changed and that change has not landed) once the change lands."""
        with self._lock:
            if self._active.get(entity_id) != agent_id:
                return ReleaseStatus.NOT_HELD
            waiting = [a for a in self._queues.get(entity_id, ()) if a not in self._gone]
        check = self.has_unlanded_change
        if waiting and check is not None and check(agent_id, entity_id):
            with self._lock:
                deferred = self._active.get(entity_id) == agent_id
                if deferred:
                    self._deferred.add(entity_id)
            if deferred:
                self.bus.publish(
                    ClaimReleaseDeferred(agent_id=agent_id, entity_id=entity_id, waiting=waiting)
                )
                return ReleaseStatus.DEFERRED
        released = self.release(agent_id, entity_id)
        return ReleaseStatus.RELEASED if released else ReleaseStatus.NOT_HELD

    def settle(self) -> list[str]:
        """Complete deferred releases whose change has landed (call after each landing).
        Returns the entities handed over."""
        with self._lock:
            deferred = [(e, self._active[e]) for e in sorted(self._deferred) if e in self._active]
            self._deferred &= {e for e, _ in deferred}
        check = self.has_unlanded_change
        done = [(e, h) for e, h in deferred if check is None or not check(h, e)]
        return [e for e, holder in done if self.release(holder, e)]

    def release_all(self, agent_id: str) -> list[str]:
        """Release every claim of ``agent_id`` now (e.g. when the agent exits)."""
        with self._lock:
            held = sorted(e for e, holder in self._active.items() if holder == agent_id)
        return [e for e in held if self.release(agent_id, e)]

    def agent_exited(self, agent_id: str) -> list[str]:
        """``agent_id`` is gone: cancel its wait, drop it from every queue, and release its
        claims to the next waiters. Returns the released entities."""
        with self._changed:
            self._gone.add(agent_id)
            for queue in self._queues.values():
                if agent_id in queue:
                    queue.remove(agent_id)
            self._changed.notify_all()
        return self.release_all(agent_id)

    def cancel_all(self) -> None:
        """End every wait (the run is stopping)."""
        with self._changed:
            self._gone.update(self._waiting)
            self._changed.notify_all()

    # --- coordinator decisions --------------------------------------------------------

    def prioritize(self, agent_id: str, entity_id: str) -> None:
        """Hand ``entity_id`` to ``agent_id`` next, ahead of the queue."""
        with self._lock:
            self._priority[entity_id] = agent_id

    def grant(self, agent_id: str, entity_id: str) -> bool:
        """Give ``agent_id`` the claim if the entity is free (or already its). Otherwise it
        gets the entity next (see :meth:`prioritize`). True if it holds the claim now."""
        moves = _Moves()
        with self._lock:
            holder = self._active.get(entity_id)
            if holder is None and self.coordinator.claim(agent_id, entity_id):
                waiting = self._waiting.get(agent_id) == entity_id
                self._dequeue(agent_id, entity_id)
                self._active[entity_id] = agent_id
                if waiting:
                    self._granted.add((agent_id, entity_id))
                    self._changed.notify_all()
                moves.acquired.append((agent_id, entity_id))
                holder = agent_id
            if holder != agent_id:
                self._priority[entity_id] = agent_id
        self._announce(moves)
        return holder == agent_id

    # --- queries ----------------------------------------------------------------------

    def active_claims(self) -> dict[str, str]:
        """Entity id -> holder for claims made through this service."""
        with self._lock:
            return dict(self._active)

    def waits(self) -> dict[str, str]:
        """Agent id -> the entity it is waiting for."""
        with self._lock:
            return dict(self._waiting)

    def queue(self, entity_id: str) -> list[str]:
        """Agents waiting for ``entity_id``, next first."""
        with self._lock:
            return list(self._queues.get(entity_id, ()))

    def deferred(self) -> set[str]:
        with self._lock:
            return set(self._deferred)

    # --- internals ----------------------------------------------------------------------

    def _enqueue(self, agent_id: str, entity_id: str, moves: _Moves) -> WaitResult | None:
        """Claim now, refuse, or queue (returns ``None``). Call with the lock held."""
        if agent_id in self._gone:
            return WaitResult(WaitOutcome.CANCELLED, entity_id)
        holder = self._active.get(entity_id)
        if holder == agent_id:
            return WaitResult(WaitOutcome.ALREADY_HELD, entity_id)
        free = holder is None and not self._queues.get(entity_id)
        if free and self.coordinator.claim(agent_id, entity_id):
            self._active[entity_id] = agent_id
            moves.acquired.append((agent_id, entity_id))
            return WaitResult(WaitOutcome.GRANTED, entity_id)
        holders = self._holders(entity_id)
        cycle = self._cycle(agent_id, holders)
        if cycle:
            moves.events.append(
                DeadlockDetected(agent_id=agent_id, entity_id=entity_id, cycle=cycle)
            )
            return WaitResult(WaitOutcome.DEADLOCK, entity_id, holders, cycle)
        queue = self._queues.setdefault(entity_id, [])
        if agent_id not in queue:
            queue.append(agent_id)
        self._waiting[agent_id] = entity_id
        moves.events.append(
            ClaimWaiting(
                agent_id=agent_id,
                entity_id=entity_id,
                holders=holders,
                position=queue.index(agent_id) + 1,
            )
        )
        return None

    def _dequeue(self, agent_id: str, entity_id: str) -> None:
        queue = self._queues.get(entity_id, [])
        if agent_id in queue:
            queue.remove(agent_id)
        if not queue:
            self._queues.pop(entity_id, None)
        if self._waiting.get(agent_id) == entity_id:
            del self._waiting[agent_id]

    def _release(self, agent_id: str, entity_id: str, moves: _Moves) -> bool:
        """Release and hand over to the next waiter. Call with the lock held."""
        if self._active.get(entity_id) != agent_id:
            return False
        self.coordinator.release(agent_id, entity_id)
        del self._active[entity_id]
        self._deferred.discard(entity_id)
        moves.released.append((agent_id, entity_id))
        self._hand_over(entity_id, moves)
        return True

    def _hand_over(self, entity_id: str, moves: _Moves) -> None:
        candidates = list(self._queues.get(entity_id, ()))
        chosen = self._priority.pop(entity_id, None)
        if chosen is not None and chosen not in self._gone:
            candidates = [chosen, *(a for a in candidates if a != chosen)]
        for agent_id in candidates:
            if agent_id in self._gone:
                continue
            if not self.coordinator.claim(agent_id, entity_id):
                return  # held outside GitForge: waiters keep waiting (and may time out)
            waiting = self._waiting.get(agent_id) == entity_id
            self._dequeue(agent_id, entity_id)
            self._active[entity_id] = agent_id
            if waiting:
                self._granted.add((agent_id, entity_id))
            moves.acquired.append((agent_id, entity_id))
            self._changed.notify_all()
            return

    def _holders(self, entity_id: str) -> list[str]:
        holder = self._active.get(entity_id)
        return [holder] if holder else sorted(self.coordinator.holders(entity_id))

    def _holders_snapshot(self, entity_id: str) -> list[str]:
        with self._lock:
            return self._holders(entity_id)

    def _cycle(self, waiter: str, holders: list[str]) -> list[str]:
        """Agents that would wait on each other in a cycle through ``waiter``, or []."""
        seen: set[str] = set()
        stack = [[waiter, holder] for holder in reversed(holders)]
        while stack:
            path = stack.pop()
            agent = path[-1]
            if agent == waiter:
                return path[:-1]
            if agent in seen:
                continue
            seen.add(agent)
            entity = self._waiting.get(agent)
            holder = self._active.get(entity) if entity is not None else None
            if holder is not None:
                stack.append([*path, holder])
        return []

    def _watchers(self, agent_id: str, entity_id: str) -> list[str]:
        if not self.announce_watchers:
            return []
        return [a for a in self.engine.agents_seeing(entity_id) if a != agent_id]

    def _announce(self, moves: _Moves) -> None:
        for agent_id, entity_id in moves.released:
            self.engine.record_release(agent_id, entity_id)
            self.bus.publish(ClaimReleased(agent_id=agent_id, entity_id=entity_id))
        for agent_id, entity_id in moves.acquired:
            self.bus.publish(ClaimAcquired(agent_id=agent_id, entity_id=entity_id))
            self.engine.record_claim(agent_id, entity_id)
        for event in moves.events:
            self.bus.publish(event)


class EntityNotFound(LookupError):
    pass


def resolve_entity(perception: PerceptionService, agent_id: str, file_path: str, name: str) -> str:
    """Turn a tool call's ``(file_path, entity_name)`` into an entity id.

    ``file_path`` may be absolute (inside the agent's worktree) or repo-relative. ``name`` may
    be a qualified name (``Cart.add_item``) or, when unambiguous, a short name (``add_item``).
    """
    root = perception.root(agent_id).resolve()
    path = Path(file_path)
    if path.is_absolute():
        try:
            path = path.resolve().relative_to(root)
        except ValueError as exc:
            raise EntityNotFound(f"{file_path} is outside your workspace") from exc
    file = path.as_posix()

    entities = perception.entities_in(agent_id, file)
    if not entities:
        raise EntityNotFound(f"no functions, methods or classes found in {file}")
    exact = [e for e in entities if e.qualname == name]
    matches = exact or [e for e in entities if e.qualname.rsplit(".", 1)[-1] == name]
    if len(matches) == 1:
        return matches[0].id
    if not matches:
        names = ", ".join(e.qualname for e in entities)
        raise EntityNotFound(f"{name!r} not found in {file}. Entities: {names}")
    options = ", ".join(e.qualname for e in matches)
    raise EntityNotFound(f"{name!r} is ambiguous in {file}; use one of: {options}")
