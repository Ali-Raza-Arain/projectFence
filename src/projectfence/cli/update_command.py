"""``projectfence update`` (CLI_SPEC § 3.9, FR-SBX-010, FR-SBX-011, FR-SBX-014, T4.2).

Pins the host's Claude Code binary, then builds the default sandbox image. It needs no project
and changes nothing else. It is the only command that downloads (NFR-SEC-002).
"""

import argparse
import os
import sys
from collections.abc import Callable, Mapping
from typing import TextIO

from projectfence.cli.registry import Command
from projectfence.sandbox import build, pin
from projectfence.sandbox.build import BuildFailed

BUILDING = "building the sandbox image (this can take a few minutes)..."


def version_line(pinned: pin.Pinned) -> str:
    if pinned.old == pinned.new:
        return f"Claude Code: {pinned.new} (unchanged)"
    return f"Claude Code: {pinned.old or 'none'} -> {pinned.new} (pinned)"


def update(
    environ: Mapping[str, str],
    out: TextIO,
    err: TextIO,
    *,
    pin_claude: Callable[[Mapping[str, str]], pin.Pinned] = pin.pin,
    build_image: Callable[[Mapping[str, str]], build.Built] = build.build_default,
) -> int:
    """Pin, then build; print one line for each. A failure raises ``ProjectFenceError``."""
    out.write(version_line(pin_claude(environ)) + "\n")
    out.write(BUILDING + "\n")
    out.flush()
    try:
        built = build_image(environ)
    except BuildFailed as failed:
        if failed.tail:
            err.write("".join(f"  | {line}\n" for line in failed.tail.splitlines()))
        raise
    out.write(f"sandbox image: {built.image} (built)\n")
    return 0


def run_update(args: argparse.Namespace) -> int:
    return update(os.environ, sys.stdout, sys.stderr)


UPDATE = Command(
    name="update",
    summary="pin the host's Claude Code for sessions and build the default sandbox image",
    handler=run_update,
)
