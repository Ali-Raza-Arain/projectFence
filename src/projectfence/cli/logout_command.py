"""``projectfence logout [--yes]`` (CLI_SPEC § 3.8, FR-AUTH-005, T4.3).

Deletes every stored Claude Code login: the shared one and any left in a project's config
folder. Project settings and history stay (owner decisions 2026-12-14).
"""

import argparse
import os
import sys
from collections.abc import Mapping
from typing import TextIO

from projectfence import auth
from projectfence.cli.registry import Command
from projectfence.cli.terminal import confirm
from projectfence.cli.text import one_line
from projectfence.errors import ExitCode
from projectfence.system import xdg

QUESTION = "Delete the stored Claude Code login?"
NOTHING = "not logged in; nothing to delete"
DONE = "logged out: the stored login was deleted"


def logout(environ: Mapping[str, str], out: TextIO, *, assume_yes: bool) -> int:
    if not auth.stored_logins(environ):
        auth.logout(environ)  # empty stubs only
        out.write(NOTHING + "\n")
        return ExitCode.OK
    if not confirm(QUESTION, yes_flag="--yes", assume_yes=assume_yes):
        out.write("nothing deleted\n")
        return ExitCode.OK
    auth.logout(environ)
    folder = xdg.data_home(environ) / xdg.APP / auth.CONFIGS
    out.write(f"{DONE}\nproject settings and history stay in {one_line(str(folder))}/\n")
    return ExitCode.OK


def run_logout(args: argparse.Namespace) -> int:
    return logout(os.environ, sys.stdout, assume_yes=args.yes)


def _configure(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--yes", action="store_true", help="do not ask for confirmation")


LOGOUT = Command(
    name="logout",
    summary="delete the stored Claude Code login (project history stays)",
    handler=run_logout,
    configure=_configure,
)
