"""Coordination cases: blocked agents' requests, grouped and decided one case at a time.

``escalate`` is called from an agent's tool call and blocks until the request's case is
decided. A worker thread takes the oldest request, adds every pending request that shares
an agent with it (transitively: one coordinator per group of overlapping agents), and runs
the coordinator agent on the case. The coordinator's ``resolve_case`` call reaches
``decide``, which validates the decision and applies its claim changes at once. When the
coordinator exits without deciding, a deterministic fallback answers every request.
"""

import logging
import threading
import uuid
from collections.abc import Callable, Collection, Mapping
from dataclasses import dataclass, field
from typing import Any

from gitforge.coordination.mailbox import Mailbox
from gitforge.entities.models import split_entity_id
from gitforge.events.bus import EventBus
from gitforge.events.models import (
    CoordinationDecided,
    CoordinationRequested,
    CoordinationStarted,
    EngineError,
)
from gitforge.intent.claims import ClaimService
from gitforge.mcp.server import ToolError

log = logging.getLogger(__name__)

DEADLOCK, TIMEOUT, REQUEST = "deadlock", "timeout", "request"
RUN_ENDING = "CANCELLED: the run is ending. Submit what you have with submit_work and stop."


@dataclass(frozen=True)
class Request:
    agent_id: str
    kind: str  # DEADLOCK, TIMEOUT or REQUEST
    agents: frozenset[str]  # everyone involved, the requester included
    reason: str
    entity_id: str | None = None
    id: str = field(default_factory=lambda: uuid.uuid4().hex[:12])


@dataclass(frozen=True)
class Decision:
    summary: str
    messages: Mapping[str, str]  # agent id -> instruction
    releases: tuple[tuple[str, str], ...] = ()  # (agent, entity) claims to take away
    grants: tuple[tuple[str, str], ...] = ()  # (agent, entity): who gets the entity next
    decided_by: str = "coordinator"


@dataclass
class Case:
    id: str
    requests: list[Request]
    decision: Decision | None = None
    posted: bool = False  # instructions for running agents are in the mailbox
    finished: bool = False  # every requester answered

    @property
    def agents(self) -> list[str]:
        return sorted({a for r in self.requests for a in r.agents})


Launcher = Callable[[Case], None]  # runs the coordinator agent on a case, to completion
GrantedUpdate = Callable[[str, str], str]  # (agent, entity) -> how its workspace was updated


class CoordinationService:
    def __init__(
        self,
        claims: ClaimService,
        mailbox: Mailbox,
        bus: EventBus,
        launch: Launcher,
        agents: Collection[str],
        on_granted: GrantedUpdate | None = None,
        answer_timeout_s: float = 3600.0,
    ) -> None:
        self.claims = claims
        self.mailbox = mailbox
        self.bus = bus
        self.launch = launch
        self.agents = set(agents)
        self.on_granted = on_granted
        self.answer_timeout_s = answer_timeout_s
        self._lock = threading.Lock()
        self._pending: list[Request] = []
        self._answers: dict[str, str] = {}
        self._answered: dict[str, threading.Event] = {}
        self._current: Case | None = None
        self._cases = 0
        self._worker: threading.Thread | None = None
        self._stopped = False

    # --- agents ---------------------------------------------------------------------

    def escalate(self, request: Request) -> str:
        """Queue ``request`` and block until its case is decided; returns the requester's
        answer (the coordinator's instruction, plus any claim it was given)."""
        answered = threading.Event()
        with self._lock:
            if self._stopped:
                return RUN_ENDING
            self._pending.append(request)
            self._answered[request.id] = answered
            if self._worker is None:
                self._worker = threading.Thread(target=self._work, daemon=True, name="coordination")
                self._worker.start()
        self.bus.publish(
            CoordinationRequested(
                request_id=request.id,
                agent_id=request.agent_id,
                kind=request.kind,
                entity_id=request.entity_id,
                agents=sorted(request.agents),
                reason=request.reason,
            )
        )
        if not answered.wait(self.answer_timeout_s):
            with self._lock:
                if request in self._pending:
                    self._pending.remove(request)
            return fallback_message(request)
        with self._lock:
            del self._answered[request.id]
            return self._answers.pop(request.id)

    # --- the coordinator agent --------------------------------------------------------

    def current_case(self) -> Case | None:
        with self._lock:
            return self._current

    def decide(self, args: Mapping[str, Any]) -> str:
        """The coordinator's ``resolve_case``: validate, apply the claim changes, record."""
        with self._lock:
            case = self._current
            if case is None:
                raise ToolError("There is no open case to resolve.")
            if case.decision is not None:
                raise ToolError(f"{case.id} is already decided.")
            decision = self._parse(case, args)
            active = self.claims.active_claims()
            for agent, entity in decision.releases:
                if active.get(entity) != agent:
                    holder = active.get(entity, "nobody")
                    raise ToolError(f"{agent} does not hold {entity} (held by {holder}).")
            case.decision = decision
        self._post(case, decision)  # before the claim changes wake anyone up
        applied = self._apply(decision)
        self._finish(case, decision)  # answer now, not when the coordinator process exits
        lines = [f"Decision recorded for {case.id}.", *applied]
        lines.append("Each agent gets your instruction now. You are done: stop here.")
        return "\n".join(lines)

    # --- lifecycle ----------------------------------------------------------------------

    def stop(self) -> None:
        """Answer every waiting request (the run is ending)."""
        with self._lock:
            self._stopped = True
            pending, self._pending = self._pending, []
        for request in pending:
            self._answer(request, RUN_ENDING)

    # --- internals ------------------------------------------------------------------------

    def _work(self) -> None:
        while True:
            with self._lock:
                if not self._pending or self._stopped:
                    self._worker = None
                    return
                case = self._next_case()
                self._current = case
            self.bus.publish(
                CoordinationStarted(
                    case_id=case.id, agents=case.agents, requests=[r.id for r in case.requests]
                )
            )
            try:
                self.launch(case)
            except Exception as exc:
                log.exception("coordinator failed on %s", case.id)
                self.bus.publish(EngineError(source="coordinator", message=repr(exc)))
            with self._lock:
                self._current = None
                if case.decision is None:
                    case.decision = fallback_decision(case)
                decision = case.decision
            assert decision is not None
            self._finish(case, decision)

    def _next_case(self) -> Case:
        """The oldest request plus every pending request sharing agents with it."""
        first = self._pending.pop(0)
        requests, agents = [first], set(first.agents)
        grown = True
        while grown:
            grown = False
            for request in list(self._pending):
                if request.agents & agents:
                    self._pending.remove(request)
                    requests.append(request)
                    agents |= request.agents
                    grown = True
        self._cases += 1
        return Case(f"case-{self._cases}", requests)

    def _parse(self, case: Case, args: Mapping[str, Any]) -> Decision:
        summary = str(args.get("summary", "")).strip()
        if not summary:
            raise ToolError("summary is required: one line describing the decision.")
        messages = args.get("messages") or {}
        if not isinstance(messages, dict):
            raise ToolError("messages must map agent ids to instructions.")
        unknown = sorted(set(messages) - self.agents)
        if unknown:
            raise ToolError(f"unknown agents in messages: {unknown}; known: {sorted(self.agents)}")
        missing = sorted({r.agent_id for r in case.requests} - set(messages))
        if missing:
            raise ToolError(f"give an instruction to every requesting agent; missing: {missing}")
        return Decision(
            summary=summary,
            messages={str(k): str(v) for k, v in messages.items()},
            releases=self._pairs(args.get("release"), "release"),
            grants=self._pairs(args.get("grant"), "grant"),
        )

    def _pairs(self, value: Any, name: str) -> tuple[tuple[str, str], ...]:
        if value is None:
            return ()
        if not isinstance(value, list):
            raise ToolError(f"{name} must be a list of {{agent, entity}} objects.")
        pairs = []
        for item in value:
            if not isinstance(item, dict) or "agent" not in item or "entity" not in item:
                raise ToolError(f"each {name} entry needs an agent and an entity.")
            agent, entity = str(item["agent"]), str(item["entity"])
            if agent not in self.agents:
                raise ToolError(f"{name}: unknown agent {agent!r}")
            try:
                split_entity_id(entity)
            except ValueError as exc:
                example = "shop/pricing.py::calculate_price"
                raise ToolError(f"{name}: {exc}; use ids like {example}") from exc
            pairs.append((agent, entity))
        return tuple(pairs)

    def _apply(self, decision: Decision) -> list[str]:
        """Grants first become priorities, so a released entity goes to the chosen agent."""
        notes = []
        for agent, entity in decision.grants:
            self.claims.prioritize(agent, entity)
        for agent, entity in decision.releases:
            self.claims.release(agent, entity)
            holder = self.claims.active_claims().get(entity)
            now = f" (now held by {holder})" if holder else ""
            notes.append(f"Took {entity} away from {agent}{now}.")
        for agent, entity in decision.grants:
            if self.claims.grant(agent, entity):
                notes.append(f"{agent} holds {entity}.")
            else:
                holder = self.claims.active_claims().get(entity, "another agent")
                notes.append(f"{agent} gets {entity} next, after {holder} releases it.")
        return notes

    def _post(self, case: Case, decision: Decision) -> None:
        """Instructions for agents that are not waiting on this case go to the mailbox."""
        with self._lock:
            if case.posted:
                return
            case.posted = True
        requesters = {r.agent_id for r in case.requests}
        for agent, text in decision.messages.items():
            if agent not in requesters:
                self.mailbox.post(agent, case.id, text)

    def _finish(self, case: Case, decision: Decision) -> None:
        self._post(case, decision)
        with self._lock:
            if case.finished:
                return
            case.finished = True
        for request in case.requests:
            self._answer(request, self._compose(case, decision, request.agent_id))
        self.bus.publish(
            CoordinationDecided(
                case_id=case.id,
                decided_by=decision.decided_by,
                summary=decision.summary,
                messages=dict(decision.messages),
                releases=[f"{a}:{e}" for a, e in decision.releases],
                grants=[f"{a}:{e}" for a, e in decision.grants],
            )
        )

    def _compose(self, case: Case, decision: Decision, agent_id: str) -> str:
        parts = [f"COORDINATOR ({case.id}): {decision.summary}"]
        active = self.claims.active_claims()
        for agent, entity in decision.releases:
            if agent == agent_id:
                parts.append(
                    f"Your claim on {entity} was taken away: leave it to "
                    f"{active.get(entity, 'another agent')}. A change you made to it will "
                    "conflict with theirs, so undo it unless told otherwise."
                )
        for agent, entity in decision.grants:
            if agent == agent_id and active.get(entity) == agent_id:
                parts.append(f"You now hold the claim on {entity}.")
                if self.on_granted is not None:
                    parts.append(self.on_granted(agent_id, entity))
        instruction = decision.messages.get(agent_id, "No specific instruction: continue.")
        parts.append(f"Instruction: {instruction}")
        return "\n".join(parts)

    def _answer(self, request: Request, text: str) -> None:
        with self._lock:
            event = self._answered.get(request.id)
            if event is None:
                return
            self._answers[request.id] = text
        event.set()


def fallback_message(request: Request) -> str:
    """What a requester is told when no coordinator decision is available."""
    others = ", ".join(sorted(request.agents - {request.agent_id})) or "the other agents"
    if request.kind == DEADLOCK:
        return (
            f"No coordinator decision. Waiting for {request.entity_id} would deadlock with "
            f"{others}. Release the entities you hold that they wait for (release_entity), or "
            "finish and submit your work first; then call wait_for_release again."
        )
    if request.kind == TIMEOUT:
        return (
            f"No coordinator decision. {request.entity_id} is still held by {others}. Work on "
            "other parts of your task and call wait_for_release again later, or submit what "
            "you have with submit_work."
        )
    return (
        "No coordinator decision. Continue with the parts of your task that do not conflict "
        f"with {others}, and describe the conflict in your submit_work message."
    )


def fallback_decision(case: Case) -> Decision:
    messages = {r.agent_id: fallback_message(r) for r in case.requests}
    return Decision(
        summary="The coordinator made no decision; each agent gets the default advice.",
        messages=messages,
        decided_by="fallback",
    )
