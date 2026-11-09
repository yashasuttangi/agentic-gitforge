"""Project registry, cloning, and per-project settings."""

from pathlib import Path

import pytest

from gitforge.config import ConfigError
from gitforge.projects.registry import (
    ProjectError,
    ProjectRegistry,
    github_slug,
    load_settings,
    resolve_repo,
    settings_path,
)
from tests.conftest import git


@pytest.mark.parametrize(
    ("url", "slug"),
    [
        ("https://github.com/acme/shop", "acme/shop"),
        ("https://github.com/acme/shop.git", "acme/shop"),
        ("git@github.com:acme/shop.git", "acme/shop"),
        ("ssh://git@github.com/acme/shop.js.git", "acme/shop.js"),
        ("https://gitlab.com/acme/shop", None),
        (None, None),
    ],
)
def test_github_slug(url: str | None, slug: str | None) -> None:
    assert github_slug(url) == slug


def test_register_local_and_clone(git_repo: Path, tmp_path: Path) -> None:
    registry = ProjectRegistry(tmp_path / "home")
    local = registry.add(str(git_repo))
    assert (local.name, local.path, local.url) == ("shop", git_repo.resolve(), None)
    assert settings_path(git_repo).exists()

    bare = tmp_path / "remote.git"
    git(tmp_path, "clone", "-q", "--bare", str(git_repo), str(bare))
    cloned = registry.add(f"file://{bare}", name="shop-copy")
    assert cloned.path == (tmp_path / "home/projects/shop-copy").resolve()
    assert (cloned.path / "shop/pricing.py").exists()
    assert [p.name for p in registry.list()] == ["shop", "shop-copy"]
    assert resolve_repo("shop-copy", None, registry) == cloned.path

    with pytest.raises(ProjectError, match="already registered"):
        registry.add(str(git_repo))
    with pytest.raises(ProjectError, match="already exists"):
        registry.add(f"file://{bare}", name="shop-copy")
    with pytest.raises(ProjectError, match="could not clone"):
        registry.add(f"file://{tmp_path}/missing.git")
    assert registry.remove("shop").path == git_repo.resolve()
    assert git_repo.exists() and [p.name for p in registry.list()] == ["shop-copy"]
    with pytest.raises(ProjectError, match="unknown project"):
        registry.get("shop")


def test_settings(git_repo: Path) -> None:
    defaults = load_settings(git_repo)
    assert (defaults.run.target_branch, defaults.run.agents, defaults.github) == ("main", (), None)
    git(git_repo, "remote", "add", "origin", "git@github.com:acme/shop.git")
    assert load_settings(git_repo).github == "acme/shop"

    path = settings_path(git_repo)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("github: other/repo\ntarget_branch: dev\nmerge: {engine: git}\n")
    settings = load_settings(git_repo)
    assert (settings.github, settings.run.target_branch, settings.run.merge.engine) == (
        "other/repo", "dev", "git",
    )  # fmt: skip
    path.write_text("agents: []\n")
    with pytest.raises(ConfigError, match="issue plans"):
        load_settings(git_repo)
