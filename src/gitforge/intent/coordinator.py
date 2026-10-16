"""Coordinator protocol: who has claimed which entity (DEVELOPMENT.md §7).

Claims are exclusive and advisory: a claim tells others an agent intends to change an
entity; it does not block edits. Entity ids are GitForge ids (``file::qualname``).
"""

import threading
from typing import Protocol


class Coordinator(Protocol):
    def claim(self, agent_id: str, entity_id: str) -> bool:
        """Claim ``entity_id`` for ``agent_id``. True if the agent now holds it."""
        ...

    def release(self, agent_id: str, entity_id: str) -> None:
        """Release ``agent_id``'s claim. A no-op if the agent does not hold it."""
        ...

    def claims_of(self, agent_id: str) -> set[str]: ...

    def holders(self, entity_id: str) -> set[str]: ...


class InMemoryCoordinator:
    """Process-local coordinator for tests and machines without Weave."""

    def __init__(self) -> None:
        self._holder: dict[str, str] = {}
        self._lock = threading.Lock()

    def claim(self, agent_id: str, entity_id: str) -> bool:
        with self._lock:
            holder = self._holder.setdefault(entity_id, agent_id)
            return holder == agent_id

    def release(self, agent_id: str, entity_id: str) -> None:
        with self._lock:
            if self._holder.get(entity_id) == agent_id:
                del self._holder[entity_id]

    def claims_of(self, agent_id: str) -> set[str]:
        with self._lock:
            return {e for e, holder in self._holder.items() if holder == agent_id}

    def holders(self, entity_id: str) -> set[str]:
        with self._lock:
            holder = self._holder.get(entity_id)
            return {holder} if holder else set()
