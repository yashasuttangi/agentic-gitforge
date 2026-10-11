"""Entity-level diffs for staleness notices."""

import difflib


def entity_diff(
    entity_id: str,
    old_text: str | None,
    new_text: str | None,
    old_label: str = "seen",
    new_label: str = "changed",
) -> str:
    """Unified diff of one entity's source. ``None`` text means the entity does not exist."""
    old_lines = (old_text or "").splitlines(keepends=True)
    new_lines = (new_text or "").splitlines(keepends=True)
    diff = difflib.unified_diff(
        old_lines,
        new_lines,
        fromfile=f"{entity_id} ({old_label})",
        tofile=f"{entity_id} ({new_label})",
    )
    return "".join(line if line.endswith("\n") else line + "\n" for line in diff)
