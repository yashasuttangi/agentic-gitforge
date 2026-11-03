"""Create the demo workspace: a git copy of the sample shop and a filled-in run file."""

import importlib.util
import shutil
import sys
from dataclasses import dataclass
from importlib import resources
from pathlib import Path

from gitforge.intent.weave import setup_repo, weave_version
from gitforge.workspace.git import init_repo

MARKER = ".gitforge-demo"
"""Marks a directory created by ``gitforge demo``, so ``--force`` only ever replaces those."""

DEMO_IDENTITY = ("GitForge demo", "demo@gitforge.invalid")
SCENARIO_FILES = ("run.yaml", "dev-1.yaml", "dev-2.yaml", "dev-3.yaml")


class DemoError(RuntimeError):
    pass


@dataclass(frozen=True)
class DemoWorkspace:
    root: Path
    repo: Path
    run_file: Path
    weave: str | None  # Weave version used, or None when falling back to plain git


def create_demo(root: Path, proxy_port: int, force: bool = False) -> DemoWorkspace:
    """Create ``root/shop`` (a git repo) and ``root/scenario/run.yaml``."""
    if importlib.util.find_spec("pytest") is None:
        raise DemoError("the demo's merge gate runs the shop's tests: pip install pytest")
    root = root.resolve()
    if root.exists() and any(root.iterdir()):
        if not (root / MARKER).exists():
            raise DemoError(f"{root} exists and was not created by `gitforge demo`")
        if not force:
            raise DemoError(f"{root} already exists; pass --force to recreate it")
        shutil.rmtree(root)
    root.mkdir(parents=True, exist_ok=True)
    (root / MARKER).write_text("Created by `gitforge demo`; safe to delete.\n")

    repo = root / "shop"
    copy_sample_repo(repo)
    init_repo(repo, "Sample shop", DEMO_IDENTITY)

    version = weave_version()
    if version is not None:
        setup_repo(repo)

    scenario = root / "scenario"
    scenario.mkdir()
    package = resources.files("gitforge.demo")
    for name in SCENARIO_FILES:
        text = (package / "scenario" / name).read_text()
        if name == "run.yaml":
            text = (
                text.replace("{repo}", str(repo).replace("'", "''"))
                .replace("{proxy_port}", str(proxy_port))
                .replace("{coordinator}", "weave" if version else "memory")
                .replace("{engine}", "weave" if version else "git")
                .replace("{python}", sys.executable.replace("'", "''"))
            )
        (scenario / name).write_text(text)
    return DemoWorkspace(root, repo, scenario / "run.yaml", version)


def copy_sample_repo(dest: Path) -> None:
    """Copy the sample shop shipped in the package to ``dest`` (no git repo yet)."""
    package = resources.files("gitforge.demo")
    with resources.as_file(package / "sample_repo") as sample:
        shutil.copytree(sample, dest, ignore=shutil.ignore_patterns("__pycache__", ".pytest_cache"))
