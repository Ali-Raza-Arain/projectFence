"""T1.1: the package installs, reports its version, and has a working entry point."""

import subprocess
import sys
from importlib.metadata import entry_points, version

import pytest

import projectfence
from projectfence.cli import main
from projectfence.errors import ExitCode

EXPECTED = f"projectfence {version('projectfence')}"


def test_version_comes_from_package_metadata() -> None:
    # Covers: CLI_SPEC § 1 (--version)
    assert projectfence.__version__ == version("projectfence")


def test_version_option(capsys: pytest.CaptureFixture[str]) -> None:
    # Covers: CLI_SPEC § 1 (--version)
    assert main(["--version"]) == ExitCode.OK
    assert capsys.readouterr().out.strip() == EXPECTED


def test_python_dash_m_gives_the_same_version() -> None:
    # Covers: CLI_SPEC § 1 (--version)
    result = subprocess.run(
        [sys.executable, "-m", "projectfence", "--version"],
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    assert result.returncode == ExitCode.OK
    assert result.stdout.strip() == EXPECTED


def test_console_script_points_at_main() -> None:
    # Covers: CLI_SPEC § 1
    scripts = {ep.name: ep.value for ep in entry_points(group="console_scripts")}
    assert scripts["projectfence"] == "projectfence.cli:main"


def test_help_exits_zero_and_lists_only_implemented_commands(
    capsys: pytest.CaptureFixture[str],
) -> None:
    # Covers: CLI_SPEC § 1, NFR-DOC-001
    assert main(["--help"]) == ExitCode.OK
    help_text = " ".join(capsys.readouterr().out.split())  # argparse wraps long lines
    assert "no commands are implemented yet" not in help_text
    for implemented in ("init", "check", "run", "list", "review", "apply", "logout", "update"):
        assert f" {implemented} " in help_text
    for planned in ("discard",):
        assert f" {planned} " not in help_text


def test_bare_command_is_a_usage_error_on_stderr(
    capsys: pytest.CaptureFixture[str],
) -> None:
    # Covers: CLI_SPEC § 2 (exit 2). The two-line format is tested in test_errors.py.
    assert main([]) == ExitCode.USAGE
    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err.startswith("error: no command given")


def test_unknown_option_is_a_usage_error() -> None:
    # Covers: CLI_SPEC § 2 (exit 2)
    assert main(["--no-such-option"]) == ExitCode.USAGE
