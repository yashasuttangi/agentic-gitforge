"""Draw the GitForge app icon (desktop/app-icon.png): two branches merging into one.

Regenerate the platform icons after changing it: cd desktop && npx tauri icon app-icon.png
"""

from pathlib import Path

from PIL import Image, ImageDraw

SIZE = 1024
SCALE = 4  # draw large, then downsample for smooth edges
BACKGROUND = (47, 91, 211)  # --agent blue from the dashboard
INK = (255, 255, 255)
ACCENT = (240, 169, 46)  # amber: the coordinated change


def draw() -> Image.Image:
    s = SIZE * SCALE
    image = Image.new("RGBA", (s, s), (0, 0, 0, 0))
    d = ImageDraw.Draw(image)
    d.rounded_rectangle((0.06 * s, 0.06 * s, 0.94 * s, 0.94 * s), radius=0.2 * s, fill=BACKGROUND)
    w = int(0.055 * s)
    main_x, side_x = 0.36 * s, 0.64 * s
    top, fork, merge, bottom = 0.22 * s, 0.38 * s, 0.62 * s, 0.78 * s
    d.line((main_x, top, main_x, bottom), fill=INK, width=w)  # main branch
    d.line((main_x, fork, side_x, 0.5 * s), fill=INK, width=w)  # branch off...
    d.line((side_x, 0.5 * s, main_x, merge), fill=INK, width=w)  # ...and merge back
    r = 0.075 * s
    for x, y, color in ((main_x, top, INK), (side_x, 0.5 * s, ACCENT), (main_x, bottom, INK)):
        d.ellipse((x - r, y - r, x + r, y + r), fill=color, outline=INK, width=int(0.025 * s))
    return image.resize((SIZE, SIZE), Image.Resampling.LANCZOS)


if __name__ == "__main__":
    path = Path(__file__).parents[1] / "desktop" / "app-icon.png"
    draw().save(path)
    print(f"Wrote {path}")
