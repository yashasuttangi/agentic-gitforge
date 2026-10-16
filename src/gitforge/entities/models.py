"""Entity value types shared across the engine."""

from dataclasses import dataclass
from enum import StrEnum


class EntityKind(StrEnum):
    FUNCTION = "function"
    METHOD = "method"
    CLASS = "class"


@dataclass(frozen=True)
class Entity:
    """Identity + version of a code entity. This is what context sets, claims and changes hold."""

    id: str  # "file::qualname", e.g. "shop/pricing.py::calculate_price"
    version: str  # content hash of the normalized source


@dataclass(frozen=True)
class EntityRecord:
    """A parsed entity with its location in the file.

    Byte offsets are half-open ``[start_byte, end_byte)``; lines are 1-based and inclusive.
    """

    file: str  # repo-relative POSIX path
    qualname: str  # e.g. "Cart.add_item"
    kind: EntityKind
    start_byte: int
    end_byte: int
    start_line: int
    end_line: int
    version: str

    @property
    def id(self) -> str:
        return make_entity_id(self.file, self.qualname)

    @property
    def ref(self) -> Entity:
        return Entity(id=self.id, version=self.version)


def make_entity_id(file: str, qualname: str) -> str:
    return f"{file}::{qualname}"


def split_entity_id(entity_id: str) -> tuple[str, str]:
    """``"shop/cart.py::Cart.add_item"`` -> ``("shop/cart.py", "Cart.add_item")``."""
    file, sep, qualname = entity_id.partition("::")
    if not sep or not file or not qualname:
        raise ValueError(f"not an entity id: {entity_id!r}")
    return file, qualname
