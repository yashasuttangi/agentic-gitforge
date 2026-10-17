"""Line-fingerprint -> entity index, updated one file at a time.

Each source line is attributed to the *innermost* entity containing it, so a method's
lines belong to the method, and its class keeps only its own lines (header, attributes,
docstring). Lines outside any entity (imports, module constants) are not indexed.
"""

from collections import defaultdict
from pathlib import Path

from gitforge.entities.models import EntityRecord
from gitforge.entities.parser import iter_python_files, parse_source
from gitforge.perception.fingerprint import DEFAULT_MIN_LINE_LENGTH, line_fingerprint


class FingerprintIndex:
    def __init__(self, min_line_length: int = DEFAULT_MIN_LINE_LENGTH) -> None:
        self.min_line_length = min_line_length
        self._entities: dict[str, EntityRecord] = {}
        self._entity_fps: dict[str, frozenset[str]] = {}
        self._fp_entities: defaultdict[str, set[str]] = defaultdict(set)
        self._file_entities: dict[str, list[str]] = {}

    # --- building -----------------------------------------------------------

    @classmethod
    def from_repo(
        cls, root: Path, min_line_length: int = DEFAULT_MIN_LINE_LENGTH
    ) -> "FingerprintIndex":
        """Index every Python file under ``root``."""
        index = cls(min_line_length)
        for path in iter_python_files(root):
            index.update_file(path.relative_to(root).as_posix(), path.read_bytes())
        return index

    def update_file(self, file: str, source: bytes) -> list[EntityRecord]:
        """(Re)index ``file`` from its current ``source``, replacing any previous entries."""
        self.remove_file(file)
        records = parse_source(source, file)
        lines = source.decode("utf-8", errors="replace").splitlines()
        owners = _innermost_owners(records, len(lines))

        fps_by_entity: defaultdict[str, set[str]] = defaultdict(set)
        for line_no, entity_id in owners.items():
            fp = line_fingerprint(lines[line_no - 1], self.min_line_length)
            if fp is not None:
                fps_by_entity[entity_id].add(fp)

        for record in records:
            fps = frozenset(fps_by_entity.get(record.id, ()))
            self._entities[record.id] = record
            self._entity_fps[record.id] = fps
            for fp in fps:
                self._fp_entities[fp].add(record.id)
        self._file_entities[file] = [r.id for r in records]
        return records

    def remove_file(self, file: str) -> None:
        for entity_id in self._file_entities.pop(file, []):
            for fp in self._entity_fps.pop(entity_id, frozenset()):
                holders = self._fp_entities[fp]
                holders.discard(entity_id)
                if not holders:
                    del self._fp_entities[fp]
            del self._entities[entity_id]

    # --- queries ------------------------------------------------------------

    def entity(self, entity_id: str) -> EntityRecord:
        return self._entities[entity_id]

    def entities(self) -> list[EntityRecord]:
        return list(self._entities.values())

    def entities_in(self, file: str) -> list[EntityRecord]:
        """Entities of one indexed file, in source order."""
        return [self._entities[e] for e in self._file_entities.get(file, [])]

    def fingerprints_of(self, entity_id: str) -> frozenset[str]:
        """Fingerprints of the lines attributed to ``entity_id`` (may be empty)."""
        return self._entity_fps.get(entity_id, frozenset())

    def entities_with(self, fingerprint: str) -> set[str]:
        """Ids of entities that contain a line with ``fingerprint``."""
        return set(self._fp_entities.get(fingerprint, ()))

    def __len__(self) -> int:
        return len(self._entities)


def _innermost_owners(records: list[EntityRecord], line_count: int) -> dict[int, str]:
    """Map each 1-based line number to the id of the innermost entity covering it.

    Entities nest without partial overlap, so painting larger ranges first and smaller
    ranges over them leaves each line owned by its innermost entity.
    """
    owners: dict[int, str] = {}
    for record in sorted(records, key=lambda r: r.end_line - r.start_line, reverse=True):
        for line_no in range(record.start_line, min(record.end_line, line_count) + 1):
            owners[line_no] = record.id
    return owners
