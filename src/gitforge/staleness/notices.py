"""Render staleness notices as text for injection into an agent's next model call."""

import re

from gitforge.entities.versions import VersionStore
from gitforge.events.models import StalenessKind
from gitforge.staleness.engine import Notice
from gitforge.workspace.diff import entity_diff

OPEN_TAG = "<gitforge-notice>"
CLOSE_TAG = "</gitforge-notice>"

_PHRASES = {
    StalenessKind.PREDICTED: "has been claimed by agent",
    StalenessKind.PENDING: "is being changed by agent",
    StalenessKind.CONFIRMED: "was changed on the target branch",
}
_BLOCK = re.compile(re.escape(OPEN_TAG) + r"(.*?)" + re.escape(CLOSE_TAG), re.DOTALL)
_TITLE = re.compile(
    r"^\d+\. `(?P<entity>[^`]+)` (?P<phrase>" + "|".join(_PHRASES.values()) + r").*$",
    re.MULTILINE,
)

_HEADER = (
    "GitForge: code you have seen is being changed outside your workspace. "
    "Check whether your work still holds before relying on it."
)


def render_notices(notices: list[Notice], versions: VersionStore) -> str:
    """One notice block covering ``notices``, with an entity-level diff for each."""
    sections = [_render_one(i, n, versions) for i, n in enumerate(notices, start=1)]
    return "\n\n".join([OPEN_TAG, _HEADER, *sections, CLOSE_TAG])


def _render_one(number: int, notice: Notice, versions: VersionStore) -> str:
    if notice.kind is StalenessKind.PREDICTED:
        return (
            f"{number}. `{notice.entity_id}` {_PHRASES[StalenessKind.PREDICTED]} "
            f"{notice.cause_agent_id}, "
            "who is about to change it. Avoid depending on its current behavior, or keep your "
            "use of it easy to adapt."
        )
    if notice.kind is StalenessKind.CONFIRMED:
        where, label = _PHRASES[StalenessKind.CONFIRMED], "target branch"
    else:
        where = f"{_PHRASES[StalenessKind.PENDING]} {notice.cause_agent_id} (not merged yet)"
        label = f"agent {notice.cause_agent_id}"

    title = f"{number}. `{notice.entity_id}` {where}"
    if notice.new_version is None:
        return f"{title}; it was deleted."

    old_text, new_text = versions.get(notice.seen_version), versions.get(notice.new_version)
    if old_text is None or new_text is None:
        return f"{title}. (Diff unavailable.)"
    diff = entity_diff(notice.entity_id, old_text, new_text, "you saw", label)
    return f"{title}:\n```diff\n{diff}```"


def notice_titles(text: str) -> list[str]:
    """The first line of every notice inside ``<gitforge-notice>`` blocks in ``text``."""
    return [m.group(0) for block in _BLOCK.findall(text) for m in _TITLE.finditer(block)]


def parse_notice_titles(text: str) -> list[tuple[StalenessKind, str]]:
    """``(kind, entity id)`` of every notice title in ``text`` (blocks or echoed titles)."""
    kinds = {phrase: kind for kind, phrase in _PHRASES.items()}
    return [(kinds[m["phrase"]], m["entity"]) for m in _TITLE.finditer(text)]
