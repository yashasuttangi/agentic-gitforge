"""Staleness engine: compares what each agent has seen with what others changed.

Rules (DEVELOPMENT.md §6), for agent A with entity e in its latest context at version v:

    predicted  another agent B holds a claim on e
    pending    another agent B's worktree has e at a version != v
    confirmed  e changed on the target branch since A's base, to a version != v
               (and not to A's own worktree version: A's own landed change is not news to A)

Each (agent, entity, new version) is notified at most once; predicted notices once per
(agent, entity, claiming agent). A queued notice is re-checked right before delivery and
dropped (with an event) if its cause no longer holds.
"""

import threading
from collections.abc import Mapping
from dataclasses import dataclass

from gitforge.events.bus import EventBus
from gitforge.events.models import (
    Event,
    NoticeDelivered,
    NoticeDropped,
    StalenessDetected,
    StalenessKind,
)

NoticeKey = tuple[str, str, str | None]  # agent, entity, new version (or claim marker)


@dataclass(frozen=True)
class Notice:
    kind: StalenessKind
    agent_id: str
    entity_id: str
    seen_version: str
    new_version: str | None  # None: entity deleted
    cause_agent_id: str | None  # None: the cause is the target branch

    @property
    def key(self) -> NoticeKey:
        if self.kind is StalenessKind.PREDICTED:
            return (self.agent_id, self.entity_id, f"claimed-by:{self.cause_agent_id}")
        return (self.agent_id, self.entity_id, self.new_version)


@dataclass
class _Agent:
    context: dict[str, str]  # entity -> version seen in the latest call
    changes: dict[str, str | None]  # entity -> current worktree version (changed only)
    main: dict[str, tuple[str | None, str | None]]  # entity -> (version at base, on main now)
    queued: dict[NoticeKey, Notice]


class StalenessEngine:
    def __init__(self, bus: EventBus | None = None) -> None:
        self._bus = bus
        self._agents: dict[str, _Agent] = {}
        self._notified: set[NoticeKey] = set()
        self._claims: dict[str, set[str]] = {}  # entity -> agents holding a claim
        self._lock = threading.Lock()

    def add_agent(self, agent_id: str) -> None:
        with self._lock:
            self._agents.setdefault(agent_id, _Agent({}, {}, {}, {}))

    # --- inputs ---------------------------------------------------------------

    def update_context(self, agent_id: str, context: Mapping[str, str]) -> list[Notice]:
        """Replace ``agent_id``'s context set (from its latest model call)."""
        with self._lock:
            agent = self._agents[agent_id]
            agent.context = dict(context)
            queued = [n for e in agent.context for n in self._check(agent_id, e)]
        return self._emit_detected(queued)

    def record_change(
        self, agent_id: str, entity_id: str, base_version: str | None, new_version: str | None
    ) -> list[Notice]:
        """Entity ``entity_id`` in ``agent_id``'s worktree is now ``new_version``
        (equal to ``base_version`` means it was reverted)."""
        with self._lock:
            changes = self._agents[agent_id].changes
            if base_version == new_version:
                changes.pop(entity_id, None)
            else:
                changes[entity_id] = new_version
            queued = self._check_everyone(entity_id)
        return self._emit_detected(queued)

    def record_main_change(
        self, entity_id: str, old_version: str | None, new_version: str | None
    ) -> list[Notice]:
        """``entity_id`` moved from ``old_version`` to ``new_version`` on the target branch."""
        with self._lock:
            for agent in self._agents.values():
                base = agent.main[entity_id][0] if entity_id in agent.main else old_version
                if new_version == base:
                    agent.main.pop(entity_id, None)
                else:
                    agent.main[entity_id] = (base, new_version)
            queued = self._check_everyone(entity_id)
        return self._emit_detected(queued)

    def record_claim(self, agent_id: str, entity_id: str) -> list[Notice]:
        """``agent_id`` now holds a claim on ``entity_id``."""
        with self._lock:
            self._claims.setdefault(entity_id, set()).add(agent_id)
            queued = self._check_everyone(entity_id)
        return self._emit_detected(queued)

    def record_release(self, agent_id: str, entity_id: str) -> None:
        """``agent_id`` released ``entity_id``. Queued predicted notices drop on delivery."""
        with self._lock:
            holders = self._claims.get(entity_id, set())
            holders.discard(agent_id)
            if not holders:
                self._claims.pop(entity_id, None)

    def agents_seeing(self, entity_id: str) -> list[str]:
        """Agents whose latest context contains ``entity_id``."""
        with self._lock:
            return sorted(a for a, agent in self._agents.items() if entity_id in agent.context)

    # --- output ---------------------------------------------------------------

    def take_notices(self, agent_id: str, call_id: str = "") -> list[Notice]:
        """Notices to inject into ``agent_id``'s next model call. Each is delivered once."""
        delivered: list[Notice] = []
        events: list[Event] = []
        with self._lock:
            agent = self._agents[agent_id]
            queued, agent.queued = list(agent.queued.values()), {}
            for queued_notice in queued:
                notice, reason = self._current_form(agent, queued_notice)
                if notice is not None:
                    self._notified.add(notice.key)
                    delivered.append(notice)
                    events.append(
                        NoticeDelivered(
                            agent_id=agent_id,
                            call_id=call_id,
                            kind=notice.kind,
                            entity_id=notice.entity_id,
                            new_version=notice.new_version,
                        )
                    )
                else:
                    events.append(
                        NoticeDropped(
                            agent_id=agent_id,
                            kind=queued_notice.kind,
                            entity_id=queued_notice.entity_id,
                            new_version=queued_notice.new_version,
                            reason=reason,
                        )
                    )
        self._publish(events)
        return delivered

    def uninformed_stale(self, agent_id: str) -> list[str]:
        """Entities in ``agent_id``'s context that changed (pending or confirmed) without the
        agent having been notified of that change."""
        with self._lock:
            agent = self._agents[agent_id]
            return sorted(
                {
                    cause.entity_id
                    for entity_id in agent.context
                    for cause in self._stale_causes(agent_id, entity_id)
                    if cause.kind is not StalenessKind.PREDICTED and cause.key not in self._notified
                }
            )

    def pending_notices(self, agent_id: str) -> list[Notice]:
        """Queued, not yet delivered notices (read-only view)."""
        with self._lock:
            return list(self._agents[agent_id].queued.values())

    # --- internals (call with the lock held) ----------------------------------

    def _stale_causes(self, agent_id: str, entity_id: str) -> list[Notice]:
        """Every current reason why ``agent_id``'s view of ``entity_id`` is stale."""
        agent = self._agents[agent_id]
        seen = agent.context.get(entity_id)
        if seen is None:
            return []
        causes = [
            Notice(StalenessKind.PREDICTED, agent_id, entity_id, seen, None, holder)
            for holder in sorted(self._claims.get(entity_id, ()))
            if holder != agent_id
        ]
        if entity_id in agent.main:
            new = agent.main[entity_id][1]
            own_change_landed = entity_id in agent.changes and agent.changes[entity_id] == new
            if new != seen and not own_change_landed:
                causes.append(Notice(StalenessKind.CONFIRMED, agent_id, entity_id, seen, new, None))
        for other_id, other in self._agents.items():
            if other_id != agent_id and entity_id in other.changes:
                new = other.changes[entity_id]
                if new != seen:
                    causes.append(
                        Notice(StalenessKind.PENDING, agent_id, entity_id, seen, new, other_id)
                    )
        return causes

    def _check(self, agent_id: str, entity_id: str) -> list[Notice]:
        """Queue notices for new stale causes; return the newly queued ones."""
        agent = self._agents[agent_id]
        queued = []
        for notice in self._stale_causes(agent_id, entity_id):
            if notice.key not in self._notified and notice.key not in agent.queued:
                agent.queued[notice.key] = notice
                queued.append(notice)
        return queued

    def _check_everyone(self, entity_id: str) -> list[Notice]:
        return [n for agent_id in self._agents for n in self._check(agent_id, entity_id)]

    def _current_form(self, agent: _Agent, notice: Notice) -> tuple[Notice | None, str]:
        """The notice as it should be delivered now, or ``None`` and why it is dropped.

        The cause is re-read at delivery: e.g. a pending change that has since landed on the
        target branch is reported as confirmed (same key, so still delivered once).
        """
        if notice.entity_id not in agent.context:
            return None, "entity left the agent's context"
        for cause in self._stale_causes(notice.agent_id, notice.entity_id):
            if cause.key == notice.key:
                return cause, ""
        return None, "cause no longer holds"

    def _emit_detected(self, notices: list[Notice]) -> list[Notice]:
        self._publish(
            [
                StalenessDetected(
                    kind=n.kind,
                    agent_id=n.agent_id,
                    entity_id=n.entity_id,
                    seen_version=n.seen_version,
                    new_version=n.new_version,
                    cause_agent_id=n.cause_agent_id,
                )
                for n in notices
            ]
        )
        return notices

    def _publish(self, events: list[Event]) -> None:
        if self._bus is not None:
            for event in events:
                self._bus.publish(event)
