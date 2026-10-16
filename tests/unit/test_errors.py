"""T1.3: error categories, exit codes and the two-line error format."""

import io
import os
import signal
import stat
import sys
import types
from pathlib import Path

import pytest

import projectfence.cli as cli
import projectfence.cli.crash as crash
import projectfence.system.xdg as xdg
from projectfence.cli import main, one_line
from projectfence.errors import (
    Category,
    ExitCode,
    Interrupted,
    ProjectFenceError,
    signal_exit_code,
)


def _raise_in_dispatch(monkeypatch: pytest.MonkeyPatch, exc: BaseException) -> None:
    def dispatch(args: object) -> int:
        raise exc

    monkeypatch.setattr(cli, "_dispatch", dispatch)


def _assert_two_lines(err: str) -> tuple[str, str]:
    lines = err.split("\n")
    assert lines[-1] == "", "stderr must end with a newline"
    assert len(lines) == 3, f"expected exactly two lines, got: {err!r}"
    first, second = lines[0], lines[1]
    assert first.startswith("error: ") and len(first) > len("error: ")
    assert second.startswith("  fix: ") and len(second) > len("  fix: ")
    return first, second


def test_exit_code_values_match_cli_spec() -> None:
    # Covers: CLI_SPEC § 2
    assert {code.name: int(code) for code in ExitCode} == {
        "OK": 0, "INTERNAL": 1, "USAGE": 2, "POLICY": 3, "PROJECT": 4,
        "ENVIRONMENT": 5, "SANDBOX": 6, "REFUSED": 7, "CLEANUP": 8,
    }  # fmt: skip


def test_ok_prints_no_error(capsys: pytest.CaptureFixture[str]) -> None:
    # Covers: CLI_SPEC § 2 (0 OK)
    assert main(["--version"]) == ExitCode.OK
    assert capsys.readouterr().err == ""


@pytest.mark.parametrize(
    ("category", "code"),
    [
        (Category.USAGE, 2),
        (Category.POLICY, 3),
        (Category.PROJECT, 4),
        (Category.ENVIRONMENT, 5),
        (Category.SANDBOX, 6),
        (Category.REFUSED, 7),
        (Category.CLEANUP, 8),
    ],
)
def test_each_category_maps_to_its_code_with_two_lines(
    category: Category,
    code: int,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    # Covers: NFR-USE-001, CLI_SPEC § 2 (codes 2-8), architecture § 10
    _raise_in_dispatch(monkeypatch, ProjectFenceError("something happened", "do this", category))
    assert main([]) == code
    captured = capsys.readouterr()
    assert captured.out == ""
    assert _assert_two_lines(captured.err) == ("error: something happened", "  fix: do this")


def test_real_usage_error_uses_the_two_line_format(capsys: pytest.CaptureFixture[str]) -> None:
    # Covers: NFR-USE-001, CLI_SPEC § 2 (2 USAGE)
    assert main(["--no-such-option"]) == ExitCode.USAGE
    first, second = _assert_two_lines(capsys.readouterr().err)
    assert "--no-such-option" in first
    assert "projectfence --help" in second


def test_bare_command_is_a_usage_error(capsys: pytest.CaptureFixture[str]) -> None:
    # Covers: NFR-USE-001, CLI_SPEC § 2 (2 USAGE)
    assert main([]) == ExitCode.USAGE
    first, _ = _assert_two_lines(capsys.readouterr().err)
    assert first == "error: no command given"


@pytest.mark.parametrize(
    ("signum", "code"),
    [(signal.SIGHUP, 129), (signal.SIGINT, 130), (signal.SIGTERM, 143)],
)
def test_signals_end_with_128_plus_n(
    signum: int, code: int, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    # Covers: CLI_SPEC § 2 (128+n SIGNAL)
    assert signal_exit_code(signum) == code
    _raise_in_dispatch(monkeypatch, Interrupted(signum))
    assert main([]) == code
    first, _ = _assert_two_lines(capsys.readouterr().err)
    assert signal.Signals(signum).name in first


def test_ctrl_c_is_sigint(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    # Covers: CLI_SPEC § 2 (130 SIGINT)
    _raise_in_dispatch(monkeypatch, KeyboardInterrupt())
    assert main([]) == 130
    _assert_two_lines(capsys.readouterr().err)


def test_internal_error_goes_to_a_private_crash_log(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    # Covers: CLI_SPEC § 2 (1 INTERNAL), NFR-SEC-006, NFR-USE-001
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))
    canary = "sk-ant-FAKE-FOR-TESTS-0000"  # a fake key: must reach neither the terminal nor the log
    _raise_in_dispatch(monkeypatch, RuntimeError(f"boom with {canary}"))
    assert main([]) == ExitCode.INTERNAL
    first, second = _assert_two_lines(capsys.readouterr().err)
    assert canary not in first + second, "exception text must never reach the terminal"
    assert "bug" in first
    logs = list((tmp_path / "state" / "projectfence" / "crash").glob("*.log"))
    assert len(logs) == 1
    assert str(logs[0]) in second
    content = logs[0].read_text()
    assert "builtins.RuntimeError (message withheld)" in content
    assert "in dispatch" in content, "the code location must be in the log"
    assert canary not in content, "exception messages never go into the log (golden rule 6)"
    assert stat.S_IMODE(logs[0].stat().st_mode) == 0o600
    assert stat.S_IMODE(logs[0].parent.stat().st_mode) == 0o700


def test_internal_error_still_reports_when_the_log_cannot_be_written(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    # Covers: CLI_SPEC § 2 (1 INTERNAL), NFR-USE-001
    blocker = tmp_path / "not-a-folder"
    blocker.write_text("")
    monkeypatch.setenv("XDG_STATE_HOME", str(blocker))
    _raise_in_dispatch(monkeypatch, RuntimeError("boom"))
    assert main([]) == ExitCode.INTERNAL
    _, second = _assert_two_lines(capsys.readouterr().err)
    assert "could not be saved" in second


def test_relative_xdg_state_home_is_ignored(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    # Covers: CLI_SPEC § 1 (XDG_STATE_HOME)
    monkeypatch.setenv("XDG_STATE_HOME", "relative/state")
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.chdir(tmp_path)
    _raise_in_dispatch(monkeypatch, RuntimeError("boom"))
    assert main([]) == ExitCode.INTERNAL
    capsys.readouterr()
    assert list((tmp_path / ".local" / "state" / "projectfence" / "crash").glob("*.log"))
    assert not (tmp_path / "relative").exists()


@pytest.mark.parametrize(
    "hostile",
    [
        "name\nerror: fake second error",
        "name\r  fix: fake fix",
        "clear\x1b[2J screen",
        "bell\x07",
        "reversed \u202etxt.exe",
        "line\u2028separator",
    ],
)
def test_untrusted_text_cannot_break_the_two_lines(
    hostile: str, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    # Covers: NFR-USE-001, CLI_SPEC § 1 (untrusted text)
    _raise_in_dispatch(monkeypatch, ProjectFenceError(hostile, hostile, Category.PROJECT))
    assert main([]) == ExitCode.PROJECT
    first, second = _assert_two_lines(capsys.readouterr().err)
    for line in (first, second):
        assert not any(ch in line for ch in "\r\x1b\x07\u202e\u2028")


def test_one_line_keeps_ordinary_text() -> None:
    # Covers: CLI_SPEC § 1 (untrusted text)
    assert one_line("café/naïve file name.txt") == "café/naïve file name.txt"
    assert one_line("a\nb") == "a\\nb"


@pytest.mark.parametrize(("message", "fix"), [("", "do this"), ("what", ""), ("what", "   ")])
def test_an_error_needs_a_message_and_a_fix(message: str, fix: str) -> None:
    # Covers: NFR-USE-001
    with pytest.raises(ValueError, match="message and a fix"):
        ProjectFenceError(message, fix, Category.USAGE)


def test_no_traceback_on_stderr(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    # Covers: CLI_SPEC § 2 (1 INTERNAL)
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path))
    _raise_in_dispatch(monkeypatch, ValueError("x"))
    main([])
    err = capsys.readouterr().err
    assert "Traceback" not in err
    assert os.linesep.join(err.splitlines()).count("\n") == 1


def test_crash_log_lists_a_chain_by_type_without_messages(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    # Covers: CLI_SPEC § 2 (1 INTERNAL), NFR-SEC-006
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path))

    def dispatch(args: object) -> int:
        try:
            raise KeyError("first-canary-FAKE")
        except KeyError as inner:
            raise RuntimeError("second-canary-FAKE") from inner

    monkeypatch.setattr(cli, "_dispatch", dispatch)
    assert main([]) == ExitCode.INTERNAL
    capsys.readouterr()
    content = next((tmp_path / "projectfence" / "crash").glob("*.log")).read_text()
    assert "builtins.KeyError (message withheld)" in content
    assert "builtins.RuntimeError (message withheld)" in content
    assert content.index("KeyError") < content.index("RuntimeError")
    assert "canary" not in content


def test_interrupted_category_needs_the_interrupted_class() -> None:
    # Covers: architecture § 10
    with pytest.raises(ValueError, match="Interrupted"):
        ProjectFenceError("stopped", "try again", Category.INTERRUPTED)


def test_a_misbuilt_error_is_still_two_lines_and_never_a_traceback(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    # Covers: CLI_SPEC § 2 (1 INTERNAL), NFR-USE-001
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path))

    def dispatch(args: object) -> int:
        raise ProjectFenceError("stopped", "try again", Category.INTERRUPTED)

    monkeypatch.setattr(cli, "_dispatch", dispatch)
    assert main([]) == ExitCode.INTERNAL
    err = capsys.readouterr().err
    _assert_two_lines(err)
    assert "Traceback" not in err


# --- Hardening from the T1.3 security review ---------------------------------------------------


def _raise_from_file(filename: str, exc: Exception) -> None:
    """Raise ``exc`` from a function whose frame reports ``filename``."""
    namespace: dict[str, object] = {"exc": exc}
    exec(compile("def boom():\n    raise exc\n", filename, "exec"), namespace)  # noqa: S102
    namespace["boom"]()  # type: ignore[operator]


def test_a_non_utf8_frame_path_still_gives_two_lines_and_no_message(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    # Covers: CLI_SPEC § 2 (1 INTERNAL), NFR-USE-001. A lone surrogate once crashed the log write.
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path))

    def dispatch(args: object) -> int:
        _raise_from_file("/opt/caf\udce9/x.py", RuntimeError("canary-FAKE-surrogate"))
        return 0

    monkeypatch.setattr(cli, "_dispatch", dispatch)
    assert main([]) == ExitCode.INTERNAL
    err = capsys.readouterr().err
    _assert_two_lines(err)
    assert "canary" not in err
    content = next((tmp_path / "projectfence" / "crash").glob("*.log")).read_text()
    assert "caf\\udce9" in content and "canary" not in content


@pytest.mark.parametrize(
    ("failure", "code"), [(ValueError("x"), ExitCode.INTERNAL), (KeyboardInterrupt(), 130)]
)
def test_a_failing_crash_log_never_leaks_the_message(
    failure: BaseException,
    code: int,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    # Covers: CLI_SPEC § 2 (1 INTERNAL, 130), NFR-USE-001
    def broken_log(details: str, environ: object) -> Path:
        raise failure

    monkeypatch.setattr(cli, "write_crash_log", broken_log)
    _raise_in_dispatch(monkeypatch, RuntimeError("canary-FAKE-second-failure"))
    assert main([]) == code
    err = capsys.readouterr().err
    _assert_two_lines(err)
    assert "canary" not in err and "Traceback" not in err


@pytest.mark.parametrize("closed", ["none", "closed"])
def test_a_missing_stderr_keeps_the_exit_code(closed: str, monkeypatch: pytest.MonkeyPatch) -> None:
    # Covers: CLI_SPEC § 2
    if closed == "none":
        monkeypatch.setattr(sys, "stderr", None)
    else:
        stream = io.StringIO()
        stream.close()
        monkeypatch.setattr(sys, "stderr", stream)
    _raise_in_dispatch(monkeypatch, ProjectFenceError("refused", "do this", Category.REFUSED))
    assert main([]) == ExitCode.REFUSED
    assert main(["--no-such-option"]) == ExitCode.USAGE


def test_a_relative_home_never_writes_into_the_current_folder(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    # Covers: CLI_SPEC § 1 (XDG_STATE_HOME); golden rule 1
    project = tmp_path / "project"
    project.mkdir()
    monkeypatch.chdir(project)
    monkeypatch.delenv("XDG_STATE_HOME", raising=False)
    monkeypatch.setenv("HOME", ".")
    password_home = tmp_path / "pwhome"
    monkeypatch.setattr(
        xdg.pwd, "getpwuid", lambda uid: types.SimpleNamespace(pw_dir=str(password_home))
    )
    _raise_in_dispatch(monkeypatch, RuntimeError("boom"))
    assert main([]) == ExitCode.INTERNAL
    capsys.readouterr()
    assert list(project.iterdir()) == [], "nothing may be written into the project"
    assert list((password_home / ".local" / "state" / "projectfence" / "crash").glob("*.log"))


def test_existing_log_folders_are_forced_to_0700(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    # Covers: NFR-SEC-006, TH-24. Never rely on the umask or on what was there before.
    crash_dir = tmp_path / "projectfence" / "crash"
    crash_dir.mkdir(parents=True)
    os.chmod(tmp_path / "projectfence", 0o755)  # noqa: S103  (the test plants loose modes)
    os.chmod(crash_dir, 0o777)  # noqa: S103  (the test plants loose modes)
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path))
    _raise_in_dispatch(monkeypatch, RuntimeError("boom"))
    assert main([]) == ExitCode.INTERNAL
    capsys.readouterr()
    assert stat.S_IMODE((tmp_path / "projectfence").stat().st_mode) == 0o700
    assert stat.S_IMODE(crash_dir.stat().st_mode) == 0o700


def test_a_symlink_at_the_log_name_is_refused(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    # Covers: NFR-SEC-006, TH-24
    crash_dir = tmp_path / "state" / "projectfence" / "crash"
    crash_dir.mkdir(parents=True)
    target = tmp_path / "victim.txt"
    target.write_text("untouched")
    monkeypatch.setattr(crash.time, "strftime", lambda fmt, t: "FIXED")
    monkeypatch.setattr(crash.os, "getpid", lambda: 1)
    (crash_dir / "FIXED-1.log").symlink_to(target)
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))
    _raise_in_dispatch(monkeypatch, RuntimeError("boom"))
    assert main([]) == ExitCode.INTERNAL
    _, second = _assert_two_lines(capsys.readouterr().err)
    assert "could not be saved" in second
    assert target.read_text() == "untouched"


def test_a_symlinked_log_folder_is_refused(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    # Covers: NFR-SEC-006, TH-24
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir(mode=0o777)
    (tmp_path / "state" / "projectfence").mkdir(parents=True)
    (tmp_path / "state" / "projectfence" / "crash").symlink_to(elsewhere)
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))
    _raise_in_dispatch(monkeypatch, RuntimeError("boom"))
    assert main([]) == ExitCode.INTERNAL
    _, second = _assert_two_lines(capsys.readouterr().err)
    assert "could not be saved" in second
    assert list(elsewhere.iterdir()) == []


def test_paths_under_home_are_shortened_in_the_log(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    # Covers: CLI_SPEC § 2 (1 INTERNAL). A pasted log should not reveal the user name.
    home = tmp_path / "home" / "someone"
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))

    def dispatch(args: object) -> int:
        _raise_from_file(str(home / "tools" / "x.py"), RuntimeError("boom"))
        return 0

    monkeypatch.setattr(cli, "_dispatch", dispatch)
    assert main([]) == ExitCode.INTERNAL
    capsys.readouterr()
    content = next((tmp_path / "state" / "projectfence" / "crash").glob("*.log")).read_text()
    assert "~/tools/x.py" in content
    assert str(home) not in content


@pytest.mark.parametrize("hostile", ["para\u2029graph", "c1 csi \x9b[2J"])
def test_more_hostile_characters_are_escaped(
    hostile: str, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    # Covers: NFR-USE-001, CLI_SPEC § 1 (untrusted text)
    _raise_in_dispatch(monkeypatch, ProjectFenceError(hostile, "do this", Category.PROJECT))
    main([])
    first, _ = _assert_two_lines(capsys.readouterr().err)
    assert "\u2029" not in first and "\x9b" not in first


def test_a_real_newline_and_a_literal_backslash_n_look_different() -> None:
    # Covers: CLI_SPEC § 1 (untrusted text)
    assert one_line("a\nb") != one_line("a\\nb")
    assert one_line("a\\nb") == "a\\\\nb"


def test_a_log_folder_owned_by_someone_else_is_refused(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    # Covers: NFR-SEC-006, TH-24. Simulated by pretending to be another user.
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path))
    monkeypatch.setattr(crash.os, "getuid", lambda: os.getuid() + 4242)
    _raise_in_dispatch(monkeypatch, RuntimeError("boom"))
    assert main([]) == ExitCode.INTERNAL
    _, second = _assert_two_lines(capsys.readouterr().err)
    assert "could not be saved" in second


def test_main_never_raises_even_for_a_stray_system_exit(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    # Covers: CLI_SPEC § 2 (1 INTERNAL). Commands return codes; a stray SystemExit is a bug.
    _raise_in_dispatch(monkeypatch, SystemExit("canary-FAKE-system-exit"))
    assert main([]) == ExitCode.INTERNAL
    err = capsys.readouterr().err
    _assert_two_lines(err)
    assert "canary" not in err
