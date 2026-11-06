"""``gitforge eval``: run the evaluation and write results, tables and plots."""

import shutil
import tempfile
from pathlib import Path
from typing import TYPE_CHECKING, Annotated

import typer
from rich.console import Console

from gitforge.eval.configs import CONFIGURATIONS
from gitforge.eval.metrics import DEFAULT_PRICE_MODEL, PRICES

if TYPE_CHECKING:
    from gitforge.eval.runner import RunRecord

eval_app = typer.Typer(help="Evaluate GitForge's layers on scripted collision scenarios.")
console = Console()

DEFAULT_SCENARIOS = Path("eval/scenarios")
DEFAULT_OUT = Path("eval/results")
DEFAULT_CACHE = Path("eval/.cache")
DEFAULT_SESSIONS = Path("tests/fixtures/sessions")


@eval_app.command("list")
def list_command(
    scenarios_dir: Annotated[Path, typer.Option(help="Where scenarios live.")] = DEFAULT_SCENARIOS,
) -> None:
    """List scenarios and configurations."""
    from gitforge.eval.scenarios import load_scenarios

    console.print("[bold]Configurations[/bold]")
    for c in CONFIGURATIONS.values():
        console.print(f"  {c.name:18} {c.description}")
    console.print("[bold]Scenarios[/bold]")
    for s in load_scenarios(scenarios_dir):
        console.print(f"  {s.name:24} [{s.repo.name}] {s.description}")


@eval_app.command("run")
def run_command(
    scenario: Annotated[
        list[str] | None, typer.Option("--scenario", "-s", help="Only these.")
    ] = None,
    config: Annotated[list[str] | None, typer.Option("--config", "-c", help="Only these.")] = None,
    scenarios_dir: Annotated[Path, typer.Option(help="Where scenarios live.")] = DEFAULT_SCENARIOS,
    out: Annotated[Path, typer.Option(help="Where results are written.")] = DEFAULT_OUT,
    cache_dir: Annotated[Path, typer.Option(help="Clones of the real repos.")] = DEFAULT_CACHE,
    sessions_dir: Annotated[Path, typer.Option(help="Hand-checked sessions.")] = DEFAULT_SESSIONS,
    price_model: Annotated[str, typer.Option(help=f"Prices for cost: {', '.join(PRICES)}.")] = (
        DEFAULT_PRICE_MODEL
    ),
    runs: Annotated[bool, typer.Option(help="Run the scenarios.")] = True,
    matching: Annotated[bool, typer.Option(help="Score perception matching.")] = True,
    plots: Annotated[bool, typer.Option(help="Write SVG plots (needs matplotlib).")] = True,
    keep_work: Annotated[bool, typer.Option(help="Keep the run repos for inspection.")] = False,
) -> None:
    """Run every scenario under every configuration, score matching, write results."""
    from gitforge.config import ConfigError
    from gitforge.eval.matching import labeled_prompts, score_prompts, score_recorded_sessions
    from gitforge.eval.plots import PlotsUnavailable, write_plots
    from gitforge.eval.report import Results, write_results
    from gitforge.eval.repos import REPOS, RepoError, source_root
    from gitforge.eval.runner import RunRecord, run_matrix
    from gitforge.eval.scenarios import load_scenarios

    if price_model not in PRICES:
        raise typer.BadParameter(f"unknown price model {price_model!r}; known: {sorted(PRICES)}")
    unknown = sorted(set(config or []) - set(CONFIGURATIONS))
    if unknown:
        raise typer.BadParameter(f"unknown configurations {unknown}; known: {list(CONFIGURATIONS)}")
    configurations = [CONFIGURATIONS[n] for n in (config or CONFIGURATIONS)]
    try:
        scenarios = load_scenarios(scenarios_dir, scenario)
    except ConfigError as exc:
        raise typer.BadParameter(str(exc)) from exc

    records: list[RunRecord] = []
    if runs:
        work = Path(tempfile.mkdtemp(prefix="gitforge-eval-"))
        try:
            total = len(scenarios) * len(configurations)
            for number, record in enumerate(
                run_matrix(scenarios, configurations, work, cache_dir.resolve(), price_model), 1
            ):
                records.append(record)
                console.print(f"[{number:>2}/{total}] {_describe(record)}")
        finally:
            if keep_work:
                console.print(f"Run repos kept in {work}")
            else:
                shutil.rmtree(work, ignore_errors=True)

    scores, recorded = {}, None
    if matching:
        try:
            roots = {r.name: source_root(r, cache_dir.resolve()) for r in REPOS.values()}
        except RepoError as exc:
            console.print(f"[red]{exc}[/red]")
            raise typer.Exit(1) from None
        prompts = [p for name, root in roots.items() for p in labeled_prompts(name, root)]
        scores = score_prompts(prompts, roots)
        if sessions_dir.is_dir():
            recorded = score_recorded_sessions(sessions_dir)
        console.print(f"Matching: {len(prompts)} labeled prompts scored")

    results = Results(configurations, scenarios, records, scores, recorded, price_model)
    written = write_results(results, out)
    if plots:
        try:
            written += write_plots(results, out)
        except PlotsUnavailable as exc:
            console.print(f"[yellow]No plots: {exc}[/yellow]")
    for path in written:
        console.print(f"Wrote {path}")
    if any(r.error for r in records):
        raise typer.Exit(1)


def _describe(record: "RunRecord") -> str:
    name = f"{record.scenario} / {record.configuration}"
    if record.skipped:
        return f"{name}: [yellow]skipped[/yellow] ({record.skipped})"
    if record.metrics is None or record.error:
        return f"{name}: [red]error[/red] {record.error}"
    m = record.metrics
    verdict = "[green]correct[/green]" if m.final_ok else "[red]broken[/red]"
    return (
        f"{name}: {m.first_stage.value}, {verdict}, rework {m.rework}, "
        f"stale calls {m.stale_calls} ({record.duration_s:.0f}s)"
    )
