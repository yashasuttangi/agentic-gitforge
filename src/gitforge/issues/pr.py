"""``gitforge issue pr``: the pull request for an issue, with the evidence report as its body.

Without ``--open`` it only writes ``pr.md`` and shows what it would run. With ``--open`` it
pushes the issue branch to ``origin`` and opens the pull request with ``gh pr create``.

Screenshots go to the orphan branch ``gitforge/evidence`` (``<issue id>/<file>.png``), never
into the code; the pull request body embeds them by URL, pinned to the evidence commit.
"""

import os
import re
import subprocess
import tempfile
from dataclasses import dataclass, replace
from pathlib import Path

from gitforge.config import ConfigError
from gitforge.issues.github import GitHub
from gitforge.issues.store import IssueStore
from gitforge.projects.registry import load_settings
from gitforge.workspace.git import Git, GitError

EVIDENCE_BRANCH = "gitforge/evidence"
EVIDENCE_IDENTITY = ("GitForge", "gitforge@gitforge.invalid")
_IMAGE_LINK = re.compile(r"\]\(screenshots/([^)\s]+)\)")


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
    if screenshot_files(store.dir(issue_id)):
        commands.append(["git", "push", "origin", EVIDENCE_BRANCH])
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
    files = screenshot_files(store.dir(issue_id))
    if files:
        commit = publish_screenshots(repo, issue_id, files)
        Git(repo).run("push", "--quiet", "origin", EVIDENCE_BRANCH)
        base = f"https://github.com/{pr.repo}/blob/{commit}/{issue_id}/"
        body = pr.body_file.read_text()
        pr.body_file.write_text(_IMAGE_LINK.sub(lambda m: f"]({base}{m[1]}?raw=true)", body))
    url = (gh or GitHub(pr.repo)).create_pr(pr.base, pr.head, pr.title, pr.body_file, cwd=repo)
    store.save(replace(issue, pr_url=url))
    return replace(pr, url=url)


def screenshot_files(issue_dir: Path) -> list[Path]:
    return sorted((issue_dir / "screenshots").glob("*.png"))


def publish_screenshots(repo: Path, issue_id: str, files: list[Path]) -> str:
    """Commit ``files`` as ``<issue_id>/<name>`` on the evidence branch; return the commit.

    Uses a temporary index, so neither the working tree nor any other branch is touched.
    """
    git = Git(repo)
    code, parent = git.try_run("rev-parse", "--verify", "--quiet", f"refs/heads/{EVIDENCE_BRANCH}")
    with tempfile.TemporaryDirectory(prefix="gitforge-index-") as tmp:
        env = {**os.environ, "GIT_INDEX_FILE": str(Path(tmp) / "index")}

        def plumbing(*args: str) -> str:
            name, email = EVIDENCE_IDENTITY
            result = subprocess.run(
                ["git", "-c", f"user.name={name}", "-c", f"user.email={email}", *args],
                cwd=repo, env=env, capture_output=True, text=True, check=False,
            )  # fmt: skip
            if result.returncode != 0:
                raise GitError(f"git {args[0]} failed: {result.stderr.strip()}")
            return result.stdout.strip()

        if code == 0:
            plumbing("read-tree", parent.strip())
        for path in files:
            blob = plumbing("hash-object", "-w", str(path))
            plumbing(
                "update-index", "--add", "--cacheinfo", f"100644,{blob},{issue_id}/{path.name}"
            )
        tree = plumbing("write-tree")
        parents = ["-p", parent.strip()] if code == 0 else []
        commit = plumbing("commit-tree", tree, *parents, "-m", f"Screenshots for {issue_id}")
    git.run("update-ref", f"refs/heads/{EVIDENCE_BRANCH}", commit)
    return commit
