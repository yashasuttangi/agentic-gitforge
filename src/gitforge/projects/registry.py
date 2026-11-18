"""The project registry (``~/.gitforge/projects.yaml``) and per-project settings."""

import os
import re
from collections.abc import Sequence
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any

import yaml

from gitforge.config import STATE_DIR, AgentConfig, ConfigError, RunConfig, parse_run_config
from gitforge.intent.weave import setup_repo, weave_version
from gitforge.verify.screenshots import UiSettings
from gitforge.workspace.git import Git, GitError
from gitforge.workspace.worktrees import exclude_state_dir

HOME_ENV = "GITFORGE_HOME"
"""Overrides ``~/.gitforge`` (where the registry and cloned projects live)."""

SETTINGS_FILE = "project.yaml"
NAME_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,99}$")
_GITHUB_URL = re.compile(
    r"^(?:https?://github\.com/|git@github\.com:|ssh://git@github\.com/)"
    r"(?P<owner>[\w.-]+)/(?P<repo>[\w.-]+?)(?:\.git)?/?$"
)
_SETTINGS_TEMPLATE = """\
# GitForge settings for this project, used by `gitforge issue plan` and `gitforge issue run`.
# Same keys as a run file (see gitforge/config.py), without `agents`: an issue's plan
# supplies them. `github` names the repo for issues and pull requests. To compare the app's
# pages before and after an issue's work, add a `ui:` section (gitforge/verify/screenshots.py).
{github}target_branch: {branch}
coordinator: {coordinator}
proxy:
  upstream: https://api.anthropic.com   # or "fake" for $0 scripted runs
merge:
  engine: {engine}
  verify: [python, -m, pytest, -q]
"""


class ProjectError(RuntimeError):
    pass


@dataclass(frozen=True)
class Project:
    name: str
    path: Path
    url: str | None = None


def gitforge_home() -> Path:
    return Path(os.environ.get(HOME_ENV) or Path.home() / ".gitforge")


def github_slug(url: str | None) -> str | None:
    """``owner/repo`` for a github.com URL (https or ssh), else ``None``."""
    match = _GITHUB_URL.match(url or "")
    return f"{match['owner']}/{match['repo']}" if match else None


class ProjectRegistry:
    def __init__(self, home: Path | None = None) -> None:
        self.home = home or gitforge_home()
        self.file = self.home / "projects.yaml"

    def list(self) -> list[Project]:
        if not self.file.exists():
            return []
        data = yaml.safe_load(self.file.read_text()) or {}
        return [
            Project(name, Path(entry["path"]), entry.get("url"))
            for name, entry in sorted((data.get("projects") or {}).items())
        ]

    def get(self, name: str) -> Project:
        for project in self.list():
            if project.name == name:
                return project
        known = ", ".join(p.name for p in self.list()) or "none"
        raise ProjectError(f"unknown project {name!r} (registered: {known})")

    def add(self, source: str, name: str | None = None, path: Path | None = None) -> Project:
        """Register ``source``: a local git repo, or a URL to clone (into ``path``, default
        ``<home>/projects/<name>``). Writes default settings if the project has none."""
        local = Path(source).expanduser()
        if local.is_dir():
            repo = local.resolve()
            if not (repo / ".git").exists():
                raise ProjectError(f"{repo} is not a git repository")
            url = Git(repo).try_run("remote", "get-url", "origin")
            project = Project(name or repo.name, repo, url[1].strip() if url[0] == 0 else None)
        else:
            default_name = source.rstrip("/").rsplit("/", 1)[-1].rsplit(":", 1)[-1]
            name = name or default_name.removesuffix(".git")
            dest = (path or self.home / "projects" / name).expanduser().resolve()
            if dest.exists():
                raise ProjectError(f"{dest} already exists; pass --path or register it directly")
            dest.parent.mkdir(parents=True, exist_ok=True)
            try:
                Git(dest.parent).run("clone", "--quiet", source, str(dest))
            except GitError as exc:
                raise ProjectError(f"could not clone {source}: {exc}") from exc
            project = Project(name, dest, source)
        if not NAME_PATTERN.match(project.name):
            raise ProjectError(f"invalid project name {project.name!r}")
        if any(p.name == project.name for p in self.list()):
            raise ProjectError(f"a project named {project.name!r} is already registered")
        write_default_settings(project)
        self._save([*self.list(), project])
        return project

    def remove(self, name: str) -> Project:
        """Unregister ``name``. Its files stay where they are."""
        project = self.get(name)
        self._save([p for p in self.list() if p.name != name])
        return project

    def _save(self, projects: Sequence[Project]) -> None:
        self.home.mkdir(parents=True, exist_ok=True)
        data = {
            "projects": {
                p.name: {"path": str(p.path), **({"url": p.url} if p.url else {})} for p in projects
            }
        }
        self.file.write_text(yaml.safe_dump(data, sort_keys=True))


def resolve_repo(
    project: str | None, repo: Path | None, registry: ProjectRegistry | None = None
) -> Path:
    """The repo a command works on: a registered project, an explicit path, or the cwd."""
    if project is not None:
        return (registry or ProjectRegistry()).get(project).path
    return (repo or Path.cwd()).resolve()


def settings_path(repo: Path) -> Path:
    return repo / STATE_DIR / SETTINGS_FILE


def write_default_settings(project: Project) -> Path:
    """Write ``project.yaml`` (Weave if installed, else plain git) unless one exists."""
    path = settings_path(project.path)
    if path.exists():
        return path
    exclude_state_dir(project.path)
    weave = weave_version() is not None
    if weave:
        setup_repo(project.path)
    slug = github_slug(project.url)
    branch = Git(project.path).run("symbolic-ref", "--short", "HEAD", check=False) or "main"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        _SETTINGS_TEMPLATE.format(
            github=f"github: {slug}\n" if slug else "",
            branch=branch,
            coordinator="weave" if weave else "memory",
            engine="weave" if weave else "git",
        )
    )
    return path


@dataclass(frozen=True)
class ProjectSettings:
    run: RunConfig  # every run-file setting, with no agents yet
    github: str | None  # owner/repo
    ui: UiSettings | None = None  # how to start the app for screenshots (phase 8)

    def run_config(self, agents: Sequence[AgentConfig], **changes: Any) -> RunConfig:
        return replace(self.run, agents=tuple(agents), **changes)


def load_settings(repo: Path) -> ProjectSettings:
    """``<repo>/.gitforge/project.yaml`` (defaults if absent); ``github`` falls back to the
    origin remote."""
    path = settings_path(repo)
    data: dict[str, Any] = {}
    if path.exists():
        loaded = yaml.safe_load(path.read_text()) or {}
        if not isinstance(loaded, dict):
            raise ConfigError(f"{path}: expected a mapping")
        data = loaded
    github = data.pop("github", None)
    ui_data = data.pop("ui", None)
    ui = None
    if ui_data is not None:
        if not isinstance(ui_data, dict):
            raise ConfigError(f"{path}: ui must be a mapping")
        ui = UiSettings.from_dict(ui_data)
    if "agents" in data:
        raise ConfigError(f"{path}: agents come from issue plans, not project settings")
    run = parse_run_config({**data, "repo": str(repo)}, base_dir=path.parent, require_agents=False)
    if github is None:
        code, url = Git(repo).try_run("remote", "get-url", "origin")
        github = github_slug(url.strip()) if code == 0 else None
    return ProjectSettings(run, str(github) if github else None, ui)
