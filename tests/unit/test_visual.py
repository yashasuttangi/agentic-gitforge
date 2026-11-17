"""Visual diffs of screenshots (SSIM, changed area, highlighted image)."""

from pathlib import Path

import pytest

pytest.importorskip("skimage")
from PIL import Image, ImageDraw

from gitforge.verify.visual import visual_diff


def page(path: Path, size: tuple[int, int] = (200, 120), box: bool = False) -> Path:
    image = Image.new("RGB", size, "white")
    draw = ImageDraw.Draw(image)
    draw.text((10, 10), "Total: $10.00", fill="black")
    if box:
        draw.rectangle((120, 60, 180, 100), fill=(200, 0, 0))
    image.save(path)
    return path


def test_identical_pages(tmp_path: Path) -> None:
    a, b = page(tmp_path / "a.png"), page(tmp_path / "b.png")
    result = visual_diff(a, b, tmp_path / "diff.png")
    assert (result.ssim, result.changed, result.identical) == (1.0, 0.0, True)
    assert (tmp_path / "diff.png").exists()


def test_changed_region_is_measured_and_highlighted(tmp_path: Path) -> None:
    result = visual_diff(page(tmp_path / "a.png"), page(tmp_path / "b.png", box=True),
                         tmp_path / "diff.png")  # fmt: skip
    assert result.ssim < 0.95 and 0.05 < result.changed < 0.3 and not result.size_changed
    with Image.open(tmp_path / "diff.png") as diff:
        assert diff.getpixel((5, 110)) == (255, 255, 255)  # unchanged area untouched


def test_pages_of_different_sizes(tmp_path: Path) -> None:
    result = visual_diff(page(tmp_path / "a.png"), page(tmp_path / "b.png", size=(200, 200)),
                         tmp_path / "diff.png")  # fmt: skip
    assert result.size_changed and not result.identical
