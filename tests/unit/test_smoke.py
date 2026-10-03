"""T1.1: the package installs, reports its version, and has a working entry point."""

import subprocess
import sys
from importlib.metadata import entry_points, version

import pytest

import projectfence
from projectfence.cli import EXIT_OK, EXIT_USAGE, main

EXPECTED = f"projectfence {version('projectfence')}"


def test_version_comes_from_package_metadata() -> None:
    # Covers: CLI_SPEC § 1 (--version)
    assert projectfence.__version__ == version("projectfence")


def test_version_option(capsys: pytest.CaptureFixture[str]) -> None:
    # Covers: CLI_SPEC § 1 (--version)
    assert main(["--version"]) == EXIT_OK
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
    assert result.returncode == EXIT_OK
    assert result.stdout.strip() == EXPECTED


def test_console_script_points_at_main() -> None:
    # Covers: CLI_SPEC § 1
    scripts = {ep.name: ep.value for ep in entry_points(group="console_scripts")}
    assert scripts["projectfence"] == "projectfence.cli:main"


def test_help_exits_zero_and_admits_nothing_is_implemented(
    capsys: pytest.CaptureFixture[str],
) -> None:
    # Covers: CLI_SPEC § 1, NFR-DOC-001
    assert main(["--help"]) == EXIT_OK
    help_text = " ".join(capsys.readouterr().out.split())  # argparse wraps long lines
    assert "no commands are implemented yet" in help_text


def test_bare_command_is_a_usage_error_with_help_on_stderr(
    capsys: pytest.CaptureFixture[str],
) -> None:
    # Covers: CLI_SPEC § 2 (exit 2)
    assert main([]) == EXIT_USAGE
    captured = capsys.readouterr()
    assert captured.out == ""
    assert "usage: projectfence" in captured.err


def test_unknown_option_is_a_usage_error() -> None:
    # Covers: CLI_SPEC § 2 (exit 2)
    assert main(["--no-such-option"]) == EXIT_USAGE
