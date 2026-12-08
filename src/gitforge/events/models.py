"""Typed engine events. Every state change worth showing or storing is one of these.

Versions are entity content hashes; ``None`` means the entity does not exist
(added = old is None, deleted = new is None).
"""

from dataclasses import dataclass, field
from datetime import UTC, datetime
from enum import StrEnum


def _now() -> str:
    return datetime.now(UTC).isoformat()


@dataclass(frozen=True, kw_only=True)
class Event:
    ts: str = field(default_factory=_now)


@dataclass(frozen=True, kw_only=True)
class RunStarted(Event):
    run_id: str
    repo: str
    target_branch: str
    base_commit: str


@dataclass(frozen=True, kw_only=True)
class AgentStarted(Event):
    run_id: str
    agent_id: str
    role: str
    worktree: str
    branch: str
    base_commit: str


@dataclass(frozen=True, kw_only=True)
class AgentExited(Event):
    agent_id: str
    returncode: int


@dataclass(frozen=True, kw_only=True)
class AgentIncomplete(Event):
    """An agent that should land work ended the run without any of it landed (e.g. it
    stopped early, never submitted, or its last submission was rejected)."""

    agent_id: str
    reason: str


@dataclass(frozen=True, kw_only=True)
class ModelCallPerceived(Event):
    """The context set of one model call, computed before the call is forwarded."""

    agent_id: str
    call_id: str
    context: dict[str, str]  # entity id -> version seen
    stale: list[str] = field(default_factory=list)
    """Entities in this call's context that had changed without the agent being told
    (after this call's notices, if any). Non-empty means the agent worked from stale code."""


@dataclass(frozen=True, kw_only=True)
class ModelCallLogged(Event):
    agent_id: str
    call_id: str
    log_path: str
    status_code: int
    input_tokens: int  # uncached prompt tokens only
    output_tokens: int
    cache_write_tokens: int = 0
    cache_read_tokens: int = 0
    model: str = ""
    cost_usd: float | None = None  # None: the model's price is unknown

    @property
    def prompt_tokens(self) -> int:
        return self.input_tokens + self.cache_write_tokens + self.cache_read_tokens


@dataclass(frozen=True, kw_only=True)
class EntityChanged(Event):
    """An entity in an agent's worktree differs from (or returned to) its base version."""

    agent_id: str
    entity_id: str
    base_version: str | None
    new_version: str | None

    @property
    def reverted(self) -> bool:
        return self.base_version == self.new_version


@dataclass(frozen=True, kw_only=True)
class MainUpdated(Event):
    old_commit: str
    new_commit: str
    changed: dict[str, str | None]  # entity id -> new version on main


@dataclass(frozen=True, kw_only=True)
class ClaimAcquired(Event):
    agent_id: str
    entity_id: str


@dataclass(frozen=True, kw_only=True)
class ClaimReleased(Event):
    agent_id: str
    entity_id: str


@dataclass(frozen=True, kw_only=True)
class ClaimRejected(Event):
    agent_id: str
    entity_id: str
    holders: list[str]


@dataclass(frozen=True, kw_only=True)
class ClaimWaiting(Event):
    """An agent is queued for an entity another agent holds (``wait_for_release``)."""

    agent_id: str
    entity_id: str
    holders: list[str]
    position: int  # 1: next in line


class WaitOutcome(StrEnum):
    GRANTED = "granted"  # the waiter now holds the claim
    ALREADY_HELD = "already_held"
    TIMED_OUT = "timed_out"
    DEADLOCK = "deadlock"  # waiting would close a cycle of agents waiting on each other
    CANCELLED = "cancelled"  # the waiter exited, or the run is ending


@dataclass(frozen=True, kw_only=True)
class ClaimWaitEnded(Event):
    agent_id: str
    entity_id: str
    outcome: WaitOutcome
    waited_ms: int


@dataclass(frozen=True, kw_only=True)
class ClaimReleaseDeferred(Event):
    """A holder released an entity it changed, with agents waiting for it: the claim passes
    to the next waiter once the change has landed on the target branch."""

    agent_id: str
    entity_id: str
    waiting: list[str]


@dataclass(frozen=True, kw_only=True)
class DeadlockDetected(Event):
    """``agent_id`` asked to wait for ``entity_id``, which would close ``cycle``: each agent
    in it waits for an entity held by the next, and the last waits for ``agent_id``."""

    agent_id: str
    entity_id: str
    cycle: list[str]


class StalenessKind(StrEnum):
    PREDICTED = "predicted"  # another agent has claimed the entity
    PENDING = "pending"  # another agent's worktree has a different version
    CONFIRMED = "confirmed"  # main has a different version


@dataclass(frozen=True, kw_only=True)
class StalenessDetected(Event):
    kind: StalenessKind
    agent_id: str
    entity_id: str
    seen_version: str
    new_version: str | None  # None for predicted (nothing written yet) and for deletions
    cause_agent_id: str | None  # None when the cause is main


@dataclass(frozen=True, kw_only=True)
class NoticeDelivered(Event):
    agent_id: str
    call_id: str
    kind: StalenessKind
    entity_id: str
    new_version: str | None


@dataclass(frozen=True, kw_only=True)
class NoticeDropped(Event):
    agent_id: str
    kind: StalenessKind
    entity_id: str
    new_version: str | None
    reason: str


@dataclass(frozen=True, kw_only=True)
class CoordinationRequested(Event):
    """An agent needs a decision: its wait would deadlock or timed out, or it asked."""

    request_id: str
    agent_id: str
    kind: str  # "deadlock", "timeout" or "request"
    entity_id: str | None
    agents: list[str]  # every agent involved
    reason: str


@dataclass(frozen=True, kw_only=True)
class CoordinationStarted(Event):
    """The coordinator agent was started on a case: one or more overlapping requests."""

    case_id: str
    agents: list[str]
    requests: list[str]  # request ids


@dataclass(frozen=True, kw_only=True)
class CoordinationDecided(Event):
    case_id: str
    decided_by: str  # "coordinator", or "fallback" when it made no decision
    summary: str
    messages: dict[str, str]  # agent id -> instruction
    releases: list[str]  # "agent:entity" claims taken away
    grants: list[str]  # "agent:entity" claims given


@dataclass(frozen=True, kw_only=True)
class CoordinatorMessageDelivered(Event):
    """A coordinator's instruction reached a running agent in its next model call."""

    agent_id: str
    call_id: str
    case_id: str


@dataclass(frozen=True, kw_only=True)
class WorkSubmitted(Event):
    submission_id: str
    agent_id: str
    branch: str
    commit: str
    message: str


@dataclass(frozen=True, kw_only=True)
class MergeConflictDetected(Event):
    submission_id: str
    agent_id: str
    files: list[str]
    entities: list[str]  # entity ids changed on both sides


@dataclass(frozen=True, kw_only=True)
class ResolverFinished(Event):
    submission_id: str
    resolved: bool


@dataclass(frozen=True, kw_only=True)
class VerificationFinished(Event):
    submission_id: str
    agent_id: str
    passed: bool
    returncode: int | None
    duration_ms: int


@dataclass(frozen=True, kw_only=True)
class MergeAccepted(Event):
    submission_id: str
    agent_id: str
    commit: str
    target_branch: str
    tests_passed: bool = True  # False only when the merge gate is off (``layers.gate``)


@dataclass(frozen=True, kw_only=True)
class MergeRejected(Event):
    """Not landed: tests failed, an unresolved conflict, or landing was blocked."""

    submission_id: str
    agent_id: str
    reason: str
    details: str


@dataclass(frozen=True, kw_only=True)
class EngineError(Event):
    """A component failed. Logged instead of crashing the run (no silent failures)."""

    source: str
    message: str


@dataclass(frozen=True, kw_only=True)
class PlanSubmitted(Event):
    """A planner drafted acceptance criteria and tasks for an issue (awaiting approval)."""

    issue_id: str
    agent_id: str
    criteria: int
    tasks: int


@dataclass(frozen=True, kw_only=True)
class TaskAssigned(Event):
    issue_id: str
    task_id: str
    agent_id: str
    role: str
    intent: str


@dataclass(frozen=True, kw_only=True)
class CriterionReported(Event):
    """A QA verdict on one acceptance criterion."""

    issue_id: str
    criterion_id: str
    agent_id: str
    verdict: str  # "pass" or "fail"
    evidence: str
