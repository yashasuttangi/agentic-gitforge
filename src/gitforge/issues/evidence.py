"""The evidence report: what an issue run did, and how each criterion was verified.

It is written next to the issue (``evidence.md`` and ``evidence.json``) and becomes the body
of the pull request.
"""

import json
from collections.abc import Callable, Iterable
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from gitforge.events.models import (
    AgentExited,
    ClaimAcquired,
    ClaimRejected,
    ClaimWaitEnded,
    CoordinationDecided,
    Event,
    MergeAccepted,
    MergeConflictDetected,
    MergeRejected,
    ModelCallLogged,
    NoticeDelivered,
    ResolverFinished,
    StalenessKind,
    WaitOutcome,
)
from gitforge.issues.models import Issue, Plan
from gitforge.verify.screenshots import Screenshot
from gitforge.verify.tests import VerificationResult

SCREENSHOTS_DIR = "screenshots"


@dataclass(frozen=True)
class Verdict:
    verdict: str  # "pass", "fail", or "not verified"
    evidence: str = ""
    agent_id: str = ""


@dataclass(frozen=True)
class TaskEvidence:
    task_id: str
    title: str
    agent_id: str
    returncode: int | None
    accepted: int
    rejected: list[str]  # rejection reasons, in order


@dataclass(frozen=True)
class Evidence:
    issue: Issue
    plan: Plan
    branch: str
    target_branch: str
    base_commit: str
    head_commit: str
    tasks: list[TaskEvidence]
    verdicts: dict[str, Verdict]
    tests: VerificationResult
    test_command: list[str]
    coordination: dict[str, int]
    model_calls: int
    tokens: int  # prompt (uncached, cache writes, cache reads) and output
    runs: list[str]
    problems: list[str] = field(default_factory=list)
    screenshots: list[Screenshot] = field(default_factory=list)
    ui_error: str = ""  # why screenshots could not be taken
    cost_usd: float = 0.0  # of the calls to priced models

    @property
    def ready(self) -> bool:
        return not self.problems


def collect(
    issue: Issue,
    plan: Plan,
    dev_events: Iterable[Event],
    qa_events: Iterable[Event],
    verdicts: dict[str, Verdict],
    *,
    branch: str,
    target_branch: str,
    base_commit: str,
    head_commit: str,
    tests: VerificationResult,
    test_command: list[str],
    runs: list[str],
    screenshots: list[Screenshot] | None = None,
    ui_error: str = "",
) -> Evidence:
    dev, qa = list(dev_events), list(qa_events)
    exits = {e.agent_id: e.returncode for e in dev if isinstance(e, AgentExited)}
    tasks = [
        TaskEvidence(
            task_id=t.id,
            title=t.title,
            agent_id=t.agent_id,
            returncode=exits.get(t.agent_id),
            accepted=sum(
                1 for e in dev if isinstance(e, MergeAccepted) and e.agent_id == t.agent_id
            ),
            rejected=[
                e.reason for e in dev if isinstance(e, MergeRejected) and e.agent_id == t.agent_id
            ],
        )
        for t in plan.tasks
    ]
    all_verdicts = {c.id: verdicts.get(c.id, Verdict("not verified")) for c in plan.criteria}
    delivered = [e for e in dev if isinstance(e, NoticeDelivered)]
    coordination = {
        "claims": sum(1 for e in dev if isinstance(e, ClaimAcquired)),
        "claims refused": sum(1 for e in dev if isinstance(e, ClaimRejected)),
        "early warnings": sum(1 for e in delivered if e.kind is StalenessKind.PREDICTED),
        "staleness notices": sum(1 for e in delivered if e.kind is not StalenessKind.PREDICTED),
        "merge conflicts": sum(1 for e in dev if isinstance(e, MergeConflictDetected)),
        "resolved by the resolver": sum(
            1 for e in dev if isinstance(e, ResolverFinished) and e.resolved
        ),
        "claims waited for": sum(
            1 for e in dev if isinstance(e, ClaimWaitEnded) and e.outcome is WaitOutcome.GRANTED
        ),
        "coordinator decisions": sum(1 for e in dev if isinstance(e, CoordinationDecided)),
    }
    calls = [e for e in [*dev, *qa] if isinstance(e, ModelCallLogged)]

    problems = []
    for task in tasks:
        if task.accepted == 0:
            problems.append(f"{task.task_id} ({task.agent_id}) landed no work")
        if task.returncode not in (0, None):
            problems.append(f"{task.agent_id} exited with code {task.returncode}")
    for criterion_id, verdict in all_verdicts.items():
        if verdict.verdict != "pass":
            problems.append(f"{criterion_id} is {verdict.verdict}")
    if not tests.passed:
        problems.append(f"tests fail on {branch}")
    if head_commit == base_commit:
        problems.append(f"{branch} has no new commits")
    if ui_error:
        problems.append("screenshots failed")
    return Evidence(
        issue,
        plan,
        branch,
        target_branch,
        base_commit,
        head_commit,
        tasks,
        all_verdicts,
        tests,
        test_command,
        coordination,
        len(calls),
        sum(e.prompt_tokens + e.output_tokens for e in calls),
        runs,
        problems,
        list(screenshots or []),
        ui_error,
        cost_usd=sum(e.cost_usd or 0.0 for e in calls),
    )


def write_evidence(evidence: Evidence, directory: Path) -> Path:
    (directory / "evidence.json").write_text(json.dumps(to_json(evidence), indent=2) + "\n")
    path = directory / "evidence.md"
    path.write_text(to_markdown(evidence))
    return path


def to_json(evidence: Evidence) -> dict[str, Any]:
    data = asdict(evidence)
    data["issue"] = {
        "id": evidence.issue.id,
        "title": evidence.issue.title,
        "url": evidence.issue.url,
    }
    data["plan"] = {
        "approved_by": evidence.plan.approved_by,
        "approved_at": evidence.plan.approved_at,
        "hash": evidence.plan.approved_hash,
    }
    data["ready"] = evidence.ready
    return data


def to_markdown(e: Evidence, image_url: Callable[[str], str] | None = None) -> str:
    """The report. ``image_url`` maps a screenshot file name to the URL a pull request shows
    (default: the file next to the report)."""
    image_url = image_url or (lambda name: f"{SCREENSHOTS_DIR}/{name}")
    source = f"[{e.issue.id}]({e.issue.url})" if e.issue.url else e.issue.id
    status = "✅ Ready for review" if e.ready else "⚠️ Needs attention: " + "; ".join(e.problems)
    lines = [
        f"## Evidence for {source}: {e.issue.title}",
        "",
        status,
        "",
        f"Work landed on `{e.branch}` ({e.base_commit[:10]}..{e.head_commit[:10]}), "
        f"from `{e.target_branch}`. Acceptance criteria approved by {e.plan.approved_by} "
        f"on {e.plan.approved_at} (plan `{e.plan.approved_hash}`).",
        "",
        "### Acceptance criteria",
        "",
        "| | Criterion | QA verdict | Evidence |",
        "| --- | --- | --- | --- |",
    ]
    marks = {"pass": "✅ pass", "fail": "❌ fail"}
    for criterion in e.plan.criteria:
        verdict = e.verdicts[criterion.id]
        mark = marks.get(verdict.verdict, "⚪ " + verdict.verdict)
        evidence = _cell(verdict.evidence) or "-"
        lines.append(f"| {criterion.id} | {_cell(criterion.text)} | {mark} | {evidence} |")
    lines += [
        "",
        "### Tasks",
        "",
        "| Task | Agent | Merges landed | Rejected (reason) |",
        "| --- | --- | --- | --- |",
    ]
    for task in e.tasks:
        rejected = ", ".join(task.rejected) if task.rejected else "-"
        name = f"{task.task_id}: {_cell(task.title)}"
        lines.append(f"| {name} | `{task.agent_id}` | {task.accepted} | {rejected} |")
    outcome = "passed" if e.tests.passed else "failed"
    lines += [
        "",
        "### Tests",
        "",
        f"`{' '.join(e.test_command)}` {outcome} on `{e.head_commit[:10]}` "
        f"({e.tests.duration_ms / 1000:.1f}s). Every merge was also tested before it landed.",
        "",
        "<details><summary>Test output (last lines)</summary>",
        "",
        "```",
        e.tests.output.strip() or "(no output)",
        "```",
        "",
        "</details>",
        "",
        *_screenshot_lines(e, image_url),
        "### Coordination",
        "",
        ", ".join(f"{name}: {count}" for name, count in e.coordination.items()) + ".",
        f"Model calls: {e.model_calls} ({e.tokens:,} tokens, ${e.cost_usd:.4f}).",
        "",
        f"Runs: {', '.join(f'`{r}`' for r in e.runs)}. "
        "Replay them with `gitforge dashboard` in the project.",
    ]
    if e.issue.source == "github" and e.issue.number is not None:
        lines += ["", f"Closes #{e.issue.number}."]
    return "\n".join(lines) + "\n"


def _screenshot_lines(e: Evidence, image_url: Callable[[str], str]) -> list[str]:
    if not e.screenshots and not e.ui_error:
        return []
    lines = ["### Screenshots", ""]
    if e.ui_error:
        lines += [f"Screenshots failed: {_cell(e.ui_error)}", ""]
    if e.screenshots:
        lines += [
            f"Before (`{e.base_commit[:10]}`) and after (`{e.head_commit[:10]}`); the diff marks "
            "changed areas in red. SSIM 1.000 means identical.",
            "",
            "| Page | Before | After | Diff |",
            "| --- | --- | --- | --- |",
        ]
        for shot in e.screenshots:
            reviewed = "reviewed by QA" if shot.reviewed else "not reviewed by QA"
            page = (
                f"`{shot.page}`<br>SSIM {shot.ssim:.3f}<br>{shot.changed:.1%} changed<br>{reviewed}"
            )
            images = " | ".join(
                f"![{shot.page} {label}]({image_url(name)})"
                for label, name in zip(("before", "after", "diff"), shot.files, strict=True)
            )
            lines.append(f"| {page} | {images} |")
        lines.append("")
    return lines


def _cell(text: str) -> str:
    return " ".join(text.split()).replace("|", "\\|")
