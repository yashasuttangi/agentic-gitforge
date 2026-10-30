"""Record the README GIF: run `gitforge demo` and capture the dashboard with Playwright.

    uv run python scripts/record_demo.py            # writes docs/assets/demo.gif + dashboard.png

Needs the dev dependencies and a browser: `uv run playwright install chromium`.
"""

import argparse
import os
import subprocess
import sys
import tempfile
import threading
import time
from io import BytesIO
from pathlib import Path

from PIL import Image
from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parents[1]
ASSETS = ROOT / "docs" / "assets"
VIEWPORT = {"width": 1280, "height": 760}
FINISHED = "Replay any time"  # printed by `gitforge demo` once the run is over
MAX_RECORDING_S = 120


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--interval", type=float, default=0.5, help="seconds between frames")
    parser.add_argument("--width", type=int, default=960, help="GIF width in pixels")
    parser.add_argument("--dashboard-port", type=int, default=8890)
    parser.add_argument("--proxy-port", type=int, default=8889)
    args = parser.parse_args()

    with tempfile.TemporaryDirectory() as tmp:
        demo = subprocess.Popen(
            [sys.executable, "-m", "gitforge.cli", "demo", "--dir", str(Path(tmp) / "demo"),
             "--no-open", "--port", str(args.proxy_port),
             "--dashboard-port", str(args.dashboard_port)],
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
            env={**os.environ, "PYTHONUNBUFFERED": "1"},  # see progress lines as they happen
        )  # fmt: skip
        finished = threading.Event()
        threading.Thread(target=_watch, args=(demo, finished), daemon=True).start()
        try:
            frames = _capture(f"http://127.0.0.1:{args.dashboard_port}", finished, args.interval)
        finally:
            demo.terminate()
            demo.wait(10)

    ASSETS.mkdir(parents=True, exist_ok=True)
    frames[-1].save(ASSETS / "dashboard.png")
    _save_gif(frames, ASSETS / "demo.gif", args.width, args.interval)
    print(f"{len(frames)} frames -> {ASSETS / 'demo.gif'}, {ASSETS / 'dashboard.png'}")
    return 0


def _watch(demo: subprocess.Popen[str], finished: threading.Event) -> None:
    assert demo.stdout is not None
    for line in demo.stdout:
        print(line, end="")
        if FINISHED in line:
            finished.set()
    finished.set()


def _capture(url: str, finished: threading.Event, interval: float) -> list[Image.Image]:
    frames: list[Image.Image] = []
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        page = browser.new_page(viewport=VIEWPORT, device_scale_factor=1)
        deadline = time.monotonic() + 30
        while True:  # the dashboard comes up a moment after the demo starts
            try:
                page.goto(url)
                break
            except Exception:
                if time.monotonic() > deadline:
                    raise
                time.sleep(0.3)
        page.wait_for_selector("#status.live")
        tail = 0
        stop_at = time.monotonic() + MAX_RECORDING_S
        while tail < 6 and time.monotonic() < stop_at:  # a few frames after the run ends
            time.sleep(interval)
            frames.append(Image.open(BytesIO(page.screenshot())).convert("RGB"))
            if finished.is_set():
                tail += 1
        browser.close()
    return frames


def _save_gif(frames: list[Image.Image], path: Path, width: int, interval: float) -> None:
    height = round(frames[0].height * width / frames[0].width)
    small = [f.resize((width, height), Image.Resampling.LANCZOS) for f in frames]
    # One palette for all frames, built from every frame, so mid-run colors (amber) survive.
    montage = Image.new("RGB", (width, height * len(small)))
    for i, frame in enumerate(small):
        montage.paste(frame, (0, i * height))
    palette = montage.quantize(colors=192, method=Image.Quantize.MEDIANCUT)
    paletted = [f.quantize(palette=palette, dither=Image.Dither.NONE) for f in small]
    durations = [int(interval * 1000)] * len(paletted)
    durations[-1] = 4000  # hold the final state
    paletted[0].save(
        path, save_all=True, append_images=paletted[1:], duration=durations, loop=0, optimize=True
    )


if __name__ == "__main__":
    sys.exit(main())
