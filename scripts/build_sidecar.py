"""Build the engine as one binary for the desktop app: desktop/src-tauri/binaries/gitforge-<target>.

Usage: uv run python scripts/build_sidecar.py [--target <rust target triple>]

Tauri finds sidecars by target triple (``rustc -vV`` "host"). The optional eval and ui extras
(matplotlib, scikit-image, Playwright) are left out to keep the binary small; screenshot
verification and evaluation plots need a source install (``uv sync --extra ui``).
"""

import argparse
import os
import shutil
import subprocess
import sys
from pathlib import Path

import PyInstaller.__main__

ROOT = Path(__file__).resolve().parents[1]
BINARIES = ROOT / "desktop" / "src-tauri" / "binaries"
EXCLUDED = ("matplotlib", "skimage", "scipy", "numpy", "PIL", "playwright", "pytest",
            "hypothesis", "mypy", "IPython", "tkinter")  # fmt: skip


def host_triple() -> str:
    output = subprocess.run(["rustc", "-vV"], capture_output=True, text=True, check=True).stdout
    host = next(line for line in output.splitlines() if line.startswith("host:"))
    return host.split(":", 1)[1].strip()


def build(target: str) -> Path:
    work = ROOT / "build" / "sidecar"
    sample = ROOT / "src" / "gitforge" / "demo" / "sample_repo"
    args = [
        str(ROOT / "scripts" / "sidecar_entry.py"),
        "--onefile", "--noconfirm", "--clean", "--name", "gitforge",
        "--distpath", str(work / "dist"), "--workpath", str(work / "work"),
        "--specpath", str(work),
        "--collect-submodules", "gitforge", "--collect-data", "gitforge",
        # The sample shop is data, .py files included (collect-data skips .py files).
        "--add-data", f"{sample}{os.pathsep}gitforge/demo/sample_repo",
        "--collect-all", "tree_sitter_python",
        "--collect-submodules", "uvicorn", "--collect-submodules", "websockets",
        *[arg for module in EXCLUDED for arg in ("--exclude-module", module)],
    ]  # fmt: skip
    PyInstaller.__main__.run(args)
    suffix = ".exe" if sys.platform == "win32" else ""
    BINARIES.mkdir(parents=True, exist_ok=True)
    binary = BINARIES / f"gitforge-{target}{suffix}"
    shutil.copy2(work / "dist" / f"gitforge{suffix}", binary)
    return binary


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--target", help="Rust target triple (default: this machine)")
    target = parser.parse_args().target or host_triple()
    binary = build(target)
    version = subprocess.run([str(binary), "--help"], capture_output=True, text=True, check=True)
    assert "Usage" in version.stdout, version.stdout
    print(f"Built {binary} ({binary.stat().st_size / 1e6:.0f} MB)")


if __name__ == "__main__":
    main()
