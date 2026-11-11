"""Issue files and plan approval in a repo."""

from pathlib import Path

import pytest

from gitforge.config import ConfigError
from gitforge.issues.models import Criterion, Plan, PlanError, PlannedTask
from gitforge.issues.store import IssueNotFound, IssueStore
from tests.conftest import git

ROLES = {"dev", "qa", "planner", "resolver"}


def test_local_and_github_issues(git_repo: Path) -> None:
    store = IssueStore(git_repo)
    assert store.new_local("First").id == "local-1"
    assert store.new_local("Second", "body").id == "local-2"
    issue = store.save_github({"number": 7, "title": "Bug", "body": None, "url": "u",
                               "labels": [{"name": "bug"}]})  # fmt: skip
    assert (issue.id, issue.labels, issue.body) == ("gh-7", ("bug",), "")
    assert [i.id for i in store.list()] == ["gh-7", "local-1", "local-2"]
    assert "/.gitforge/" in (git_repo / ".git/info/exclude").read_text()
    with pytest.raises(IssueNotFound):
        store.get("local-9")
    with pytest.raises(IssueNotFound, match="invalid issue id"):
        store.get("../x")


def test_approval_flow(git_repo: Path) -> None:
    git(git_repo, "config", "user.name", "Ana")
    store = IssueStore(git_repo)
    store.new_local("Ship it")
    with pytest.raises(PlanError, match="no plan yet"):
        store.approve("local-1", ROLES)
    store.save_plan(Plan("local-1", (Criterion("AC1", "ships"),), (PlannedTask("T1", "t", "i"),)))
    with pytest.raises(ConfigError, match="draft"):
        store.approved_plan("local-1", ROLES)
    approved = store.approve("local-1", ROLES)
    assert approved.approved_by == "Ana" and approved.approved
    assert store.approved_plan("local-1", ROLES) == approved
    path = store.plan_path("local-1")
    path.write_text(path.read_text().replace("ships", "ships fast"))
    with pytest.raises(ConfigError, match="changed after approval"):
        store.approved_plan("local-1", ROLES)
