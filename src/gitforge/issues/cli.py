"""``gitforge issue``: issues -> approved criteria and tasks -> agents -> evidence -> PR."""

import asyncio
from pathlib import Path
from typing import TYPE_CHECKING, Annotated

import typer
from rich.console import Console
from rich.markdown import Markdown
from rich.table import Table

from gitforge.config import ConfigError
from gitforge.dashboard.server import DEFAULT_DASHBOARD_PORT
from gitforge.issues.github import GitHub, GitHubError
from gitforge.projects.registry import ProjectError, load_settings, resolve_repo

if TYPE_CHECKING:
    from gitforge.forge import Forge, RunSummary
    from gitforge.issues.planning import ForgeRunner

issue_app = typer.Typer(help="Work on issues: plan, approve, run, open a pull request.")
console = Console()

ProjectOpt = Annotated[str | None, typer.Option("--project", "-p", help="Registered project.")]
RepoOpt = Annotated[Path | None, typer.Option(help="Repo path (default: current directory).")]
IssueArg = Annotated[str, typer.Argument(help="Issue id: gh-<number> or local-<n>.")]
DashboardOpt = Annotated[bool, typer.Option(help="Serve the live dashboard.")]
OpenOpt = Annotated[bool, typer.Option("--open-dashboard", help="Open it in a browser.")]


def _repo(project: str | None, repo: Path | None) -> Path:
    try:
        return resolve_repo(project, repo)
    except ProjectError as exc:
        raise typer.BadParameter(str(exc)) from exc


def _fail(exc: Exception) -> typer.Exit:
    console.print(f"[red]{exc}[/]")
    return typer.Exit(1)


def _runner(dashboard: bool, port: int, open_browser: bool) -> "ForgeRunner":
    """Runs each of an issue's runs like ``gitforge run`` (dashboard, clean Ctrl+C)."""
    from gitforge.cli import execute

    def run(forge: "Forge") -> "RunSummary":
        agents = ", ".join(a.id for a in forge.config.agents)
        console.print(f"Run [bold]{forge.run_id}[/] ({agents})")
        return execute(forge, dashboard, port, open_browser, keep_open=False)

    return run


@issue_app.command("new")
def new_command(
    title: Annotated[str, typer.Argument()],
    body: Annotated[str, typer.Option(help="Issue description (Markdown).")] = "",
    project: ProjectOpt = None,
    repo: RepoOpt = None,
) -> None:
    """Create a local issue."""
    from gitforge.issues.store import IssueStore

    issue = IssueStore(_repo(project, repo)).new_local(title, body)
    console.print(f"Created [bold]{issue.id}[/]: {issue.title}")


@issue_app.command("pull")
def pull_command(
    numbers: Annotated[
        list[int] | None, typer.Argument(help="Issue numbers (default: open).")
    ] = None,
    limit: Annotated[int, typer.Option(help="Most open issues to fetch.")] = 30,
    project: ProjectOpt = None,
    repo: RepoOpt = None,
) -> None:
    """Fetch GitHub issues into the project (via the gh CLI)."""
    from gitforge.issues.store import IssueStore

    path = _repo(project, repo)
    try:
        slug = load_settings(path).github
        if slug is None:
            raise ConfigError("no GitHub repo: set `github: owner/repo` in .gitforge/project.yaml")
        gh = GitHub(slug)
        found = [gh.issue(n) for n in numbers] if numbers else gh.issues(limit=limit)
    except (ConfigError, GitHubError) as exc:
        raise _fail(exc) from None
    store = IssueStore(path)
    for data in found:
        issue = store.save_github(data)
        console.print(f"[bold]{issue.id}[/]: {issue.title}")
    console.print(f"{len(found)} issue(s) from {slug}")


@issue_app.command("list")
def list_command(project: ProjectOpt = None, repo: RepoOpt = None) -> None:
    """List issues with their plan and pull request status."""
    from gitforge.issues.store import IssueStore

    store = IssueStore(_repo(project, repo))
    table = Table("Issue", "Title", "Plan", "Evidence", "PR")
    for issue in store.list():
        plan = store.load_plan(issue.id)
        state = "-" if plan is None else ("approved" if plan.approved else plan.status)
        evidence = "yes" if (store.dir(issue.id) / "evidence.md").exists() else "-"
        table.add_row(issue.id, issue.title, state, evidence, issue.pr_url or "-")
    console.print(table)


@issue_app.command("show")
def show_command(issue_id: IssueArg, project: ProjectOpt = None, repo: RepoOpt = None) -> None:
    """Show an issue, its plan and its evidence."""
    from gitforge.issues.store import IssueStore

    store = IssueStore(_repo(project, repo))
    try:
        issue = store.get(issue_id)
    except ConfigError as exc:
        raise _fail(exc) from None
    console.print(Markdown(f"# {issue.id}: {issue.title}\n\n{issue.body}"))
    plan_path = store.plan_path(issue_id)
    if plan_path.exists():
        console.print(f"\n[bold]Plan[/] ({plan_path})")
        console.print(plan_path.read_text())
    evidence = store.dir(issue_id) / "evidence.md"
    if evidence.exists():
        console.print(Markdown(evidence.read_text()))


@issue_app.command("plan")
def plan_command(
    issue_id: IssueArg,
    force: Annotated[bool, typer.Option(help="Replace an approved plan.")] = False,
    dashboard: DashboardOpt = False,
    dashboard_port: Annotated[int, typer.Option()] = DEFAULT_DASHBOARD_PORT,
    open_browser: OpenOpt = False,
    project: ProjectOpt = None,
    repo: RepoOpt = None,
) -> None:
    """Have the planner agent draft acceptance criteria and tasks (for your approval)."""
    from gitforge.issues.planning import plan_issue

    try:
        runner = _runner(dashboard, dashboard_port, open_browser)
        plan, path = plan_issue(_repo(project, repo), issue_id, force, run=runner)
    except ConfigError as exc:
        raise _fail(exc) from None
    except (KeyboardInterrupt, asyncio.CancelledError):
        console.print("\nInterrupted.")
        raise typer.Exit(130) from None
    console.print(plan.to_text())
    console.print(
        f"Draft plan: {path}\nReview and edit it, then: gitforge issue approve {issue_id}"
    )


@issue_app.command("approve")
def approve_command(issue_id: IssueArg, project: ProjectOpt = None, repo: RepoOpt = None) -> None:
    """Approve the plan as it is now (editing it afterwards withdraws the approval)."""
    from gitforge.agents.roles import load_roles
    from gitforge.issues.store import IssueStore

    path = _repo(project, repo)
    try:
        plan = IssueStore(path).approve(issue_id, set(load_roles(path)))
    except ConfigError as exc:
        raise _fail(exc) from None
    console.print(
        f"Approved {issue_id} ({len(plan.criteria)} criteria, {len(plan.tasks)} tasks) "
        f"as {plan.approved_by}. Next: gitforge issue run {issue_id}"
    )


@issue_app.command("run")
def run_command(
    issue_id: IssueArg,
    dashboard: DashboardOpt = True,
    dashboard_port: Annotated[int, typer.Option()] = DEFAULT_DASHBOARD_PORT,
    open_browser: OpenOpt = False,
    project: ProjectOpt = None,
    repo: RepoOpt = None,
) -> None:
    """Work the approved plan: one agent per task, then QA, then tests and evidence."""
    from gitforge.issues.runs import run_issue
    from gitforge.merge.engine import MergeSetupError

    try:
        runner = _runner(dashboard, dashboard_port, open_browser)
        result = run_issue(_repo(project, repo), issue_id, run=runner)
    except (ConfigError, MergeSetupError) as exc:
        raise _fail(exc) from None
    except (KeyboardInterrupt, asyncio.CancelledError):
        console.print("\nInterrupted: agents stopped, worktrees and branches kept.")
        raise typer.Exit(130) from None
    evidence = result.evidence
    console.print(Markdown(result.evidence_path.read_text()))
    console.print(f"Evidence: {result.evidence_path}")
    if evidence.ready:
        console.print(f"Next: gitforge issue pr {issue_id} --open")
    else:
        raise typer.Exit(1)


@issue_app.command("pr")
def pr_command(
    issue_id: IssueArg,
    open_pr_: Annotated[
        bool, typer.Option("--open", help="Push and open the pull request.")
    ] = False,
    project: ProjectOpt = None,
    repo: RepoOpt = None,
) -> None:
    """Prepare the pull request; with --open, push the branch and open it on GitHub."""
    import shlex

    from gitforge.issues.pr import open_pr, prepare_pr
    from gitforge.workspace.git import GitError

    path = _repo(project, repo)
    try:
        if not open_pr_:
            pr = prepare_pr(path, issue_id)
            console.print(f"Pull request body: {pr.body_file}")
            console.print("Dry run. With --open, GitForge runs:")
            for command in pr.commands:
                console.print(f"  {shlex.join(command)}")
            if pr.repo is None:
                console.print("[yellow]No GitHub repo configured (github: owner/repo).[/]")
            return
        pr = open_pr(path, issue_id)
    except (ConfigError, GitHubError, GitError) as exc:
        raise _fail(exc) from None
    console.print(f"Opened {pr.url}")
