"""Visual diff of two screenshots: SSIM score, changed area, and a highlighted diff image.

Needs the optional ``ui`` extra (scikit-image, Pillow): ``uv sync --extra ui``.
"""

from dataclasses import dataclass
from pathlib import Path

CHANGE_THRESHOLD = 0.1
"""A pixel counts as changed when its local dissimilarity (1 - SSIM) exceeds this."""
HIGHLIGHT = (208, 59, 59)  # red, blended over changed pixels


class VisualDiffUnavailable(RuntimeError):
    pass


@dataclass(frozen=True)
class VisualDiff:
    ssim: float  # 1.0: identical
    changed: float  # fraction of pixels that changed (0..1)
    size_changed: bool  # the pages have different dimensions

    @property
    def identical(self) -> bool:
        return self.changed == 0.0 and not self.size_changed


def visual_diff(before: Path, after: Path, diff_out: Path) -> VisualDiff:
    """Compare two PNGs; write ``after`` with changed regions highlighted to ``diff_out``."""
    try:
        import numpy as np
        from PIL import Image
        from skimage.metrics import structural_similarity
    except ImportError as exc:
        raise VisualDiffUnavailable("visual diffs need the ui extra: uv sync --extra ui") from exc

    with Image.open(before) as b, Image.open(after) as a:
        old, new = b.convert("RGB"), a.convert("RGB")
    size_changed = old.size != new.size
    width, height = max(old.width, new.width), max(old.height, new.height)
    canvas_old, canvas_new = (Image.new("RGB", (width, height), "white") for _ in range(2))
    canvas_old.paste(old)
    canvas_new.paste(new)

    gray_old = np.asarray(canvas_old.convert("L"), dtype=np.float64)
    gray_new = np.asarray(canvas_new.convert("L"), dtype=np.float64)
    score, ssim_map = structural_similarity(  # type: ignore[no-untyped-call]
        gray_old, gray_new, data_range=255.0, full=True
    )
    changed_mask = (1.0 - ssim_map) > CHANGE_THRESHOLD

    highlighted = np.asarray(canvas_new, dtype=np.float64).copy()
    highlighted[changed_mask] = 0.4 * highlighted[changed_mask] + 0.6 * np.array(HIGHLIGHT)
    diff_out.parent.mkdir(parents=True, exist_ok=True)
    Image.fromarray(highlighted.astype(np.uint8)).save(diff_out, optimize=True)
    return VisualDiff(round(float(score), 4), round(float(changed_mask.mean()), 4), size_changed)
