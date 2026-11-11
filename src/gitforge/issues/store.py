"""Issue files under ``<repo>/.gitforge/issues/<id>/``."""

import re
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from gitforge.config import STATE_DIR, ConfigError
from gitforge.issues.models import Issue, Plan, PlanError
from gitforge.workspace.git import Git
from gitforge.workspace.worktrees import exclude_state_dir

ISSUES_DIR = "issues"
ISSUE_ID = re.compile(r"^(gh|local)-[1-9][0-9]*$")


class IssueNotFound(ConfigError):
    pass


class IssueStore:
    def __init__(self, repo: Path) -> None:
        self.repo = repo
        self.root = repo / STATE_DIR / ISSUES_DIR

    # --- issues ---------------------------------------------------------------

    def list(self) -> list[Issue]:
        issues = [Issue.from_text(p.read_text()) for p in self.root.glob("*/issue.md")]
        return sorted(issues, key=lambda i: (i.source, i.number or _local_number(i.id)))

    def get(self, issue_id: str) -> Issue:
        path = self.dir(issue_id) / "issue.md"
        if not path.exists():
            raise IssueNotFound(f"no issue {issue_id!r} (see `gitforge issue list`)")
        return Issue.from_text(path.read_text())

    def save(self, issue: Issue) -> Issue:
        exclude_state_dir(self.repo)
        self.dir(issue.id).mkdir(parents=True, exist_ok=True)
        (self.dir(issue.id) / "issue.md").write_text(issue.to_text())
        return issue

    def new_local(self, title: str, body: str = "") -> Issue:
        numbers = [_local_number(i.id) for i in self.list() if i.source == "local"]
        issue_id = f"local-{max(numbers, default=0) + 1}"
        return self.save(Issue(issue_id, title.strip(), body.strip()))

    def save_github(self, data: dict[str, Any]) -> Issue:
        """Store (or refresh) a GitHub issue from ``gh issue view --json`` output."""
        number = int(data["number"])
        issue_id = f"gh-{number}"
        previous = self.get(issue_id) if (self.dir(issue_id) / "issue.md").exists() else None
        labels = tuple(str(label.get("name", label)) for label in data.get("labels") or ())
        return self.save(
            Issue(
                id=issue_id,
                title=str(data["title"]),
                body=str(data.get("body") or ""),
                source="github",
                number=number,
                url=data.get("url"),
                labels=labels,
                pr_url=previous.pr_url if previous else None,
            )
        )

    def dir(self, issue_id: str) -> Path:
        if not ISSUE_ID.match(issue_id):
            raise IssueNotFound(f"invalid issue id {issue_id!r} (gh-<number> or local-<n>)")
        return self.root / issue_id

    # --- plans ----------------------------------------------------------------

    def plan_path(self, issue_id: str) -> Path:
        return self.dir(issue_id) / "plan.yaml"

    def load_plan(self, issue_id: str) -> Plan | None:
        path = self.plan_path(issue_id)
        return Plan.from_text(path.read_text()) if path.exists() else None

    def save_plan(self, plan: Plan) -> Path:
        path = self.plan_path(plan.issue)
        path.write_text(plan.to_text())
        return path

    def approve(self, issue_id: str, roles: set[str]) -> Plan:
        """Stamp the current plan as approved by the repo's git user."""
        plan = self.load_plan(issue_id)
        if plan is None:
            raise PlanError(f"{issue_id} has no plan yet: run `gitforge issue plan {issue_id}`")
        plan.validate(roles)
        approver = Git(self.repo).run("config", "user.name", check=False) or "unknown"
        approved = plan.approve(approver, datetime.now(UTC).isoformat(timespec="seconds"))
        self.save_plan(approved)
        return approved

    def approved_plan(self, issue_id: str, roles: set[str]) -> Plan:
        plan = self.load_plan(issue_id)
        if plan is None:
            raise PlanError(f"{issue_id} has no plan: run `gitforge issue plan {issue_id}`")
        if plan.status != "approved":
            raise PlanError(
                f"{issue_id}'s plan is a draft: review it, then `gitforge issue approve`"
            )
        if not plan.approved:
            raise PlanError(f"{issue_id}'s plan changed after approval: approve it again")
        plan.validate(roles)
        return plan


def _local_number(issue_id: str) -> int:
    return int(issue_id.split("-", 1)[1]) if issue_id.startswith("local-") else 0
