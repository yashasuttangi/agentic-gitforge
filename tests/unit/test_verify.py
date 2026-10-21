import sys
from pathlib import Path

from gitforge.verify.tests import CommandVerifier, tail


def py(code: str) -> list[str]:
    return [sys.executable, "-c", code]


def test_pass_and_fail(tmp_path: Path) -> None:
    passed = CommandVerifier(py("print('ok')")).verify(str(tmp_path))
    assert (passed.passed, passed.returncode, passed.output) == (True, 0, "ok")
    failed = CommandVerifier(py("import sys; print('boom'); sys.exit(3)")).verify(str(tmp_path))
    assert (failed.passed, failed.returncode, failed.output) == (False, 3, "boom")


def test_timeout_and_missing_command(tmp_path: Path) -> None:
    slow = CommandVerifier(py("import time; time.sleep(5)"), timeout_s=0.3).verify(str(tmp_path))
    assert not slow.passed and slow.returncode is None and "timed out" in slow.output
    missing = CommandVerifier(["definitely-not-a-command"]).verify(str(tmp_path))
    assert not missing.passed and "could not run" in missing.output


def test_tail_keeps_last_lines() -> None:
    assert tail("\n".join(str(i) for i in range(100)), lines=3) == "97\n98\n99"
