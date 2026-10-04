from pathlib import Path

from gitforge.entities.models import EntityKind
from gitforge.entities.parser import iter_python_files, parse_file, parse_source

SOURCE = b'''\
import functools


def top(x):
    def helper(y):
        return y * 2
    return helper(x)


@functools.cache
def cached(n):
    return n


class Outer:
    """Docstring."""

    limit = 10

    def method(self):
        return self.limit

    @staticmethod
    def static():
        return 1

    class Inner:
        def deep(self):
            pass


async def fetch():
    return None
'''


def test_parse_source_ids_and_kinds() -> None:
    records = parse_source(SOURCE, "pkg/mod.py")
    assert [(r.qualname, r.kind) for r in records] == [
        ("top", EntityKind.FUNCTION),
        ("cached", EntityKind.FUNCTION),
        ("Outer", EntityKind.CLASS),
        ("Outer.method", EntityKind.METHOD),
        ("Outer.static", EntityKind.METHOD),
        ("Outer.Inner", EntityKind.CLASS),
        ("Outer.Inner.deep", EntityKind.METHOD),
        ("fetch", EntityKind.FUNCTION),
    ]
    assert records[0].id == "pkg/mod.py::top"


def test_nested_functions_are_part_of_their_parent() -> None:
    records = parse_source(SOURCE, "m.py")
    assert "top.helper" not in {r.qualname for r in records}


def test_byte_and_line_ranges() -> None:
    records = {r.qualname: r for r in parse_source(SOURCE, "m.py")}
    cached = records["cached"]
    assert SOURCE[cached.start_byte : cached.end_byte].startswith(b"@functools.cache")
    assert (cached.start_line, cached.end_line) == (10, 12)
    method = records["Outer.method"]
    assert SOURCE[method.start_byte : method.end_byte] == (
        b"def method(self):\n        return self.limit"
    )


def test_versions_change_with_content_only() -> None:
    before = {r.qualname: r.version for r in parse_source(SOURCE, "m.py")}
    edited = SOURCE.replace(b"return self.limit", b"return self.limit + 1")
    after = {r.qualname: r.version for r in parse_source(edited, "m.py")}
    assert before["Outer.method"] != after["Outer.method"]
    assert before["Outer"] != after["Outer"]  # a class's source includes its methods
    assert before["top"] == after["top"]


def test_parse_sample_repo(sample_repo: Path) -> None:
    files = [p.relative_to(sample_repo).as_posix() for p in iter_python_files(sample_repo)]
    assert "shop/pricing.py" in files
    ids = {r.id for r in parse_file(sample_repo / "shop/cart.py", sample_repo)}
    assert {"shop/cart.py::Cart", "shop/cart.py::Cart.add_item", "shop/cart.py::CartItem"} <= ids


def test_iter_python_files_skips_ignored_dirs(tmp_path: Path) -> None:
    (tmp_path / ".venv" / "lib").mkdir(parents=True)
    (tmp_path / ".venv" / "lib" / "x.py").write_text("def x(): pass\n")
    (tmp_path / "app.py").write_text("def app(): pass\n")
    assert [p.name for p in iter_python_files(tmp_path)] == ["app.py"]
