"""``run_attached``: the terminal stays attached, the environment stays empty (T4.1)."""

import os
import sys

import pytest

from projectfence.errors import ProjectFenceError
from projectfence.system.run import run_attached


def test_inherits_the_terminal_and_the_process_group(capfd: pytest.CaptureFixture[str]) -> None:
    # Covers: FR-SBX-009
    script = "import os; print(os.getpgrp()); raise SystemExit(3)"
    attached = run_attached([sys.executable, "-I", "-c", script])
    assert attached.wait() == 3
    assert capfd.readouterr().out.strip() == str(os.getpgrp())  # not captured, same group


def test_environment_is_not_inherited(
    capfd: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    # Covers: FR-SBX-008, NFR-SEC-004 (part)
    monkeypatch.setenv("PF_FAKE_SECRET", "nope")
    script = "import os; print(sorted(os.environ))"
    run_attached([sys.executable, "-I", "-c", script], env={"EXTRA": "1"}).wait()
    names = capfd.readouterr().out
    assert "PF_FAKE_SECRET" not in names
    assert "EXTRA" in names


def test_kill_is_safe_twice() -> None:
    # Covers: NFR-REL-001 (helper)
    attached = run_attached([sys.executable, "-I", "-c", "import time; time.sleep(30)"])
    attached.kill()
    attached.kill()
    assert attached.wait() < 0


def test_refuses_strings_and_missing_programs() -> None:
    # Covers: NFR-SEC-004 (part)
    with pytest.raises(TypeError):
        run_attached("podman start x")
    with pytest.raises(ProjectFenceError):
        run_attached(["pf-no-such-program-xyz"])


def test_ended_waits_no_longer_than_asked() -> None:
    # Covers: FR-NET-009 (helper)
    attached = run_attached([sys.executable, "-I", "-c", "import time; time.sleep(30)"])
    assert not attached.ended() and not attached.ended(0.05)
    attached.kill()
    assert attached.ended()
