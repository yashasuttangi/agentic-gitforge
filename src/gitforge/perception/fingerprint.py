"""Line normalization and hashing.

A line's fingerprint is a short hash of its normalized text. Normalization makes
matching robust to indentation and spacing changes, and to line-number prefixes
that agent tools add when they show files (e.g. ``cat -n`` output).

Winnowing (sub-line fingerprints) may replace this later; see DEVELOPMENT.md §13.
"""

import hashlib
import re
from collections.abc import Iterable

DEFAULT_MIN_LINE_LENGTH = 12
"""Normalized lines shorter than this are too common to identify code (``else:``, ``pass``)."""

_WHITESPACE = re.compile(r"\s+")

# A line-number prefix as printed by common viewers:
#   "    12\tcode"  (cat -n),  "12→code"  (arrow style),  "12 | code"  (gutter style).
_LINE_NUMBER_PREFIX = re.compile(r"^\s*\d+(?:\t|→| ?\| ?)")


def normalize_line(line: str) -> str:
    """Strip surrounding whitespace and collapse internal runs of whitespace."""
    return _WHITESPACE.sub(" ", line.strip())


def strip_line_number(line: str) -> str:
    """Remove a leading line-number prefix if present."""
    return _LINE_NUMBER_PREFIX.sub("", line, count=1)


def hash_text(text: str) -> str:
    """Short, stable content hash (16 hex chars)."""
    return hashlib.blake2b(text.encode("utf-8"), digest_size=8).hexdigest()


def line_fingerprint(line: str, min_length: int = DEFAULT_MIN_LINE_LENGTH) -> str | None:
    """Fingerprint of one line, or ``None`` if the line is trivial."""
    normalized = normalize_line(line)
    if len(normalized) < min_length:
        return None
    return hash_text(normalized)


def fingerprints(
    lines: Iterable[str],
    min_length: int = DEFAULT_MIN_LINE_LENGTH,
    strip_numbers: bool = False,
) -> set[str]:
    """Distinct fingerprints of all non-trivial lines.

    Set ``strip_numbers`` for prompt text, where code may carry line-number prefixes.
    """
    result: set[str] = set()
    for line in lines:
        if strip_numbers:
            line = strip_line_number(line)
        fp = line_fingerprint(line, min_length)
        if fp is not None:
            result.add(fp)
    return result


def content_version(source: str) -> str:
    """Version hash of a block of code: insensitive to whitespace-only changes."""
    normalized = (normalize_line(line) for line in source.splitlines())
    return hash_text("\n".join(line for line in normalized if line))
