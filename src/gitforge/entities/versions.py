"""Source text by entity version, so notices can show entity-level diffs."""

import threading

from gitforge.entities.models import EntityRecord


class VersionStore:
    """Thread-safe ``version -> source text`` map. Versions are content hashes, so entries
    never need invalidating."""

    def __init__(self) -> None:
        self._texts: dict[str, str] = {}
        self._lock = threading.Lock()

    def add(self, records: list[EntityRecord], source: bytes) -> None:
        """Remember the source text of each record parsed from ``source``."""
        texts = {r.version: entity_text(r, source) for r in records}
        with self._lock:
            self._texts.update(texts)

    def get(self, version: str | None) -> str | None:
        if version is None:
            return None
        with self._lock:
            return self._texts.get(version)


def entity_text(record: EntityRecord, source: bytes) -> str:
    return source[record.start_byte : record.end_byte].decode("utf-8", errors="replace")
