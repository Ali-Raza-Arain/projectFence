"""``projectfence run [--api-key-env]`` (CLI_SPEC § 3.3, SESSION_SPEC § 3, T4.5).

Every line goes to stderr; Claude Code owns the terminal in between. Exit 0 when Claude Code
exits, whatever its own code (shown when not 0). The last lines are the next commands, ready to
paste (FR-SES-008, owner decision 2026-12-20). A session that a blocked attempt ended (the policy's
``network.on_block``, D70) prints the same lines, then an error, and exits with 7.
"""

import argparse
import os
import sys
from collections.abc import Sequence
from pathlib import Path
from typing import TextIO

from projectfence.cli import approval
from projectfence.cli.check_command import render
from projectfence.cli.network_output import NO_HOST, blocked_count, blocked_hosts
from projectfence.cli.registry import Command
from projectfence.cli.terminal import SavedTerminal
from projectfence.cli.text import one_line
from projectfence.envcheck import Check, Status
from projectfence.errors import Category, ExitCode, ProjectFenceError
from projectfence.policy import Policy
from projectfence.project import current_folder
from projectfence.sandbox.podman import StartFailed
from projectfence.sessions.run import Declined, Ended, run_session


class TerminalUi:
    def __init__(self, err: TextIO) -> None:
        self._err = err
        self._terminal = SavedTerminal(sys.stdin, (err, sys.stdout))

    def checks_failed(self, rows: Sequence[Check]) -> None:
        self._err.write(render([row for row in rows if row.status is Status.FAIL]))

    def approve(self, root: Path, policy: Policy) -> bool:
        return approval.approve(root, policy, os.environ, stderr=self._err)

    def line(self, text: str) -> None:
        self._err.write(text + "\n")
        self._err.flush()

    def restore_terminal(self) -> None:
        self._terminal.restore()


def _files(count: int) -> str:
    if count < 0:
        return "changed files could not be counted"
    return f"{count} file{'' if count == 1 else 's'} changed"


def end_lines(ended: Ended) -> list[str]:
    """The end output (owner decision 2026-12-14)."""
    first = f"session {ended.session_id} ended · {_files(ended.changed_files)}"
    first += f" · {blocked_count(ended.blocked)}"
    if ended.claude_code != 0 and ended.forbidden is None:
        first += f" · Claude Code exit {ended.claude_code}"
    lines = [first]
    hosts = blocked_hosts(ended.blocked)
    if hosts is not None:
        lines.append(hosts)
    lines.append(f"log: {one_line(str(ended.log))}")
    steps = ("discard",) if ended.empty else ("review", "apply", "discard")
    for number, step in enumerate(steps):
        lines.append(f"{'      ' if number else 'next: '}projectfence {step} {ended.session_id}")
    return lines


def run_run(args: argparse.Namespace) -> int:
    ui = TerminalUi(sys.stderr)
    try:
        ended = run_session(current_folder(), os.environ, ui, api_key_env=args.api_key_env)
    except Declined:
        return ExitCode.OK
    except StartFailed as failed:
        for line in failed.tail.splitlines():
            ui.line(f"  | {line}")
        raise
    for line in end_lines(ended):
        ui.line(line)
    if ended.forbidden is not None:
        host, port = ended.forbidden
        target = f"{host}:{port}" if host else NO_HOST  # raw: main() escapes errors
        raise ProjectFenceError(
            f"the session was ended because of a blocked network attempt: {target}",
            "the work is kept; review it. If the attempt was fine, add the domain to"
            " network.allow, or remove network.on_block",
            Category.REFUSED,
        )
    return ExitCode.OK


def _configure(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--api-key-env",
        action="store_true",
        help="pass the host's ANTHROPIC_API_KEY into the sandbox instead of the stored login",
    )


RUN = Command(
    name="run",
    summary="start Claude Code on a protected copy of this project",
    handler=run_run,
    configure=_configure,
)
