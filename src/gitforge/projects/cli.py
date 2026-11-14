"""``gitforge project``: register repos to work on."""

from pathlib import Path
from typing import Annotated

import typer
from rich.console import Console
from rich.table import Table

from gitforge.projects.registry import ProjectError, ProjectRegistry, settings_path

project_app = typer.Typer(help="Register projects: GitHub repos or local clones.")
console = Console()


@project_app.command("add")
def add_command(
    source: Annotated[str, typer.Argument(help="Repo URL to clone, or a local git repo path.")],
    name: Annotated[str | None, typer.Option(help="Project name (default: repo name).")] = None,
    path: Annotated[Path | None, typer.Option(help="Clone here instead of ~/.gitforge.")] = None,
) -> None:
    """Clone a repo (or register a local one) and write its default settings."""
    try:
        project = ProjectRegistry().add(source, name=name, path=path)
    except ProjectError as exc:
        console.print(f"[red]{exc}[/]")
        raise typer.Exit(1) from None
    console.print(f"Project [bold]{project.name}[/] at {project.path}")
    console.print(f"Settings: {settings_path(project.path)} (review the test command)")


@project_app.command("list")
def list_command() -> None:
    """List registered projects."""
    projects = ProjectRegistry().list()
    if not projects:
        console.print("No projects yet: gitforge project add <repo-url>")
        return
    table = Table("Name", "Path", "URL")
    for project in projects:
        table.add_row(project.name, str(project.path), project.url or "-")
    console.print(table)


@project_app.command("remove")
def remove_command(name: Annotated[str, typer.Argument()]) -> None:
    """Unregister a project (its files are kept)."""
    try:
        project = ProjectRegistry().remove(name)
    except ProjectError as exc:
        console.print(f"[red]{exc}[/]")
        raise typer.Exit(1) from None
    console.print(f"Removed {project.name}; files kept at {project.path}")
