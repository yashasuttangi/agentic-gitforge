"""``gitforge issue run``: work an approved plan, verify it, and write the evidence.

1. The issue branch (``gitforge/issue/<id>``) is created from the target branch.
2. One agent per task works in parallel. The run's target is the issue branch, so every merge
   goes through the merge queue (tests, resolver) onto it.
3. A QA agent checks the merged result and reports a verdict per criterion. When the project
   has a UI, it compares before/after screenshots (``capture_screenshots``); the default pages
   are captured for the evidence either way.
4. The tests run on the branch tip, and the evidence report is written.
"""

import shutil
from dataclasses import dataclass, replace
from pathlib import Path

from gitforge.agents.roles import load_roles
from gitforge.events.models import CriterionReported, TaskAssigned
from gitforge.forge import Forge, RunSummary, new_run_id
from gitforge.issues.evidence import Evidence, Verdict, collect, write_evidence
from gitforge.issues.planning import ForgeRunner
from gitforge.issues.store import IssueStore
from gitforge.issues.tools import UI_PROMPT, capture_screenshots_tool, report_criteria_tool
from gitforge.projects.registry import ProjectSettings, load_settings
from gitforge.verify.screenshots import AppError, ScreenshotService
from gitforge.verify.tests import CommandVerifier, verify_ref
from gitforge.workspace.git import Git

QA_ID = "qa"


@dataclass(frozen=True)
class IssueRun:
    evidence: Evidence
    evidence_path: Path
    dev: RunSummary
    qa: RunSummary


def run_issue(repo: Path, issue_id: str, run: ForgeRunner = Forge.run) -> IssueRun:
    store = IssueStore(repo)
    issue = store.get(issue_id)
    roles = load_roles(repo)
    plan = store.approved_plan(issue_id, set(roles))
    settings = load_settings(repo)
    target = settings.run.target_branch
    git = Git(repo)
    if git.try_run("rev-parse", "--verify", f"refs/heads/{issue.branch}")[0] != 0:
        git.run("branch", issue.branch, target)
    base = git.rev_parse(issue.branch)
    run_id = f"{issue.id}-{new_run_id()}"
    values = {
        "issue_id": issue.id,
        "issue_title": issue.title,
        "issue_body": issue.body,
        "criteria": plan.criteria_text(),
    }

    # 2. developers
    agents = [
        roles[task.role].agent(
            task.agent_id,
            roles[task.role].render(**values, task_title=task.title, task_intent=task.intent),
            **task.agent,
        )
        for task in plan.tasks
    ]
    dev = Forge(settings.run_config(agents, target_branch=issue.branch), run_id=run_id)
    for task in plan.tasks:
        dev.bus.publish(
            TaskAssigned(
                issue_id=issue.id,
                task_id=task.id,
                agent_id=task.agent_id,
                role=task.role,
                intent=task.intent,
            )
        )
    dev_summary = run(dev)

    # 3. QA on the merged result (with before/after screenshots when the project has a UI)
    verdicts: dict[str, Verdict] = {}
    screenshots = _screenshot_service(repo, settings, target, issue.branch, store.dir(issue.id))
    ui_text = UI_PROMPT if screenshots is not None else ""
    qa_agent = roles["qa"].agent(QA_ID, roles["qa"].render(**values, ui=ui_text))
    qa_config = settings.run_config(
        [qa_agent], target_branch=issue.branch, merge=replace(settings.run.merge, resolver=None)
    )
    qa = Forge(qa_config, run_id=f"{run_id}-qa")

    def record(agent_id: str, criterion_id: str, verdict: str, evidence: str) -> None:
        verdicts[criterion_id] = Verdict(verdict, evidence, agent_id)
        qa.bus.publish(
            CriterionReported(
                issue_id=issue.id,
                criterion_id=criterion_id,
                agent_id=agent_id,
                verdict=verdict,
                evidence=evidence,
            )
        )

    qa.add_tools([report_criteria_tool(plan, record)])
    if screenshots is not None:
        qa.add_tools([capture_screenshots_tool(screenshots, qa.agent_workdir)])
    try:
        qa_summary = run(qa)
        ui_error = _ensure_screenshots(screenshots)
    finally:
        if screenshots is not None:
            screenshots.close()

    # 4. tests on the branch tip, evidence
    merge = settings.run.merge
    tests = verify_ref(
        repo, issue.branch, CommandVerifier(merge.verify_command, merge.verify_timeout_s)
    )
    evidence = collect(
        issue,
        plan,
        dev.collector.events,
        qa.collector.events,
        verdicts,
        branch=issue.branch,
        target_branch=target,
        base_commit=base,
        head_commit=git.rev_parse(issue.branch),
        tests=tests,
        test_command=list(merge.verify_command),
        runs=[dev.run_id, qa.run_id],
        screenshots=list(screenshots.shots.values()) if screenshots is not None else [],
        ui_error=ui_error,
    )
    path = write_evidence(evidence, store.dir(issue.id))
    return IssueRun(evidence, path, dev_summary, qa_summary)


SCREENSHOTS_DIR = "screenshots"


def _screenshot_service(
    repo: Path, settings: ProjectSettings, target: str, branch: str, issue_dir: Path
) -> ScreenshotService | None:
    """Compares the app where the issue started (merge base) with the branch tip."""
    if settings.ui is None:
        return None
    out = issue_dir / SCREENSHOTS_DIR
    shutil.rmtree(out, ignore_errors=True)  # screenshots of an earlier run are stale
    git = Git(repo)
    before = git.run("merge-base", target, branch)
    return ScreenshotService(repo, settings.ui, before, git.rev_parse(branch), out)


def _ensure_screenshots(service: ScreenshotService | None) -> str:
    """Capture the default pages if QA did not, so the evidence always shows them."""
    if service is None:
        return ""
    missing = [p for p in service.ui.pages if p not in service.shots]
    if not missing:
        return ""
    try:
        service.capture(missing, reviewed=False)
    except AppError as exc:
        return str(exc)
    return ""
