"""Entry point of the frozen engine binary (the desktop app's sidecar)."""

from gitforge.cli import app

if __name__ == "__main__":
    app(prog_name="gitforge")
