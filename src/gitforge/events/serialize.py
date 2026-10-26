"""Events as plain JSON-ready dicts, for the event log and the dashboard."""

import dataclasses
from typing import Any

from gitforge.events.models import Event


def event_type(event: Event) -> str:
    """Stable type name, e.g. ``"ClaimAcquired"``."""
    return type(event).__name__


def event_payload(event: Event) -> dict[str, Any]:
    """Event fields except the timestamp (enums become their string values)."""
    payload = dataclasses.asdict(event)
    payload.pop("ts", None)
    return payload
