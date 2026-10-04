"""Extract entities (functions, methods, classes) from Python source with tree-sitter.

Granularity (see docs/decisions/0003-entity-granularity.md):
- top-level functions and classes, and methods / nested classes inside classes, are entities;
- functions nested inside functions are part of their enclosing entity;
- a decorated definition's range includes its decorators.
"""

from collections.abc import Iterator
from functools import cache
from pathlib import Path

import tree_sitter_python
from tree_sitter import Language, Node, Parser

from gitforge.entities.models import EntityKind, EntityRecord
from gitforge.perception.fingerprint import content_version

# Directories never scanned for source files.
IGNORED_DIRS = frozenset(
    {".git", ".gitforge", ".venv", "venv", "node_modules", "__pycache__", ".mypy_cache", ".tox"}
)


@cache
def _parser() -> Parser:
    return Parser(Language(tree_sitter_python.language()))


def parse_source(source: bytes, file: str) -> list[EntityRecord]:
    """Entities in ``source``, in source order. ``file`` is the repo-relative path used in ids."""
    tree = _parser().parse(source)
    return list(_walk_block(tree.root_node, source, file, prefix="", in_class=False))


def parse_file(path: Path, root: Path) -> list[EntityRecord]:
    """Entities in the file at ``path``, with ids relative to ``root``."""
    return parse_source(path.read_bytes(), path.relative_to(root).as_posix())


def iter_python_files(root: Path) -> Iterator[Path]:
    """All ``.py`` files under ``root``, skipping ignored directories, in sorted order."""
    for path in sorted(root.rglob("*.py")):
        relative_parts = path.relative_to(root).parts
        if not IGNORED_DIRS.intersection(relative_parts[:-1]):
            yield path


def _walk_block(
    node: Node, source: bytes, file: str, prefix: str, in_class: bool
) -> Iterator[EntityRecord]:
    """Yield entities defined directly in ``node``'s body, recursing into classes."""
    for child in node.named_children:
        outer = child  # node whose range is reported (includes decorators)
        definition = child
        if child.type == "decorated_definition":
            inner = child.child_by_field_name("definition")
            if inner is None:
                continue
            definition = inner
        if definition.type not in ("function_definition", "class_definition"):
            continue

        name_node = definition.child_by_field_name("name")
        if name_node is None or name_node.text is None:
            continue
        qualname = prefix + name_node.text.decode("utf-8")

        if definition.type == "class_definition":
            kind = EntityKind.CLASS
        else:
            kind = EntityKind.METHOD if in_class else EntityKind.FUNCTION

        yield _record(outer, source, file, qualname, kind)

        if kind is EntityKind.CLASS:
            body = definition.child_by_field_name("body")
            if body is not None:
                yield from _walk_block(body, source, file, prefix=qualname + ".", in_class=True)


def _record(node: Node, source: bytes, file: str, qualname: str, kind: EntityKind) -> EntityRecord:
    text = source[node.start_byte : node.end_byte].decode("utf-8", errors="replace")
    return EntityRecord(
        file=file,
        qualname=qualname,
        kind=kind,
        start_byte=node.start_byte,
        end_byte=node.end_byte,
        start_line=node.start_point.row + 1,
        end_line=node.end_point.row + 1,
        version=content_version(text),
    )
