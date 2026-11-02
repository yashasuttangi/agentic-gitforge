"""Claim service: the one path through which agents claim and release entities.

It asks the coordinator (Weave or in-memory), publishes claim events, and tells the
staleness engine, which raises *predicted* notices for agents that have the entity in context.
"""

import threading
from dataclasses import dataclass, field
from enum import StrEnum
from pathlib import Path

from gitforge.events.bus import EventBus
from gitforge.events.models import ClaimAcquired, ClaimRejected, ClaimReleased
from gitforge.intent.coordinator import Coordinator
from gitforge.perception.service import PerceptionService
from gitforge.staleness.engine import StalenessEngine


class ClaimStatus(StrEnum):
    CLAIMED = "claimed"
    ALREADY_HELD = "already_held"
    REJECTED = "rejected"


@dataclass(frozen=True)
class ClaimResult:
    status: ClaimStatus
    entity_id: str
    holders: list[str] = field(default_factory=list)  # current holders when rejected
    watchers: list[str] = field(default_factory=list)  # other agents with it in context


class ClaimService:
    """``announce_watchers=False`` keeps claim results from promising warnings that will not
    be delivered (staleness notices switched off)."""

    def __init__(
        self,
        coordinator: Coordinator,
        engine: StalenessEngine,
        bus: EventBus,
        announce_watchers: bool = True,
    ) -> None:
        self.coordinator = coordinator
        self.engine = engine
        self.bus = bus
        self.announce_watchers = announce_watchers
        self._active: dict[str, str] = {}  # entity -> holder, for claims made through here
        self._lock = threading.Lock()

    def claim(self, agent_id: str, entity_id: str) -> ClaimResult:
        with self._lock:
            already = self._active.get(entity_id) == agent_id
            acquired = self.coordinator.claim(agent_id, entity_id)
            if acquired:
                self._active[entity_id] = agent_id
            holders = [] if acquired else sorted(self.coordinator.holders(entity_id))
        watchers = [a for a in self.engine.agents_seeing(entity_id) if a != agent_id]
        if not self.announce_watchers:
            watchers = []

        if not acquired:
            self.bus.publish(ClaimRejected(agent_id=agent_id, entity_id=entity_id, holders=holders))
            return ClaimResult(ClaimStatus.REJECTED, entity_id, holders, watchers)
        if already:
            return ClaimResult(ClaimStatus.ALREADY_HELD, entity_id, watchers=watchers)
        self.bus.publish(ClaimAcquired(agent_id=agent_id, entity_id=entity_id))
        self.engine.record_claim(agent_id, entity_id)
        return ClaimResult(ClaimStatus.CLAIMED, entity_id, watchers=watchers)

    def release(self, agent_id: str, entity_id: str) -> bool:
        """Release a claim held by ``agent_id``. False if it did not hold one."""
        with self._lock:
            if self._active.get(entity_id) != agent_id:
                return False
            self.coordinator.release(agent_id, entity_id)
            del self._active[entity_id]
        self.engine.record_release(agent_id, entity_id)
        self.bus.publish(ClaimReleased(agent_id=agent_id, entity_id=entity_id))
        return True

    def release_all(self, agent_id: str) -> list[str]:
        """Release every claim of ``agent_id`` (e.g. when the agent exits)."""
        with self._lock:
            held = sorted(e for e, holder in self._active.items() if holder == agent_id)
        return [e for e in held if self.release(agent_id, e)]

    def active_claims(self) -> dict[str, str]:
        """Entity id -> holder for claims made through this service."""
        with self._lock:
            return dict(self._active)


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
