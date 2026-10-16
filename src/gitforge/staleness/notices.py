"""Render staleness notices as text for injection into an agent's next model call."""

from gitforge.entities.versions import VersionStore
from gitforge.events.models import StalenessKind
from gitforge.staleness.engine import Notice
from gitforge.workspace.diff import entity_diff

OPEN_TAG = "<gitforge-notice>"
CLOSE_TAG = "</gitforge-notice>"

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
            f"{number}. `{notice.entity_id}` has been claimed by agent {notice.cause_agent_id}, "
            "who is about to change it. Avoid depending on its current behavior, or keep your "
            "use of it easy to adapt."
        )
    if notice.kind is StalenessKind.CONFIRMED:
        where, label = "was changed on the target branch", "target branch"
    else:
        where = f"is being changed by agent {notice.cause_agent_id} (not merged yet)"
        label = f"agent {notice.cause_agent_id}"

    title = f"{number}. `{notice.entity_id}` {where}"
    if notice.new_version is None:
        return f"{title}; it was deleted."

    old_text, new_text = versions.get(notice.seen_version), versions.get(notice.new_version)
    if old_text is None or new_text is None:
        return f"{title}. (Diff unavailable.)"
    diff = entity_diff(notice.entity_id, old_text, new_text, "you saw", label)
    return f"{title}:\n```diff\n{diff}```"
