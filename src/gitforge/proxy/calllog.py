"""JSONL log of model calls: one record per line, one file per agent per proxy session.

Layout: ``<log_dir>/<agent_id>/<session_id>.jsonl``. Logs keep full request/response
bodies so perception can be replayed later without calling the model.
"""

import json
import threading
import uuid
from collections.abc import Iterator
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from gitforge.proxy.providers.base import JSON, Usage


@dataclass
class CallRecord:
    agent_id: str
    provider: str
    method: str
    path: str
    status_code: int
    stream: bool
    duration_ms: int
    usage: Usage
    request: JSON | None
    response: JSON | None
    error: str | None = None
    injected: str | None = None  # notice text added to the request before forwarding
    id: str = field(default_factory=lambda: uuid.uuid4().hex)
    ts: str = field(default_factory=lambda: datetime.now(UTC).isoformat())

    def to_json(self) -> str:
        return json.dumps(asdict(self), ensure_ascii=False)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "CallRecord":
        return cls(**{**data, "usage": Usage(**data.get("usage", {}))})


def new_session_id() -> str:
    """Sortable, filesystem-safe id for one proxy run, e.g. ``20261120-154800``."""
    return datetime.now(UTC).strftime("%Y%m%d-%H%M%S")


class CallLogWriter:
    """Appends call records to per-agent JSONL files. Safe to use from multiple threads."""

    def __init__(self, log_dir: Path, session_id: str | None = None) -> None:
        self.log_dir = log_dir
        self.session_id = session_id or new_session_id()
        self._lock = threading.Lock()

    def path_for(self, agent_id: str) -> Path:
        return self.log_dir / agent_id / f"{self.session_id}.jsonl"

    def write(self, record: CallRecord) -> Path:
        path = self.path_for(record.agent_id)
        line = record.to_json() + "\n"
        with self._lock:
            path.parent.mkdir(parents=True, exist_ok=True)
            with path.open("a", encoding="utf-8") as f:
                f.write(line)
        return path


def read_calls(path: Path) -> Iterator[CallRecord]:
    """Records in the log at ``path``, in the order they were written."""
    with path.open(encoding="utf-8") as f:
        for line_no, line in enumerate(f, start=1):
            if not line.strip():
                continue
            try:
                yield CallRecord.from_dict(json.loads(line))
            except (json.JSONDecodeError, TypeError) as exc:
                raise ValueError(f"{path}:{line_no}: invalid call record: {exc}") from exc
