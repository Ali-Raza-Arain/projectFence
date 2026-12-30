"""The policy approval prompt of ``run`` (CLI_SPEC § 3.3, FR-POL-011, D40).

``run`` (T4.5) calls ``approve(project_root, policy, environ)`` after loading the policy and
before anything is created. False means the user declined: exit 0, nothing started.
"""

from collections.abc import Mapping
from pathlib import Path
from typing import TextIO

from projectfence.cli.terminal import confirm
from projectfence.policy import approval
from projectfence.policy.loader import FILE_NAME, Policy


def lines(policy_extras: approval.Extras) -> list[str]:
    """The approval screen: what the policy allows beyond the defaults. Escaped by ``confirm``."""
    out = [f"{FILE_NAME} is new or changed since you last approved it for this project."]
    if policy_extras.empty():
        out.append("This policy allows nothing beyond the defaults.")
        return out
    out.append("It allows, beyond the defaults:")
    sections = (
        ("allowed domains", policy_extras.domains),
        ("default exclusions it drops (these files are copied)", policy_extras.dropped),
        ("include patterns (ignored files copied anyway)", policy_extras.include),
        ("sandbox image", (policy_extras.image,) if policy_extras.image else ()),
    )
    for title, items in sections:
        if items:
            out.append(f"  {title}:")
            out.extend(f"    {item}" for item in items)
    if policy_extras.replacements:
        # Two lines for each: on one line, a file name could imitate the separator.
        out.append("  replaced files (the agent sees the second file's content at the first path):")
        for path, source in policy_extras.replacements:
            out += [f"    {path}", f"      content of: {source}"]
    return out


def approve(
    project_root: Path,
    policy: Policy,
    environ: Mapping[str, str],
    *,
    stdin: TextIO | None = None,
    stderr: TextIO | None = None,
) -> bool:
    """Ask for approval if the policy is new or changed. Raises exit 2 without a terminal."""

    def ask(policy_extras: approval.Extras) -> bool:
        return confirm(
            f"Use this policy for {project_root}?",
            stdin=stdin,
            stderr=stderr,
            details=lines(policy_extras),
        )

    return approval.ensure(project_root, policy, environ, ask)
