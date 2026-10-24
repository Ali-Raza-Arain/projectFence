"""``projectfence init`` (CLI_SPEC § 3.1, FR-POL-001, FR-POL-002, T2.4).

Creates the default policy file in the project root. This is the one write to the original
project that is not an approved apply (golden rule 1), and it never overwrites anything.
"""

import argparse
import os
import sys

from projectfence.cli.registry import Command
from projectfence.cli.text import one_line
from projectfence.errors import ExitCode
from projectfence.policy import create_default
from projectfence.project import current_folder, find_root

NEXT_STEP = "Review the file, then commit it so the rules travel with the project."


def run_init(args: argparse.Namespace) -> int:
    """Create ``.projectfence.yaml``; print its path (relative to the current folder) and the
    next step on stdout."""
    here = current_folder()
    path = create_default(find_root(here))
    shown = os.path.relpath(path, here)
    sys.stdout.write(f"created {one_line(shown)}\n{NEXT_STEP}\n")
    return ExitCode.OK


INIT = Command(
    name="init",
    summary="create .projectfence.yaml with the default rules in the project root",
    handler=run_init,
)
