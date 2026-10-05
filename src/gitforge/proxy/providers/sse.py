"""Incremental Server-Sent Events parser (format-agnostic).

Bytes arrive in arbitrary chunks; complete events are emitted as soon as their
terminating blank line is seen. Spec: https://html.spec.whatwg.org/multipage/server-sent-events.html
"""

import re
from dataclasses import dataclass

_EVENT_BOUNDARY = re.compile(rb"\r\n\r\n|\n\n|\r\r")
_LINE_BREAK = re.compile(r"\r\n|\n|\r")


@dataclass(frozen=True)
class SSEEvent:
    event: str  # "message" when the event has no explicit type
    data: str


class SSEParser:
    def __init__(self) -> None:
        self._buffer = b""

    def feed(self, chunk: bytes) -> list[SSEEvent]:
        """Add ``chunk`` and return any events it completed."""
        self._buffer += chunk
        events: list[SSEEvent] = []
        while match := _EVENT_BOUNDARY.search(self._buffer):
            raw, self._buffer = self._buffer[: match.start()], self._buffer[match.end() :]
            event = _parse_event(raw.decode("utf-8", errors="replace"))
            if event is not None:
                events.append(event)
        return events


def _parse_event(raw: str) -> SSEEvent | None:
    event_type = "message"
    data_lines: list[str] = []
    for line in _LINE_BREAK.split(raw):
        if not line or line.startswith(":"):
            continue
        name, _, value = line.partition(":")
        value = value.removeprefix(" ")
        if name == "event":
            event_type = value
        elif name == "data":
            data_lines.append(value)
    if not data_lines:
        return None
    return SSEEvent(event=event_type, data="\n".join(data_lines))
