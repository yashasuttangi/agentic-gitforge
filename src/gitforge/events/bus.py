"""In-process, thread-safe pub/sub for typed events.

Handlers run synchronously in the publisher's thread. A failing handler is logged and
never breaks the publisher or other handlers.
"""

import logging
import threading
from collections.abc import Callable
from typing import Any, TypeVar

from gitforge.events.models import Event

log = logging.getLogger(__name__)

E = TypeVar("E", bound=Event)
Handler = Callable[[Any], None]


class EventBus:
    def __init__(self) -> None:
        self._handlers: list[tuple[type[Event], Handler]] = []
        self._lock = threading.Lock()

    def subscribe(self, event_type: type[E], handler: Callable[[E], None]) -> None:
        """Call ``handler`` for every published event that is an instance of ``event_type``."""
        with self._lock:
            self._handlers.append((event_type, handler))

    def subscribe_all(self, handler: Callable[[Event], None]) -> None:
        self.subscribe(Event, handler)

    def publish(self, event: Event) -> None:
        with self._lock:
            handlers = [h for t, h in self._handlers if isinstance(event, t)]
        for handler in handlers:
            try:
                handler(event)
            except Exception:
                log.exception("event handler %r failed on %s", handler, type(event).__name__)


class EventCollector:
    """Records published events; handy in tests and for run summaries."""

    def __init__(self, bus: EventBus) -> None:
        self.events: list[Event] = []
        self._lock = threading.Lock()
        bus.subscribe_all(self._append)

    def _append(self, event: Event) -> None:
        with self._lock:
            self.events.append(event)

    def of(self, event_type: type[E]) -> list[E]:
        with self._lock:
            return [e for e in self.events if isinstance(e, event_type)]
