"""Command-line entry point: ``gitforge <command>``.

Commands: ``init`` (prepare a target repo), ``run`` (agents + engine), ``proxy`` (standalone
model proxy), ``inspect`` (entities seen per call), ``claims`` (active claims),
``clean`` (remove GitForge worktrees).
"""

import json
import logging
from pathlib import Path
from typing import Annotated

import typer
from rich.console import Console
from rich.table import Table

from gitforge.config import ConfigError, PerceptionSettings, ProxySettings, load_run_config
from gitforge.perception.index import FingerprintIndex
from gitforge.perception.matcher import LineMatcher
from gitforge.perception.replay import CallContext, context_sets
from gitforge.proxy.calllog import read_calls

app = typer.Typer(help="GitForge: track what each AI agent sees and changes.", no_args_is_help=True)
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
    usage = call.usage
    console.print(
        f"\n[bold]Call {number}[/] · {call.ts} · {model} · "
        f"tokens in={usage.input_tokens} out={usage.output_tokens} · "
        f"{len(result.matches)} entities"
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
) -> None:
    """Run agents in parallel worktrees with perception and staleness notices."""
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
        summary = forge.run()
    except MergeSetupError as exc:
        console.print(f"[red]cannot start:[/] {exc}")
        raise typer.Exit(1) from exc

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
    console.print(table)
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
    from gitforge.store.db import Database, default_db_path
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
def clean(
    repo: Annotated[Path, typer.Option(exists=True, file_okay=False)] = Path("."),
) -> None:
    """Remove all GitForge worktrees in a repo. Agent branches are kept."""
    from gitforge.workspace.worktrees import remove_all_worktrees

    removed = remove_all_worktrees(repo)
    console.print(f"Removed {len(removed)} worktree(s); branches gitforge/* are kept.")


if __name__ == "__main__":
    app()
