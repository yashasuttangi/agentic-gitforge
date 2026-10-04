"""Shared test fixtures."""

from pathlib import Path

import pytest

from gitforge.perception.index import FingerprintIndex
from gitforge.perception.matcher import LineMatcher

FIXTURES = Path(__file__).parent / "fixtures"
SAMPLE_REPO = FIXTURES / "sample_repo"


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
