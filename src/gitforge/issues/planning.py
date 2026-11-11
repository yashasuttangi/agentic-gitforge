"""``gitforge issue plan``: a planner agent drafts acceptance criteria and tasks.

The planner runs like any agent (its own worktree, through the proxy) and submits the plan
with the ``submit_plan`` tool. The plan is saved as a draft; nothing runs until a human
reviews it and approves it (``gitforge issue approve``).
"""

from collections.abc import Callable
from dataclasses import replace
from pathlib import Path

from gitforge.agents.roles import load_roles
from gitforge.events.models import PlanSubmitted
from gitforge.forge import Forge, RunSummary, new_run_id
from gitforge.issues.models import Plan, PlanError
from gitforge.issues.store import IssueStore
from gitforge.issues.tools import submit_plan_tool
from gitforge.projects.registry import load_settings

PLANNER_ID = "planner"

ForgeRunner = Callable[[Forge], RunSummary]  # runs a prepared Forge (the CLI adds a dashboard)


def plan_issue(
    repo: Path, issue_id: str, force: bool = False, run: ForgeRunner = Forge.run
) -> tuple[Plan, Path]:
    """Run the planner on ``issue_id``; return the draft plan and where it was saved."""
    store = IssueStore(repo)
    issue = store.get(issue_id)
    existing = store.load_plan(issue_id)
    if existing is not None and existing.status == "approved" and not force:
        raise PlanError(f"{issue_id} already has an approved plan; pass --force to replan")

    roles = load_roles(repo)
    planner = roles["planner"]
    prompt = planner.render(issue_id=issue.id, issue_title=issue.title, issue_body=issue.body)
    settings = load_settings(repo)
    config = settings.run_config(
        [planner.agent(PLANNER_ID, prompt)], merge=replace(settings.run.merge, resolver=None)
    )
    forge = Forge(config, run_id=f"{issue.id}-plan-{new_run_id()}")
    drafts: list[Plan] = []

    def save(plan: Plan, agent_id: str) -> None:
        drafts.append(plan)
        store.save_plan(plan)
        forge.bus.publish(
            PlanSubmitted(
                issue_id=issue.id,
                agent_id=agent_id,
                criteria=len(plan.criteria),
                tasks=len(plan.tasks),
            )
        )

    forge.add_tools([submit_plan_tool(issue, set(roles), save)])
    run(forge)
    if not drafts:
        log = forge.run_dir / f"{PLANNER_ID}.log"
        raise PlanError(f"the planner finished without submitting a plan (log: {log})")
    return drafts[-1], store.plan_path(issue_id)
