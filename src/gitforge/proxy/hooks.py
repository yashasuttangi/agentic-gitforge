"""Extension points that let the engine take part in proxied model calls."""

from pathlib import Path
from typing import Protocol

from gitforge.proxy.calllog import CallRecord
from gitforge.proxy.providers.base import JSON


class ProxyHooks(Protocol):
    def before_forward(self, agent_id: str, call_id: str, request: JSON) -> str | None:
        """Inspect a model call before it is forwarded. Return text to inject, or ``None``."""
        ...

    def after_call(self, record: CallRecord, log_path: Path | None) -> None:
        """Called once a model call has completed and been logged."""
        ...
