from gitforge.perception.fingerprint import (
    content_version,
    fingerprints,
    line_fingerprint,
    normalize_line,
    strip_line_number,
)


def test_normalize_line_collapses_whitespace() -> None:
    assert normalize_line("    return  a +\tb   ") == "return a + b"


def test_strip_line_number_formats() -> None:
    assert strip_line_number("    12\treturn x") == "return x"
    assert strip_line_number("12→return x") == "return x"
    assert strip_line_number("12 | return x") == "return x"
    assert strip_line_number("return 12") == "return 12"
    assert strip_line_number("x = 1") == "x = 1"


def test_trivial_lines_have_no_fingerprint() -> None:
    assert line_fingerprint("    else:") is None
    assert line_fingerprint("") is None
    assert line_fingerprint("    return round_money(amount)") is not None


def test_fingerprint_ignores_indentation() -> None:
    assert line_fingerprint("        total = a + b + c") == line_fingerprint("total = a + b + c")


def test_fingerprints_strip_numbers_only_when_asked() -> None:
    lines = ["     3\tsubtotal = self.subtotal()"]
    assert fingerprints(lines, strip_numbers=True) == fingerprints(["subtotal = self.subtotal()"])
    assert fingerprints(lines) != fingerprints(["subtotal = self.subtotal()"])


def test_content_version_ignores_whitespace_but_not_content() -> None:
    base = "def f(x):\n    return x + 1\n"
    assert content_version(base) == content_version("def f(x):\n\n        return   x + 1")
    assert content_version(base) != content_version("def f(x):\n    return x + 2\n")
