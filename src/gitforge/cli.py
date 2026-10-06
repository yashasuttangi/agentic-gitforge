"""Command-line entry point: ``gitforge <command>``.

Phase 1 commands: ``proxy`` (run the model proxy) and ``inspect`` (entities seen per call).
"""

import json
import logging
from pathlib import Path
from typing import Annotated

import typer
from rich.console import Console
from rich.table import Table

from gitforge.config import PerceptionSettings, ProxySettings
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


if __name__ == "__main__":
    app()
