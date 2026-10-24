"""T1.4: the command registry, the color rule and the confirmation helper (CLI_SPEC § 1)."""

import argparse
import io

import pytest

import projectfence.cli as cli
from projectfence.cli import main
from projectfence.cli.registry import Command
from projectfence.cli.terminal import confirm, use_color
from projectfence.errors import Category, ExitCode, ProjectFenceError

RLO = chr(0x202E)  # right-to-left override, written with chr() so the source stays plain ASCII


class _Terminal(io.StringIO):
    """A text stream that claims to be a terminal."""

    def isatty(self) -> bool:
        if self.closed:  # like a real stream
            raise ValueError("I/O operation on closed file")
        return True


class _ExplodingInput(_Terminal):
    def readline(self, size: int | None = -1) -> str:
        raise AssertionError("stdin must not be read")


def _fake_command(calls: list[argparse.Namespace], code: int = ExitCode.OK) -> Command:
    def configure(parser: argparse.ArgumentParser) -> None:
        parser.add_argument("--loud", action="store_true", help="say it loudly")

    def handler(args: argparse.Namespace) -> int:
        calls.append(args)
        return code

    return Command(
        name="fake", summary="a fake command for tests", handler=handler, configure=configure
    )


# --- Registry ------------------------------------------------------------------------------------


def test_help_lists_no_command_while_none_exists(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    # Covers: CLI_SPEC § 1, NFR-DOC-001
    monkeypatch.setattr(cli, "COMMANDS", [])
    assert main(["--help"]) == ExitCode.OK
    out = " ".join(capsys.readouterr().out.split())
    assert "no commands are implemented yet" in out
    assert "<command>" not in out


def test_a_registered_command_appears_in_help_and_runs(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    # Covers: CLI_SPEC § 1, NFR-DOC-001
    calls: list[argparse.Namespace] = []
    monkeypatch.setattr(cli, "COMMANDS", [_fake_command(calls, code=ExitCode.REFUSED)])
    assert main(["--help"]) == ExitCode.OK
    out = " ".join(capsys.readouterr().out.split())
    assert "fake" in out and "a fake command for tests" in out
    assert "no commands are implemented yet" not in out
    assert main(["fake", "--loud"]) == ExitCode.REFUSED
    assert len(calls) == 1 and calls[0].loud is True


def test_each_command_accepts_help(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    # Covers: CLI_SPEC § 1 (global options)
    monkeypatch.setattr(cli, "COMMANDS", [_fake_command([])])
    for flag in ("-h", "--help"):
        assert main(["fake", flag]) == ExitCode.OK
        assert "--loud" in capsys.readouterr().out


def test_version_still_works_with_commands(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    # Covers: CLI_SPEC § 1 (global options)
    monkeypatch.setattr(cli, "COMMANDS", [_fake_command([])])
    assert main(["--version"]) == ExitCode.OK
    assert capsys.readouterr().out.startswith("projectfence ")


@pytest.mark.parametrize("with_commands", [False, True])
def test_an_unknown_command_is_a_usage_error(
    with_commands: bool, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    # Covers: CLI_SPEC § 2 (2 USAGE), NFR-USE-001
    if with_commands:
        monkeypatch.setattr(cli, "COMMANDS", [_fake_command([])])
    assert main(["no-such-command"]) == ExitCode.USAGE
    lines = capsys.readouterr().err.splitlines()
    assert len(lines) == 2
    assert lines[0].startswith("error: ") and "no-such-command" in lines[0]
    assert lines[1].startswith("  fix: ")


def test_a_bad_option_of_a_command_is_a_usage_error(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    # Covers: CLI_SPEC § 2 (2 USAGE)
    monkeypatch.setattr(cli, "COMMANDS", [_fake_command([])])
    assert main(["fake", "--no-such-option"]) == ExitCode.USAGE
    assert capsys.readouterr().err.startswith("error: ")


# --- Color ---------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("terminal", "environ", "expected"),
    [
        (True, {}, True),
        (True, {"NO_COLOR": "1"}, False),
        (True, {"NO_COLOR": ""}, False),  # CLI_SPEC: "not set", so even an empty value counts
        (False, {}, False),
    ],
)
def test_color_only_on_a_terminal_without_no_color(
    terminal: bool, environ: dict[str, str], expected: bool
) -> None:
    # Covers: CLI_SPEC § 1 (color)
    stream = _Terminal() if terminal else io.StringIO()
    assert use_color(stream, environ) is expected


def test_no_color_for_a_missing_or_closed_stream() -> None:
    # Covers: CLI_SPEC § 1 (color)
    closed = _Terminal()
    closed.close()
    assert use_color(None, {}) is False
    assert use_color(closed, {}) is False


# --- Confirmation ------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("answer", "expected"),
    [
        ("y\n", True),
        ("yes\n", True),
        ("Y\n", True),
        ("  YES  \n", True),
        ("\n", False),
        ("", False),  # end of input
        ("n\n", False),
        ("no\n", False),
        ("yep\n", False),
        ("sure\n", False),
    ],
)
def test_only_y_or_yes_confirms(answer: str, expected: bool) -> None:
    # Covers: CLI_SPEC § 1 (confirmations: y or yes; the default is no)
    err = io.StringIO()
    assert confirm("Delete it?", stdin=_Terminal(answer), stderr=err) is expected
    assert err.getvalue() == "Delete it? [y/N] "


def test_no_terminal_means_no_confirmation(monkeypatch: pytest.MonkeyPatch) -> None:
    # Covers: CLI_SPEC § 1 (confirmations without a terminal)
    with pytest.raises(ProjectFenceError) as raised:
        confirm("Delete it?", stdin=io.StringIO("yes\n"), stderr=io.StringIO())
    assert raised.value.category is Category.USAGE
    assert raised.value.exit_code == ExitCode.USAGE


def test_without_a_terminal_the_fix_names_the_yes_flag() -> None:
    # Covers: CLI_SPEC § 1 (confirmations without a terminal)
    with pytest.raises(ProjectFenceError) as raised:
        confirm("Delete it?", yes_flag="--yes", stdin=io.StringIO(""), stderr=io.StringIO())
    assert "--yes" in raised.value.fix


def test_a_command_that_needs_confirmation_exits_2_without_a_terminal(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    # Covers: CLI_SPEC § 1, § 2 (2 USAGE)
    def handler(args: argparse.Namespace) -> int:
        confirm("Delete it?")
        return ExitCode.OK

    monkeypatch.setattr(cli, "COMMANDS", [Command("ask", "asks a question", handler)])
    monkeypatch.setattr("sys.stdin", io.StringIO("yes\n"))  # piped input is not a terminal
    assert main(["ask"]) == ExitCode.USAGE
    lines = capsys.readouterr().err.splitlines()
    assert lines[0] == "error: this needs a confirmation, but there is no terminal to ask"


def test_assume_yes_does_not_read_stdin() -> None:
    # Covers: CLI_SPEC § 1 (--yes)
    assert confirm("Delete it?", assume_yes=True, stdin=_ExplodingInput()) is True


def test_the_question_is_escaped() -> None:
    # Covers: CLI_SPEC § 1 (untrusted text)
    err = io.StringIO()
    confirm(f"Delete evil\n{RLO}name\x1b[2J?", stdin=_Terminal("n\n"), stderr=err)
    prompt = err.getvalue()
    assert "\n" not in prompt and RLO not in prompt and "\x1b" not in prompt


def test_ctrl_c_at_the_prompt_ends_with_130(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    # Covers: CLI_SPEC § 2 (130 SIGINT)
    class _CtrlC(_Terminal):
        def readline(self, size: int | None = -1) -> str:
            raise KeyboardInterrupt

    def handler(args: argparse.Namespace) -> int:
        confirm("Delete it?")
        return ExitCode.OK

    monkeypatch.setattr(cli, "COMMANDS", [Command("ask", "asks a question", handler)])
    monkeypatch.setattr("sys.stdin", _CtrlC())
    assert main(["ask"]) == 130
    assert "interrupted by SIGINT" in capsys.readouterr().err
