"""``gitforge issue pr``: the pull request for an issue, with the evidence report as its body.

Without ``--open`` it only writes ``pr.md`` and shows what it would run. With ``--open`` it
pushes the issue branch to ``origin`` and opens the pull request with ``gh pr create``.
"""

from dataclasses import dataclass, replace
from pathlib import Path

from gitforge.config import ConfigError
from gitforge.issues.github import GitHub
from gitforge.issues.store import IssueStore
from gitforge.projects.registry import load_settings
from gitforge.workspace.git import Git


@dataclass(frozen=True)
class PullRequest:
    title: str
    body_file: Path
    base: str
    head: str
    repo: str | None  # owner/repo
    commands: list[list[str]]  # what --open runs
    url: str | None = None  # set once opened


def prepare_pr(repo: Path, issue_id: str) -> PullRequest:
    store = IssueStore(repo)
    issue = store.get(issue_id)
    evidence = store.dir(issue_id) / "evidence.md"
    if not evidence.exists():
        raise ConfigError(f"no evidence for {issue_id} yet: run `gitforge issue run {issue_id}`")
    settings = load_settings(repo)
    base = settings.run.target_branch
    title = f"{issue.title} ({issue.id})"
    body_file = store.dir(issue_id) / "pr.md"
    body_file.write_text(evidence.read_text())
    commands = [["git", "push", "--set-upstream", "origin", issue.branch]]
    if settings.github is not None:
        create = ["gh", "pr", "create", "--repo", settings.github, "--base", base]
        commands.append(
            [*create, "--head", issue.branch, "--title", title, "--body-file", str(body_file)]
        )
    return PullRequest(title, body_file, base, issue.branch, settings.github, commands)


def open_pr(repo: Path, issue_id: str, gh: GitHub | None = None) -> PullRequest:
    """Push the issue branch and open the pull request; records its URL on the issue."""
    pr = prepare_pr(repo, issue_id)
    if pr.repo is None:
        raise ConfigError("no GitHub repo: set `github: owner/repo` in .gitforge/project.yaml")
    store = IssueStore(repo)
    issue = store.get(issue_id)
    if issue.pr_url:
        raise ConfigError(f"{issue_id} already has a pull request: {issue.pr_url}")
    Git(repo).run("push", "--quiet", "--set-upstream", "origin", issue.branch)
    url = (gh or GitHub(pr.repo)).create_pr(pr.base, pr.head, pr.title, pr.body_file, cwd=repo)
    store.save(replace(issue, pr_url=url))
    return replace(pr, url=url)
