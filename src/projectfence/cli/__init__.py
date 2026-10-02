"""Command-line entry point (CLI_SPEC).

T1.1 provides only ``--version`` and ``--help``. Commands are registered as they are implemented
(T1.4 onward), so the help text never lists something that does not exist (NFR-DOC-001).
"""

import argparse
import sys

from projectfence import __version__

EXIT_OK = 0
EXIT_USAGE = 2

DESCRIPTION = (
    "Run Claude Code on a protected copy of your project. "
    "In development: no commands are implemented yet."
)


def build_parser() -> argparse.ArgumentParser:
    """Return the top-level argument parser."""
    parser = argparse.ArgumentParser(prog="projectfence", description=DESCRIPTION)
    parser.add_argument("--version", action="version", version=f"projectfence {__version__}")
    return parser


def main(argv: list[str] | None = None) -> int:
    """Run the CLI and return its exit code (CLI_SPEC § 2). Never raises ``SystemExit``."""
    parser = build_parser()
    args = sys.argv[1:] if argv is None else argv
    try:
        parser.parse_args(args)
    except SystemExit as exc:  # argparse exits for --help, --version and usage errors
        return exc.code if isinstance(exc.code, int) else EXIT_USAGE
    # No command given (none exist yet): show help on stderr, as a usage error.
    parser.print_help(sys.stderr)
    return EXIT_USAGE
