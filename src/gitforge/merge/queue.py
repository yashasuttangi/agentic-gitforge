"""One-at-a-time merge queue: merge, resolve, verify, land (DEVELOPMENT.md §8, phase 4).

For each submission, in order:

1. merge the agent's branch into the current target tip, in the integration worktree;
2. on conflict, hand same-entity conflicts to the resolver (if configured) or reject;
3. run the target repo's tests on the merge result, rejecting on failure;
4. land: fast-forward the target branch (retrying from 1 if it moved meanwhile).

With ``gate=False`` (``layers.gate: false``) step 3 only records the test result and the
merge lands either way, as it would without a merge gate.

Every step publishes events, and the outcome goes back to the submitting agent.
"""

import logging
import queue
import threading
import uuid
from collections.abc import Callable, Mapping
from concurrent.futures import Future
from dataclasses import dataclass, field
from enum import StrEnum
from pathlib import Path

from gitforge.events.bus import EventBus
from gitforge.events.models import (
    EngineError,
    MergeAccepted,
    MergeConflictDetected,
    MergeRejected,
    ResolverFinished,
    VerificationFinished,
    WorkSubmitted,
)
from gitforge.merge.conflicts import FileConflict, analyze_conflicts, render_conflicts
from gitforge.merge.engine import MergeEngine, MergeResult, MergeStatus
from gitforge.merge.landing import LandingBlocked, TargetMoved, land
from gitforge.merge.resolver import Intent, ResolutionRequest, Resolver
from gitforge.verify.tests import Verifier
from gitforge.workspace.git import Git
from gitforge.workspace.tracker import entity_changes_between

log = logging.getLogger(__name__)

MAX_LANDING_ATTEMPTS = 3


class OutcomeStatus(StrEnum):
    ACCEPTED = "accepted"
    REJECTED = "rejected"  # the agent should fix something and resubmit
    BLOCKED = "blocked"  # not the agent's fault (e.g. the user's checkout is dirty)
    NOTHING = "nothing"  # nothing new to merge


class RejectReason(StrEnum):
    TESTS = "tests failed"
    CONFLICT = "merge conflict"
    MERGE_ERROR = "merge error"


@dataclass(frozen=True)
class Submission:
    agent_id: str
    branch: str
    commit: str
    message: str
    id: str = field(default_factory=lambda: uuid.uuid4().hex[:12])


@dataclass(frozen=True)
class MergeOutcome:
    status: OutcomeStatus
    reason: str
    commit: str | None = None
    details: str = ""
    conflicts: list[FileConflict] = field(default_factory=list)
    tests_gated: bool = True  # False: landed without the tests deciding (gate off)

    def describe(self, target_branch: str) -> str:
        """What the submitting agent reads."""
        match self.status:
            case OutcomeStatus.ACCEPTED:
                short = (self.commit or "")[:10]
                checked = "; tests passed" if self.tests_gated else ""
                return f"ACCEPTED: merged into {target_branch} as {short}{checked}."
            case OutcomeStatus.NOTHING:
                return f"Nothing to submit: {self.reason}."
            case OutcomeStatus.BLOCKED:
                return f"NOT LANDED: {self.reason}. {self.details}".strip()
        if self.reason == RejectReason.TESTS:
            return (
                f"REJECTED: tests failed after merging your work into {target_branch}. "
                "Fix the problem and call submit_work again.\n\n"
                f"Test output (last lines):\n{self.details}"
            )
        return f"REJECTED ({self.reason}): {self.details}"


class MergeQueue:
    def __init__(
        self,
        repo: Path,
        target_branch: str,
        engine: MergeEngine,
        verifier: Verifier,
        bus: EventBus,
        resolver: Resolver | None = None,
        intents: Mapping[str, str] | None = None,
        on_landed: Callable[[], None] | None = None,
        gate: bool = True,
    ) -> None:
        self.repo = repo
        self.target_branch = target_branch
        self.engine = engine
        self.verifier = verifier
        self.bus = bus
        self.resolver = resolver
        self.intents = dict(intents or {})
        self.on_landed = on_landed
        self.gate = gate
        self.landed_by: dict[str, str] = {}  # entity id -> agent whose merge last changed it
        self._queue: queue.Queue[tuple[Submission, Future[MergeOutcome]] | None] = queue.Queue()
        self._thread = threading.Thread(target=self._work, daemon=True, name="merge-queue")

    # --- lifecycle ------------------------------------------------------------

    def start(self) -> None:
        self._thread.start()

    def stop(self) -> None:
        if self._thread.is_alive():
            self._queue.put(None)
            self._thread.join()

    def submit(self, submission: Submission) -> Future[MergeOutcome]:
        """Queue a submission; the future resolves when it has been merged or rejected."""
        self.bus.publish(
            WorkSubmitted(
                submission_id=submission.id,
                agent_id=submission.agent_id,
                branch=submission.branch,
                commit=submission.commit,
                message=submission.message,
            )
        )
        future: Future[MergeOutcome] = Future()
        self._queue.put((submission, future))
        return future

    def drain(self) -> None:
        """Block until every queued submission has been processed."""
        self._queue.join()

    # --- processing -------------------------------------------------------------

    def process(self, submission: Submission) -> MergeOutcome:
        """Merge, verify and land one submission (runs on the queue's thread)."""
        try:
            for _ in range(MAX_LANDING_ATTEMPTS):
                outcome = self._attempt(submission)
                if outcome is not None:
                    return outcome
            return self._reject(submission, OutcomeStatus.BLOCKED, "target branch kept moving")
        except Exception as exc:
            log.exception("merge queue failed on %s", submission.id)
            self.bus.publish(EngineError(source="merge-queue", message=repr(exc)))
            return self._reject(submission, OutcomeStatus.BLOCKED, "merge queue error", repr(exc))
        finally:
            self.engine.abort()

    def _attempt(self, submission: Submission) -> MergeOutcome | None:
        """One merge-verify-land attempt; ``None`` means the target moved, so retry."""
        result = self.engine.merge(self.target_branch, submission.branch)
        if result.status is MergeStatus.UP_TO_DATE:
            return MergeOutcome(OutcomeStatus.NOTHING, f"already merged into {self.target_branch}")
        if result.status is MergeStatus.ERROR:
            return self._reject(
                submission, OutcomeStatus.REJECTED, RejectReason.MERGE_ERROR, result.output
            )
        merged_commit = result.commit
        if result.status is MergeStatus.CONFLICT:
            resolved = self._resolve(submission, result)
            if isinstance(resolved, MergeOutcome):
                return resolved
            merged_commit = resolved

        verification = self.verifier.verify(str(self.engine.workdir))
        self.bus.publish(
            VerificationFinished(
                submission_id=submission.id,
                agent_id=submission.agent_id,
                passed=verification.passed,
                returncode=verification.returncode,
                duration_ms=verification.duration_ms,
            )
        )
        if not verification.passed and self.gate:
            return self._reject(
                submission, OutcomeStatus.REJECTED, RejectReason.TESTS, verification.output
            )

        assert merged_commit is not None
        try:
            land(self.repo, self.target_branch, result.target_tip, merged_commit)
        except TargetMoved:
            return None
        except LandingBlocked as exc:
            return self._reject(submission, OutcomeStatus.BLOCKED, "landing blocked", str(exc))
        self._record_landing(submission.agent_id, result.target_tip, merged_commit)
        self.bus.publish(
            MergeAccepted(
                submission_id=submission.id,
                agent_id=submission.agent_id,
                commit=merged_commit,
                target_branch=self.target_branch,
                tests_passed=verification.passed,
            )
        )
        if self.on_landed is not None:
            self.on_landed()
        return MergeOutcome(OutcomeStatus.ACCEPTED, "merged", merged_commit, tests_gated=self.gate)

    def _resolve(self, submission: Submission, result: MergeResult) -> str | MergeOutcome:
        """Resolve a conflicted merge; return the resolution commit or a rejection."""
        files = list(result.conflicted_files)
        conflicts = analyze_conflicts(Git(self.engine.workdir), files)
        entity_ids = [c.entity_id for f in conflicts for c in f.entities]
        self.bus.publish(
            MergeConflictDetected(
                submission_id=submission.id,
                agent_id=submission.agent_id,
                files=files,
                entities=entity_ids,
            )
        )
        report = render_conflicts(conflicts)
        if self.resolver is not None:
            request = ResolutionRequest(
                workdir=self.engine.workdir,
                files=files,
                conflicts=conflicts,
                incoming=Intent(submission.agent_id, self.intents.get(submission.agent_id, "")),
                existing=self._existing_intents(entity_ids),
            )
            finished = self.resolver.resolve(request)
            resolved = finished and not self.engine.files_with_markers(files)
            self.bus.publish(ResolverFinished(submission_id=submission.id, resolved=resolved))
            if resolved:
                return self.engine.commit_resolution(files)
            report += "\n\nThe resolver agent could not resolve it."
        return self._reject(
            submission, OutcomeStatus.REJECTED, RejectReason.CONFLICT, report, conflicts
        )

    def _existing_intents(self, entity_ids: list[str]) -> list[Intent]:
        agents = sorted({self.landed_by[e] for e in entity_ids if e in self.landed_by})
        return [Intent(a, self.intents.get(a, "")) for a in agents]

    def _record_landing(self, agent_id: str, old: str, new: str) -> None:
        for entity_id in entity_changes_between(Git(self.repo), old, new):
            self.landed_by[entity_id] = agent_id

    def _reject(
        self,
        submission: Submission,
        status: OutcomeStatus,
        reason: str,
        details: str = "",
        conflicts: list[FileConflict] | None = None,
    ) -> MergeOutcome:
        self.bus.publish(
            MergeRejected(
                submission_id=submission.id,
                agent_id=submission.agent_id,
                reason=reason,
                details=details,
            )
        )
        return MergeOutcome(status, reason, details=details, conflicts=conflicts or [])

    def _work(self) -> None:
        while True:
            item = self._queue.get()
            try:
                if item is None:
                    return
                submission, future = item
                future.set_result(self.process(submission))
            finally:
                self._queue.task_done()
