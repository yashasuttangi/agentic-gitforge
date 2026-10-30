"""Create the demo workspace: a git copy of the sample shop and a filled-in run file."""

import importlib.util
import shutil
import subprocess
import sys
from dataclasses import dataclass
from importlib import resources
from pathlib import Path

from gitforge.intent.weave import setup_repo, weave_version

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
    package = resources.files("gitforge.demo")
    with resources.as_file(package / "sample_repo") as sample:
        shutil.copytree(sample, repo, ignore=shutil.ignore_patterns("__pycache__", ".pytest_cache"))
    _git(repo, "init", "-q", "-b", "main")
    _git(repo, "add", ".")
    _git(repo, "commit", "-q", "-m", "Sample shop")

    version = weave_version()
    if version is not None:
        setup_repo(repo)

    scenario = root / "scenario"
    scenario.mkdir()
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


def _git(repo: Path, *args: str) -> None:
    name, email = DEMO_IDENTITY
    subprocess.run(
        ["git", "-c", f"user.name={name}", "-c", f"user.email={email}", *args],
        cwd=repo, check=True, capture_output=True,
    )  # fmt: skip
