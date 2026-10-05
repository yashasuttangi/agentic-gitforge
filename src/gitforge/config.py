"""Engine settings.

Phase 1 uses code defaults overridden by CLI options. Loading project and agent-role
config from files arrives with ``gitforge init`` (phase 3) and roles (phase 7).
"""

from dataclasses import dataclass, field
from pathlib import Path

from gitforge.perception.fingerprint import DEFAULT_MIN_LINE_LENGTH
from gitforge.perception.matcher import DEFAULT_MIN_COVERAGE, DEFAULT_MIN_HITS

STATE_DIR = Path(".gitforge")
"""Per-project runtime data (logs, later the SQLite store), relative to the project root."""


@dataclass(frozen=True)
class ProxySettings:
    upstream_url: str = "https://api.anthropic.com"
    provider: str = "anthropic"
    host: str = "127.0.0.1"
    port: int = 8787
    log_dir: Path = field(default_factory=lambda: STATE_DIR / "logs")
    upstream_timeout_s: float = 600.0


@dataclass(frozen=True)
class PerceptionSettings:
    min_line_length: int = DEFAULT_MIN_LINE_LENGTH
    min_hits: int = DEFAULT_MIN_HITS
    min_coverage: float = DEFAULT_MIN_COVERAGE
