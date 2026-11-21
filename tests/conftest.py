"""Shared test fixtures."""

import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from gitforge.perception.index import FingerprintIndex
from gitforge.perception.matcher import LineMatcher

FIXTURES = Path(__file__).parent / "fixtures"
SAMPLE_REPO = Path(__file__).parents[1] / "src/gitforge/demo/sample_repo"
"""The sample repo ships inside the package (used by ``gitforge demo``) and by the tests."""


@pytest.fixture(scope="session")
def sample_repo() -> Path:
    return SAMPLE_REPO


@pytest.fixture(scope="session")
def sample_index() -> FingerprintIndex:
    return FingerprintIndex.from_repo(SAMPLE_REPO)


@pytest.fixture
def matcher(sample_index: FingerprintIndex) -> LineMatcher:
    return LineMatcher(sample_index)


def read_sample(relative: str) -> str:
    return (SAMPLE_REPO / relative).read_text()


def numbered(text: str) -> str:
    """Render ``text`` like ``cat -n``, as agent file-view tools do."""
    return "\n".join(f"{i:6}\t{line}" for i, line in enumerate(text.splitlines(), start=1))


def git(cwd: Path, *args: str) -> str:
    """Run git with a fixed test identity (CI machines have none configured)."""
    result = subprocess.run(
        ["git", "-c", "user.name=Test", "-c", "user.email=test@example.com", *args],
        cwd=cwd, capture_output=True, text=True, check=True,
    )  # fmt: skip
    return result.stdout.strip()


@pytest.fixture
def git_repo(tmp_path: Path) -> Path:
    """A fresh git repo on ``main`` containing a copy of the sample repo."""
    repo = tmp_path / "shop"
    shutil.copytree(
        SAMPLE_REPO, repo, ignore=shutil.ignore_patterns("__pycache__", ".pytest_cache")
    )
    git(repo, "init", "-q", "-b", "main")
    git(repo, "add", ".")
    git(repo, "commit", "-q", "-m", "initial")
    return repo


def edit_file(path: Path, old: str, new: str) -> None:
    text = path.read_text()
    assert old in text, f"{old!r} not in {path}"
    path.write_text(text.replace(old, new, 1))


requires_weave = pytest.mark.skipif(
    shutil.which("weave") is None, reason="Weave is not installed (brew install weave)"
)


TEST_COMMAND = (sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider")
"""The sample repo's own tests, run with this interpreter (has pytest installed)."""


def commit_all(cwd: Path, message: str) -> str:
    git(cwd, "add", "-A")
    git(cwd, "commit", "-qm", message)
    return git(cwd, "rev-parse", "HEAD")


def _browser_installed() -> bool:
    """Playwright and its Chromium are available (screenshots, phase 8)."""
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        return False
    try:
        with sync_playwright() as playwright:
            return Path(playwright.chromium.executable_path).exists()
    except Exception:
        return False


requires_browser = pytest.mark.skipif(
    not _browser_installed(),
    reason="needs Playwright's Chromium (uv run playwright install chromium)",
)
