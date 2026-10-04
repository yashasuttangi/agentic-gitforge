"""Prompt text -> entities whose source appears in it.

An entity counts as *seen* when enough of its fingerprinted lines occur in the prompt:

    hits >= min(min_hits, total)   and   hits / total >= min_coverage

where ``total`` is the number of distinct fingerprinted lines attributed to the entity.
See docs/decisions/0004-line-matching-rules.md for the reasoning behind the defaults.
"""

from dataclasses import dataclass
from typing import Protocol

from gitforge.entities.models import Entity, EntityRecord
from gitforge.perception.fingerprint import fingerprints
from gitforge.perception.index import FingerprintIndex

DEFAULT_MIN_HITS = 2
DEFAULT_MIN_COVERAGE = 0.5


class Matcher(Protocol):
    def entities_in(self, prompt_text: str) -> set[Entity]: ...


@dataclass(frozen=True)
class EntityMatch:
    entity: EntityRecord
    hits: int  # distinct entity lines found in the prompt
    total: int  # distinct fingerprinted lines in the entity

    @property
    def coverage(self) -> float:
        return self.hits / self.total if self.total else 0.0


class LineMatcher:
    """Matches prompts against a :class:`FingerprintIndex` line by line."""

    def __init__(
        self,
        index: FingerprintIndex,
        min_hits: int = DEFAULT_MIN_HITS,
        min_coverage: float = DEFAULT_MIN_COVERAGE,
    ) -> None:
        self.index = index
        self.min_hits = min_hits
        self.min_coverage = min_coverage

    def match(self, prompt_text: str) -> list[EntityMatch]:
        """Entities seen in ``prompt_text``, sorted by entity id."""
        prompt_fps = fingerprints(
            prompt_text.splitlines(), self.index.min_line_length, strip_numbers=True
        )
        hits: dict[str, int] = {}
        for fp in prompt_fps:
            for entity_id in self.index.entities_with(fp):
                hits[entity_id] = hits.get(entity_id, 0) + 1

        matches = []
        for entity_id, count in hits.items():
            total = len(self.index.fingerprints_of(entity_id))
            if count >= min(self.min_hits, total) and count / total >= self.min_coverage:
                matches.append(EntityMatch(self.index.entity(entity_id), count, total))
        return sorted(matches, key=lambda m: m.entity.id)

    def entities_in(self, prompt_text: str) -> set[Entity]:
        return {m.entity.ref for m in self.match(prompt_text)}
