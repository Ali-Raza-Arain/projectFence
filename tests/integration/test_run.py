"""T1.5: the program runner (real programs, temporary folders)."""

import os
import subprocess
import sys
import time
from pathlib import Path

import pytest

from projectfence.errors import Category, ProjectFenceError
from projectfence.system.run import run

HOSTILE_NAMES = [
    "with space.txt",
    "new\nline.txt",
    "semi;colon.txt",
    "$(touch PWNED_dollar).txt",
    "`touch PWNED_tick`.txt",
    "-leading-dash.txt",
    "a|pipe.txt",
    "star*.txt",
    "quote'\".txt",
]


def _running(marker: str) -> bool:
    """True if any process's command line contains ``marker``."""
    needle = marker.encode()
    for entry in Path("/proc").iterdir():
        if entry.name.isdigit():
            try:
                if needle in (entry / "cmdline").read_bytes():
                    return True
            except OSError:
                continue
    return False


def test_arguments_reach_the_program_verbatim(tmp_path: Path) -> None:
    # Covers: NFR-SEC-004, TH-16
    result = run(["printf", "%s\\0", *HOSTILE_NAMES], timeout=10, cwd=tmp_path, check=True)
    assert result.stdout.split(b"\0")[:-1] == [name.encode() for name in HOSTILE_NAMES]
    assert not [p for p in tmp_path.iterdir() if p.name.startswith("PWNED")]


@pytest.mark.parametrize("bad", ["ls -l", b"ls", [], ["ls", 3]])
def test_only_a_list_of_strings_is_accepted(bad: object) -> None:
    # Covers: NFR-SEC-004 (never a command string)
    with pytest.raises(TypeError):
        run(bad, timeout=5)  # type: ignore[arg-type]


@pytest.mark.parametrize("timeout", [0, -1])
def test_a_timeout_is_required_and_positive(timeout: float) -> None:
    # Covers: NFR-SEC-004
    with pytest.raises(ValueError, match="timeout"):
        run(["true"], timeout=timeout)


def test_the_environment_starts_minimal(monkeypatch: pytest.MonkeyPatch) -> None:
    # Covers: NFR-SEC-004; golden rule 6 (the caller's environment can hold secrets)
    monkeypatch.setenv("PF_TEST_SECRET", "sk-ant-FAKE-FOR-TESTS")
    names = {
        line.split(b"=", 1)[0]
        for line in run(["env"], timeout=10, env={"EXTRA": "1"}).stdout.splitlines()
    }
    assert b"PF_TEST_SECRET" not in names
    assert {b"PATH", b"LANG", b"LC_ALL", b"EXTRA"} <= names


def test_a_missing_program_is_an_environment_error() -> None:
    # Covers: NFR-USE-001
    with pytest.raises(ProjectFenceError) as raised:
        run(["projectfence-no-such-program"], timeout=5)
    assert raised.value.category is Category.ENVIRONMENT
    assert "projectfence-no-such-program" in raised.value.message


def test_check_turns_a_failure_into_an_error_without_the_output() -> None:
    # Covers: NFR-USE-001
    assert run(["false"], timeout=5).returncode == 1
    with pytest.raises(ProjectFenceError, match="exit code 1") as raised:
        run(["sh", "-c", "echo sk-ant-FAKE-in-output >&2; exit 1"], timeout=5, check=True)
    assert "sk-ant" not in raised.value.message


def test_a_program_ended_by_a_signal_is_a_failure() -> None:
    # Covers: ARCHITECTURE § 9 (a crash is a failure)
    result = run(["sh", "-c", "kill -TERM $$"], timeout=5)
    assert result.returncode == -15
    with pytest.raises(ProjectFenceError, match="signal 15"):
        run(["sh", "-c", "kill -TERM $$"], timeout=5, check=True)


def test_stdin_is_empty_unless_given() -> None:
    # Covers: NFR-SEC-004
    assert run(["cat"], timeout=5).stdout == b""
    assert run(["cat"], timeout=5, input=b"hello").stdout == b"hello"


def test_a_timeout_kills_the_whole_process_group() -> None:
    # Covers: NFR-REL-005
    marker = "30.4242"
    script = f"import subprocess, time; subprocess.Popen(['sleep', '{marker}']); time.sleep(60)"
    started = time.monotonic()
    with pytest.raises(ProjectFenceError, match="did not finish"):
        run([sys.executable, "-c", script], timeout=1)
    assert time.monotonic() - started < 10, "a timeout must not wait for the program to end"
    assert not _running(f"sleep\0{marker}")


def test_leftovers_are_swept_when_the_program_ends() -> None:
    # Covers: NFR-REL-005
    marker = "30.4343"
    # The output goes elsewhere, so the program really ends while sleep is still running.
    run(["sh", "-c", f"sleep {marker} >/dev/null 2>&1 & exit 0"], timeout=10)
    assert not _running(f"sleep\0{marker}")


def test_an_interruption_kills_the_process_group(monkeypatch: pytest.MonkeyPatch) -> None:
    # Covers: NFR-REL-005 (Ctrl+C while a program runs)
    original = subprocess.Popen.communicate

    def interrupted(self: "subprocess.Popen[bytes]", *args: object, **kwargs: object) -> object:
        if kwargs.get("timeout") is not None:
            raise KeyboardInterrupt
        return original(self, *args, **kwargs)  # type: ignore[arg-type]

    monkeypatch.setattr(subprocess.Popen, "communicate", interrupted)
    marker = "30.4545"
    with pytest.raises(KeyboardInterrupt):
        run(["sh", "-c", f"sleep {marker}; true"], timeout=30)
    assert not _running(f"sleep\0{marker}")


def test_output_is_bytes_and_cwd_is_honored(tmp_path: Path) -> None:
    # Covers: NFR-SEC-004
    result = run(["pwd"], timeout=5, cwd=tmp_path)
    assert isinstance(result.stdout, bytes)
    assert os.fsdecode(result.stdout.strip()) == str(tmp_path)


def test_a_relative_program_path_is_refused(tmp_path: Path) -> None:
    # Covers: NFR-SEC-004 (a relative path is resolved here but run from cwd)
    with pytest.raises(ValueError, match="absolute"):
        run(["./tool"], timeout=5, cwd=tmp_path)
    assert run(["/usr/bin/true"], timeout=5).ok
