from gitforge.entities.parser import parse_source
from gitforge.entities.versions import VersionStore
from gitforge.events.models import StalenessKind
from gitforge.staleness.engine import Notice
from gitforge.staleness.notices import CLOSE_TAG, OPEN_TAG, render_notices

OLD = b"def price(x):\n    return x * 2\n"
NEW = b"def price(x):\n    return x * 3\n"


def _versions() -> tuple[VersionStore, str, str]:
    store = VersionStore()
    old, new = parse_source(OLD, "m.py"), parse_source(NEW, "m.py")
    store.add(old, OLD)
    store.add(new, NEW)
    return store, old[0].version, new[0].version


def test_pending_notice_with_diff() -> None:
    store, old, new = _versions()
    notice = Notice(StalenessKind.PENDING, "A", "m.py::price", old, new, "B")
    text = render_notices([notice], store)
    assert text.startswith(OPEN_TAG) and text.endswith(CLOSE_TAG)
    assert "being changed by agent B (not merged yet)" in text
    assert "-    return x * 2" in text and "+    return x * 3" in text


def test_confirmed_deleted_and_unknown_versions() -> None:
    store, old, _ = _versions()
    notices = [
        Notice(StalenessKind.CONFIRMED, "A", "m.py::price", old, None, None),
        Notice(StalenessKind.CONFIRMED, "A", "m.py::other", "unknown", "unknown2", None),
    ]
    text = render_notices(notices, store)
    assert "1. `m.py::price` was changed on the target branch; it was deleted." in text
    assert "2. `m.py::other` was changed on the target branch. (Diff unavailable.)" in text


def test_notice_titles_round_trip() -> None:
    from gitforge.staleness.notices import notice_titles, parse_notice_titles

    store, old, new = _versions()
    notices = [
        Notice(StalenessKind.PREDICTED, "A", "m.py::price", old, None, "B"),
        Notice(StalenessKind.PENDING, "A", "m.py::price", old, new, "B"),
        Notice(StalenessKind.CONFIRMED, "A", "m.py::price", old, new, None),
    ]
    text = "Please continue.\n\n" + render_notices(notices, store)
    titles = notice_titles(text)
    assert [t.split()[0] for t in titles] == ["1.", "2.", "3."]
    assert parse_notice_titles("\n".join(titles)) == [
        (StalenessKind.PREDICTED, "m.py::price"),
        (StalenessKind.PENDING, "m.py::price"),
        (StalenessKind.CONFIRMED, "m.py::price"),
    ]
    assert notice_titles("1. `m.py::price` was changed on the target branch") == []  # no block
