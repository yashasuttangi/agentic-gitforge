"""Command-line entry point: ``gitforge <command>``.

Commands: ``init`` (prepare a target repo), ``run`` (agents + engine), ``demo`` (scripted
showcase), ``dashboard`` (replay runs), ``proxy`` (standalone model proxy), ``inspect``
(entities seen per call), ``claims`` (active claims), ``clean`` (remove GitForge worktrees),
``eval`` (evaluation: ``eval run``, ``eval list``), and the forge shell: ``project``
(register repos), ``issue`` (plan, approve, run, pr), ``roles`` and ``app`` (the web/desktop UI).
"""

import asyncio
import json
import logging
import webbrowser
from pathlib import Path
from typing import TYPE_CHECKING, Annotated

import typer
from rich.console import Console
from rich.table import Table

from gitforge.app.cli import app_command
from gitforge.config import ConfigError, PerceptionSettings, ProxySettings, load_run_config
from gitforge.dashboard.server import DEFAULT_DASHBOARD_PORT, serve_alongside
from gitforge.eval.cli import eval_app
from gitforge.issues.cli import issue_app
from gitforge.perception.index import FingerprintIndex
from gitforge.perception.matcher import LineMatcher
from gitforge.perception.replay import CallContext, context_sets
from gitforge.projects.cli import project_app
from gitforge.proxy.calllog import read_calls
from gitforge.proxy.pricing import PRICES_AS_OF, UsageTotals, call_cost, logged_usage
from gitforge.serving import GRACEFUL_SHUTDOWN_S, cancel_on_sigterm
from gitforge.store.db import default_db_path

if TYPE_CHECKING:
    from gitforge.forge import Forge, RunSummary

app = typer.Typer(help="GitForge: track what each AI agent sees and changes.", no_args_is_help=True)
app.add_typer(eval_app, name="eval")
app.command("app")(app_command)
app.add_typer(project_app, name="project")
app.add_typer(issue_app, name="issue")
console = Console()

_proxy_defaults = ProxySettings()
_perception_defaults = PerceptionSettings()


@app.callback()
def main(verbose: Annotated[bool, typer.Option("--verbose", "-v")] = False) -> None:
    logging.basicConfig(level=logging.DEBUG if verbose else logging.INFO, format="%(message)s")
    if not verbose:
        logging.getLogger("httpx").setLevel(logging.WARNING)  # one line per proxied request


@app.command()
def proxy(
    upstream: Annotated[str, typer.Option(help="Real model API base URL.")] = (
        _proxy_defaults.upstream_url
    ),
    host: Annotated[str, typer.Option()] = _proxy_defaults.host,
    port: Annotated[int, typer.Option()] = _proxy_defaults.port,
    log_dir: Annotated[Path, typer.Option(help="Where JSONL call logs are written.")] = (
        _proxy_defaults.log_dir
    ),
) -> None:
    """Run the local model proxy."""
    import uvicorn

    from gitforge.proxy.app import create_app

    settings = ProxySettings(upstream_url=upstream, host=host, port=port, log_dir=log_dir)
    console.print(f"Proxying [bold]{settings.provider}[/] calls to {upstream}")
    console.print(f"Logs: {log_dir.resolve()}/<agent_id>/<session>.jsonl")
    console.print(f"Point an agent at: http://{host}:{port}/agents/<agent_id>")
    uvicorn.run(create_app(settings), host=host, port=port, log_level="warning")


@app.command()
def inspect(
    log: Annotated[Path, typer.Argument(exists=True, dir_okay=False, help="A JSONL call log.")],
    repo: Annotated[
        Path, typer.Option(exists=True, file_okay=False, help="Repo the agent worked on.")
    ] = Path("."),
    as_json: Annotated[bool, typer.Option("--json", help="Machine-readable output.")] = False,
    min_line_length: Annotated[int, typer.Option()] = _perception_defaults.min_line_length,
    min_hits: Annotated[int, typer.Option()] = _perception_defaults.min_hits,
    min_coverage: Annotated[float, typer.Option()] = _perception_defaults.min_coverage,
) -> None:
    """Print the entities seen in each model call of a recorded session.

    Entities are indexed from the repo's current working tree.
    """
    index = FingerprintIndex.from_repo(repo, min_line_length=min_line_length)
    matcher = LineMatcher(index, min_hits=min_hits, min_coverage=min_coverage)
    results = context_sets(read_calls(log), matcher)

    if as_json:
        typer.echo(json.dumps([_context_json(r) for r in results], indent=2))
    else:
        console.print(f"Indexed {len(index)} entities from {repo.resolve()}")
        for number, result in enumerate(results, start=1):
            _print_context(number, result)


def _context_json(result: CallContext) -> dict[str, object]:
    return {
        "call_id": result.call.id,
        "ts": result.call.ts,
        "entities": [
            {"id": m.entity.id, "version": m.entity.version, "hits": m.hits, "total": m.total}
            for m in result.matches
        ],
    }


def _print_context(number: int, result: CallContext) -> None:
    call = result.call
    model = (call.request or {}).get("model", "?")
    usage = logged_usage(call.usage, call.response)
    cost = call_cost(str(model), usage)
    console.print(
        f"\n[bold]Call {number}[/] · {call.ts} · {model} · "
        f"tokens in={usage.input_tokens} cache write={usage.cache_creation_input_tokens} "
        f"cache read={usage.cache_read_input_tokens} out={usage.output_tokens} · "
        f"{'unpriced' if cost is None else f'${cost:.4f}'} · {len(result.matches)} entities"
    )
    if not result.matches:
        return
    table = Table()
    table.add_column("Entity")
    table.add_column("Kind")
    table.add_column("Lines matched", justify="right")
    for m in result.matches:
        table.add_row(m.entity.id, m.entity.kind, f"{m.hits}/{m.total} ({m.coverage:.0%})")
    console.print(table)


@app.command()
def run(
    run_file: Annotated[Path, typer.Argument(exists=True, dir_okay=False, help="YAML run file.")],
    dashboard: Annotated[bool, typer.Option(help="Serve the live dashboard.")] = True,
    dashboard_port: Annotated[int, typer.Option()] = DEFAULT_DASHBOARD_PORT,
    open_browser: Annotated[bool, typer.Option("--open/--no-open", help="Open it.")] = False,
) -> None:
    """Run agents in parallel worktrees with perception, claims, notices and a merge queue."""
    from gitforge.forge import Forge
    from gitforge.merge.engine import MergeSetupError

    try:
        config = load_run_config(run_file)
    except ConfigError as exc:
        raise typer.BadParameter(str(exc), param_hint="RUN_FILE") from exc
    forge = Forge(config)
    console.print(f"Run [bold]{forge.run_id}[/] on {config.repo} ({config.target_branch})")
    proxy = config.proxy
    console.print(f"Proxy: http://{proxy.host}:{proxy.port} -> {proxy.upstream_url}")
    try:
        summary = execute(forge, dashboard, dashboard_port, open_browser, keep_open=False)
    except MergeSetupError as exc:
        console.print(f"[red]cannot start:[/] {exc}")
        raise typer.Exit(1) from exc
    except (KeyboardInterrupt, asyncio.CancelledError):
        console.print("\nInterrupted: agents stopped, worktrees and branches kept.")
        raise typer.Exit(130) from None
    print_summary(forge, summary)


def execute(
    forge: "Forge", dashboard: bool, port: int, open_browser: bool, keep_open: bool
) -> "RunSummary":
    """Run ``forge``, optionally with the dashboard alongside it. Ctrl+C or SIGTERM stop the
    run cleanly (agents terminated, servers stopped)."""
    if not dashboard:
        return asyncio.run(cancel_on_sigterm(forge.run_async()))

    def ready(url: str) -> None:
        console.print(f"Dashboard: [bold]{url}[/]")
        if open_browser:
            webbrowser.open(url)

    db_path = default_db_path(forge.repo)
    work = serve_alongside(
        forge.run_async(), db_path, port=port, on_ready=ready, keep_open=keep_open
    )
    return asyncio.run(cancel_on_sigterm(work))


def print_summary(forge: "Forge", summary: "RunSummary") -> None:
    table = Table(title=f"Run {summary.run_id}", title_justify="left")
    table.add_column("Metric")
    table.add_column("Value", justify="right")
    for agent_id, code in summary.agent_returncodes.items():
        table.add_row(f"agent {agent_id} exit code", str(code))
    table.add_row("model calls", str(summary.model_calls))
    table.add_row("entity changes", str(summary.changes))
    table.add_row("staleness events", str(summary.staleness_events))
    table.add_row("notices delivered", str(summary.notices_delivered))
    table.add_row("notices dropped", str(summary.notices_dropped))
    table.add_row("claims", str(summary.claims))
    table.add_row("predicted warnings", str(summary.predicted))
    table.add_row("merges accepted", str(summary.merges_accepted))
    table.add_row("merges rejected", str(summary.merges_rejected))
    table.add_row("engine errors", str(summary.errors))
    usage = summary.usage
    table.add_row(
        "prompt tokens",
        f"{usage.prompt_tokens:,} ({usage.input_tokens:,} uncached, "
        f"{usage.cache_write_tokens:,} cache writes, {usage.cache_read_tokens:,} cache reads)",
    )
    table.add_row("output tokens", f"{usage.output_tokens:,}")
    table.add_row("cost (USD)", usage.describe_cost())
    console.print(table)
    for agent_id, reason in summary.incomplete.items():
        console.print(f"[yellow]Incomplete:[/] {agent_id} landed no work: {reason}.")
    console.print(f"Worktrees: {forge.worktrees.root}")
    console.print(f"Agent output: {forge.run_dir}")


@app.command()
def init(
    repo: Annotated[Path, typer.Option(exists=True, file_okay=False)] = Path("."),
) -> None:
    """Prepare a git repo for GitForge: Weave merge driver and local state directory.

    Uses ``weave setup --local``, so tracked files such as .gitattributes are not changed.
    """
    from gitforge.intent.weave import PINNED_WEAVE_VERSION, WeaveError, require_weave, setup_repo
    from gitforge.workspace.git import Git, GitError
    from gitforge.workspace.worktrees import exclude_state_dir

    try:
        Git(repo).rev_parse("HEAD")
        version = require_weave()
        setup_repo(repo)
    except (GitError, WeaveError) as exc:
        console.print(f"[red]init failed:[/] {exc}")
        raise typer.Exit(1) from exc
    exclude_state_dir(repo)
    note = "" if version == PINNED_WEAVE_VERSION else f" (tested with {PINNED_WEAVE_VERSION})"
    console.print(f"Weave {version}{note}: merge driver configured in .git/info/attributes")
    console.print("State directory .gitforge/ excluded locally. Ready for `gitforge run`.")


@app.command()
def claims(
    repo: Annotated[Path, typer.Option(exists=True, file_okay=False)] = Path("."),
    run_id: Annotated[str | None, typer.Option("--run", help="Only this run.")] = None,
) -> None:
    """Show active (unreleased) claims recorded for a repo."""
    from gitforge.store.db import Database
    from gitforge.store.recorder import active_claims

    db_path = default_db_path(repo)
    if not db_path.exists():
        console.print("No GitForge runs recorded in this repo yet.")
        return
    rows = active_claims(Database(db_path), run_id)
    if not rows:
        console.print("No active claims.")
        return
    table = Table()
    for column in ("Run", "Entity", "Agent", "Since"):
        table.add_column(column)
    for row in rows:
        table.add_row(*row)
    console.print(table)


@app.command()
def demo(
    directory: Annotated[Path, typer.Option("--dir", help="Where to create the demo.")] = Path(
        "gitforge-demo"
    ),
    force: Annotated[bool, typer.Option(help="Recreate an existing demo directory.")] = False,
    port: Annotated[int, typer.Option(help="Model proxy port.")] = ProxySettings().port,
    dashboard_port: Annotated[int, typer.Option()] = DEFAULT_DASHBOARD_PORT,
    open_browser: Annotated[bool, typer.Option("--open/--no-open")] = True,
    keep_open: Annotated[
        bool, typer.Option(help="Keep the dashboard up after the run, until Ctrl+C.")
    ] = True,
) -> None:
    """Run a $0 showcase: three scripted agents on a throwaway shop repo, with the dashboard."""
    from gitforge.demo.setup import DemoError, create_demo
    from gitforge.forge import Forge

    try:
        workspace = create_demo(directory, port, force=force)
    except DemoError as exc:
        console.print(f"[red]demo failed:[/] {exc}")
        raise typer.Exit(1) from exc
    console.print(f"Demo repo: {workspace.repo}")
    if workspace.weave:
        console.print(f"Weave {workspace.weave}: entity-level merges and shared claims")
    else:
        console.print(
            "[yellow]Weave not found[/]: using plain git merges and in-memory claims "
            "(brew install weave for entity-level merging)"
        )
    console.print("Three scripted agents, fake model upstream: no API key, $0.\n")
    forge = Forge(load_run_config(workspace.run_file))
    if keep_open:
        console.print("When the run ends, the dashboard stays up until you press Ctrl+C.")
    try:
        summary = execute(forge, True, dashboard_port, open_browser, keep_open=False)
    except (KeyboardInterrupt, asyncio.CancelledError):
        console.print("\nInterrupted: agents stopped.")
        raise typer.Exit(130) from None
    print_summary(forge, summary)
    if keep_open:
        console.print(f"\nReplay any time: gitforge dashboard --repo {workspace.repo}")
        try:
            asyncio.run(cancel_on_sigterm(_serve_until_interrupted(forge.repo, dashboard_port)))
        except (KeyboardInterrupt, asyncio.CancelledError):
            console.print("\nStopped.")


async def _serve_until_interrupted(repo: Path, port: int) -> None:
    """Serve the dashboard until Ctrl+C."""
    await serve_alongside(asyncio.sleep(0), default_db_path(repo), port=port, keep_open=True)


@app.command()
def usage(
    repo: Annotated[Path, typer.Option(exists=True, file_okay=False)] = Path("."),
    run: Annotated[str | None, typer.Option(help="Run id (default: the latest).")] = None,
) -> None:
    """Tokens and cost of a run, per agent, from its call logs."""
    logs = repo / ".gitforge" / "logs"
    files = sorted(logs.glob("*/*.jsonl"))
    run_ids = sorted({f.stem for f in files})
    if not run_ids:
        raise typer.BadParameter(f"no call logs in {logs}")
    run_id = run or run_ids[-1]
    if run_id not in run_ids:
        raise typer.BadParameter(f"no run {run_id!r}; runs: {', '.join(run_ids)}")
    table = Table(title=f"Run {run_id}: tokens and cost", title_justify="left")
    for column in ("Agent", "Calls", "Uncached in", "Cache writes", "Cache reads", "Output"):
        table.add_column(column, justify="left" if column == "Agent" else "right")
    table.add_column("Cost (USD)", justify="right")
    total = UsageTotals()
    for path in (f for f in files if f.stem == run_id):
        agent = UsageTotals()
        for call in read_calls(path):
            call_usage = logged_usage(call.usage, call.response)
            cost = call_cost(str((call.request or {}).get("model") or ""), call_usage)
            agent.add(call_usage, cost)
            total.add(call_usage, cost)
        table.add_row(path.parent.name, *_usage_cells(agent))
    table.add_row("[bold]total[/]", *_usage_cells(total))
    console.print(table)
    console.print(f"Anthropic API list prices as of {PRICES_AS_OF}; your Console's Usage page "
                  "is the bill of record.")  # fmt: skip


def _usage_cells(totals: UsageTotals) -> list[str]:
    counts = (totals.calls, totals.input_tokens, totals.cache_write_tokens,
              totals.cache_read_tokens, totals.output_tokens)  # fmt: skip
    return [f"{n:,}" for n in counts] + [totals.describe_cost()]


@app.command(name="dashboard")
def dashboard_command(
    repo: Annotated[Path, typer.Option(exists=True, file_okay=False)] = Path("."),
    port: Annotated[int, typer.Option()] = DEFAULT_DASHBOARD_PORT,
    open_browser: Annotated[bool, typer.Option("--open/--no-open")] = True,
) -> None:
    """Follow the latest run of a repo live, or replay any past run."""
    import uvicorn

    from gitforge.dashboard.server import create_dashboard_app

    url = f"http://127.0.0.1:{port}"
    console.print(f"Dashboard for {repo.resolve()}: [bold]{url}[/] (Ctrl+C to stop)")
    if open_browser:
        webbrowser.open(url)
    app_ = create_dashboard_app(default_db_path(repo))
    uvicorn.run(app_, port=port, log_level="warning", timeout_graceful_shutdown=GRACEFUL_SHUTDOWN_S)


@app.command()
def clean(
    repo: Annotated[Path, typer.Option(exists=True, file_okay=False)] = Path("."),
) -> None:
    """Remove all GitForge worktrees in a repo. Agent branches are kept."""
    from gitforge.workspace.worktrees import remove_all_worktrees

    removed = remove_all_worktrees(repo)
    console.print(f"Removed {len(removed)} worktree(s); branches gitforge/* are kept.")


if __name__ == "__main__":
    app()


@app.command()
def roles(
    repo: Annotated[Path, typer.Option(help="Project repo (adds its custom roles).")] = Path("."),
) -> None:
    """List agent roles: built-in ones and the project's (.gitforge/roles/*.yaml)."""
    from gitforge.agents.roles import load_roles

    try:
        found = load_roles(repo.resolve())
    except ConfigError as exc:
        raise typer.BadParameter(str(exc)) from exc
    table = Table("Role", "Tools", "Launcher", "Description")
    for role in found.values():
        launcher = role.preset or (role.script and f"script {role.script.name}") or "command"
        table.add_row(role.name, ", ".join(role.tools) or "-", str(launcher), role.description)
    console.print(table)


@app.command("scripted-agent", hidden=True)
def scripted_agent(script: Annotated[Path, typer.Argument()]) -> None:
    """Run a scripted fake agent (how the frozen desktop binary launches one)."""
    from gitforge.agents.scripted import main as scripted_main

    raise typer.Exit(scripted_main([str(script)]))
