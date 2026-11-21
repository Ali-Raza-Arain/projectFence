"""How a command is registered (T1.4).

A command is added to ``projectfence.cli.COMMANDS`` only once it is implemented, so ``--help``
never lists something that does not exist (NFR-DOC-001).
"""

import argparse
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field

Handler = Callable[[argparse.Namespace], int]
Configure = Callable[[argparse.ArgumentParser], None]


def _no_options(parser: argparse.ArgumentParser) -> None:
    """Default ``configure``: the command takes no options beyond ``-h``/``--help``."""


@dataclass(frozen=True)
class Command:
    """One subcommand: its name, a one-line summary, its options and its handler.

    The handler returns an exit code (CLI_SPEC § 2), or raises ``ProjectFenceError``.
    """

    name: str
    summary: str
    handler: Handler
    configure: Configure = field(default=_no_options)
    recovers: bool = True  # recover leftover sessions first (every command but check, T4.4)


HANDLER_KEY = "_projectfence_handler"
RECOVERS_KEY = "_projectfence_recovers"


def add_commands(parser: argparse.ArgumentParser, commands: Sequence[Command]) -> None:
    """Add ``commands`` as subcommands of ``parser``. Adds nothing when there are none."""
    if not commands:
        return
    sub = parser.add_subparsers(title="commands", metavar="<command>")
    for command in commands:
        child = sub.add_parser(command.name, help=command.summary, description=command.summary)
        command.configure(child)
        child.set_defaults(**{HANDLER_KEY: command.handler, RECOVERS_KEY: command.recovers})
