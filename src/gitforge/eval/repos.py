"""Target repos for evaluation runs: the sample shop and one real project, pinned.

Every run gets a fresh git repo with a single initial commit, so runs never share state.
The real project is cloned once into a cache directory and copied from there.
"""

import shutil
from dataclasses import dataclass
from importlib import resources
from pathlib import Path

from gitforge.demo.setup import copy_sample_repo
from gitforge.workspace.git import Git, GitError, export_tree, init_repo

EVAL_IDENTITY = ("GitForge eval", "eval@gitforge.invalid")


@dataclass(frozen=True)
class RepoSource:
    name: str
    description: str
    url: str | None = None  # None: the sample shop shipped in the package
    ref: str | None = None  # pinned tag
    license: str = ""


SAMPLE_SHOP = RepoSource("sample-shop", "GitForge's sample shop (5 modules, 27 entities)")
MORE_ITERTOOLS = RepoSource(
    "more-itertools",
    "more-itertools 11.2.1: one 5,600-line module of small functions, 765 tests",
    url="https://github.com/more-itertools/more-itertools.git",
    ref="v11.2.1",
    license="MIT",
)
REPOS = {r.name: r for r in (SAMPLE_SHOP, MORE_ITERTOOLS)}


class RepoError(RuntimeError):
    pass


def prepare_repo(source: RepoSource, dest: Path, cache_dir: Path) -> Path:
    """Create ``dest`` as a fresh git repo holding ``source``'s files; return ``dest``."""
    if source.url is None:
        copy_sample_repo(dest)
    else:
        export_tree(_cached_clone(source, cache_dir), "HEAD", dest)
    init_repo(dest, f"{source.name} (evaluation copy)", EVAL_IDENTITY)
    return dest


def source_root(source: RepoSource, cache_dir: Path) -> Path:
    """A read-only directory with ``source``'s files (for indexing, not for runs)."""
    if source.url is None:
        return Path(str(resources.files("gitforge.demo") / "sample_repo"))
    return _cached_clone(source, cache_dir)


def _cached_clone(source: RepoSource, cache_dir: Path) -> Path:
    assert source.url is not None and source.ref is not None
    clone = cache_dir / f"{source.name}-{source.ref}"
    if not (clone / ".git").exists():
        cache_dir.mkdir(parents=True, exist_ok=True)
        try:
            Git(cache_dir).run(
                "-c", "advice.detachedHead=false", "clone", "--quiet", "--depth", "1",
                "--branch", source.ref, source.url, str(clone),
            )  # fmt: skip
        except GitError as exc:
            shutil.rmtree(clone, ignore_errors=True)
            raise RepoError(f"could not clone {source.url} at {source.ref}: {exc}") from exc
    return clone
