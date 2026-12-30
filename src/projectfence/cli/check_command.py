"""``projectfence check [--files]`` (CLI_SPEC § 3.2, FR-ENV-001 to 004, FR-ENV-006, FR-POL-006,
FR-POL-007, T2.10, T4.7).

Checks the machine, then the project's policy, its approval and its effect. It changes nothing
(FR-ENV-003): it never approves a policy, never creates a folder and never lets Podman create its
storage, and git runs with optional locks off. Rows go to stdout (owner decision 2026-12-07):

    ok    os        Ubuntu 24.04.5 LTS
    warn  apparmor  snap.code.code: ...
          fix: run ProjectFence from a normal terminal, ...

Exit code: 0 unless a row failed; else 4 project, 5 environment, 3 policy, in that order.
"""

import argparse
import os
import sys
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path

from projectfence.cli.registry import Command
from projectfence.cli.text import one_line
from projectfence.envcheck import (
    Check,
    Sources,
    Status,
    exit_code,
    machine_checks,
)
from projectfence.errors import Category, ProjectFenceError
from projectfence.policy import FILE_NAME, PolicyError, approval, load
from projectfence.project import current_folder, find_root
from projectfence.project.inspect import Origin, inspect
from projectfence.sandbox import pin, prerequisites
from projectfence.workspace.plan import Action, Reason, make_plan
from projectfence.workspace.replacements import bad_stand_ins

_STATUS_WIDTH = 6
_NAME_WIDTH = 10


def _count(paths: Sequence[str]) -> str:
    return f"{len(paths)} file" + ("" if len(paths) == 1 else "s")


RuntimeChecks = Callable[[Mapping[str, str], str | None], list[Check]]


def runtime_checks(environ: Mapping[str, str], image: str | None) -> list[Check]:
    """The runtime rows, for the policy's ``image`` (``None``: the default image)."""
    return prerequisites(
        environ, image=image, binary=pin.current_binary(environ), create_storage=False
    )


def project_checks(
    start: Path, environ: Mapping[str, str], *, files: bool
) -> tuple[list[Check], str | None]:
    """The project, policy, approval and policy-effect rows, and the policy's sandbox image."""
    try:
        root = find_root(start)
    except ProjectFenceError as exc:
        return [Check(Status.FAIL, "project", exc.message, exc.fix, exc.category)], None
    rows = [Check(Status.OK, "project", str(root))]
    try:
        policy = load(root)
    except PolicyError as exc:
        rows += [
            Check(Status.FAIL, "policy", message, fix, Category.POLICY)
            for message, fix in exc.reports()
        ]
        return rows, None
    if policy.digest is None:
        rows.append(Check(Status.OK, "policy", f"no {FILE_NAME}: the defaults apply"))
        rows.append(Check(Status.OK, "approval", "not needed for the defaults"))
    else:
        rows.append(Check(Status.OK, "policy", f"{FILE_NAME} is valid"))
        if approval.is_approved(root, policy, environ):
            rows.append(Check(Status.OK, "approval", "approved for this project"))
        else:
            rows.append(
                Check(
                    Status.WARN,
                    "approval",
                    "new or changed since you last approved it for this project",
                    "'projectfence run' shows what it allows and asks you to approve it",
                )
            )
    try:
        plan = make_plan(inspect(root), policy)
    except ProjectFenceError as exc:
        rows.append(Check(Status.FAIL, "files", exc.message, exc.fix, exc.category))
        return rows, policy.image
    excluded = tuple(d.item.path for d in plan.decisions if d.reason is Reason.EXCLUDED)
    read_only = tuple(
        d.item.path
        for d in plan.decisions
        if d.action is Action.READ_ONLY and d.pattern is not None
    )
    included = tuple(
        d.item.path for d in plan.decisions if d.item.origin is Origin.IGNORED and d.copied
    )
    rows.append(Check(Status.OK, "exclude", _count(excluded), paths=excluded))
    rows.append(Check(Status.OK, "read_only", _count(read_only), paths=read_only if files else ()))
    rows.append(Check(Status.OK, "include", _count(included), paths=included if files else ()))
    if policy.replacements:
        shown = tuple(f"{path} (content of {source})" for path, source in policy.replacements)
        rows.append(Check(Status.OK, "replace", _count(shown), paths=shown))
        rows += [
            Check(Status.FAIL, "replace", bad.message, bad.fix, Category.POLICY)
            for bad in bad_stand_ins(plan.project, policy)
        ]
    return rows, policy.image


def render(rows: Sequence[Check]) -> str:
    """The rows as text. Every detail, fix and path is escaped to one line."""
    out = []
    for row in rows:
        status = row.status.value.ljust(_STATUS_WIDTH)
        out.append(f"{status}{row.name.ljust(_NAME_WIDTH)}{one_line(row.detail)}\n")
        if row.fix is not None and row.status is not Status.OK:
            out.append(f"{' ' * _STATUS_WIDTH}fix: {one_line(row.fix)}\n")
        out.extend(f"{' ' * (_STATUS_WIDTH + 2)}{one_line(path)}\n" for path in row.paths)
    return "".join(out)


def check(
    start: Path,
    environ: Mapping[str, str],
    *,
    files: bool = False,
    sources: Sources | None = None,
    runtime: RuntimeChecks | None = None,
) -> tuple[str, int]:
    """Run every check; return the text for stdout and the exit code."""
    project, image = project_checks(start, environ, files=files)
    rows = machine_checks(environ, sources) + (runtime or runtime_checks)(environ, image) + project
    return render(rows), exit_code(rows)


def run_check(args: argparse.Namespace) -> int:
    text, code = check(current_folder(), os.environ, files=args.files)
    sys.stdout.write(text)
    return code


def _configure(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--files", action="store_true", help="also list the files read_only and include match"
    )


CHECK = Command(
    name="check",
    summary="check the machine and the project's policy; changes nothing",
    handler=run_check,
    configure=_configure,
    recovers=False,  # check never changes anything (FR-ENV-003)
)
