"""Policy approval (FR-POL-011, D40, TH-23; CLI_SPEC § 3.3; ARCHITECTURE § 4.1).

A cloned repository may carry a hostile ``.projectfence.yaml`` that drops exclusions, adds
domains or picks another image. A policy file is used only after the user approved its exact
bytes for this project:
- ``Policy.digest`` is the SHA-256 of the bytes ``load`` parsed. The approval stores that digest
  in ``$XDG_DATA_HOME/projectfence/approvals/<project-id>`` (0600, in 0700 folders).
- ``<project-id>`` is the SHA-256 (hex) of the real path of the repository root (owner decision
  2026-12-07), so no path text appears in a file name.
- The defaults (no file) need no approval.
- Reading the stored approval creates nothing. Any read problem (missing, a symlink, someone
  else's file, unexpected content) means "not approved", so the user is asked again.

This module never writes to the terminal: ``ensure`` takes the question as a callable, and the
CLI asks it (``cli.approval``).
"""

import errno
import hashlib
import os
import re
import stat
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path

from projectfence.errors import Category, ProjectFenceError
from projectfence.policy.loader import DEFAULT_EXCLUDE, Policy
from projectfence.system import xdg
from projectfence.system.files import open_regular, private_dir, write_atomic

FOLDER = "approvals"
_DIGEST = re.compile(r"[0-9a-f]{64}")
_MAX_READ = 128  # a stored approval is 65 bytes: the digest and a newline


@dataclass(frozen=True)
class Extras:
    """What a policy allows beyond the defaults, as shown before approval."""

    domains: tuple[str, ...]  # network.allow
    dropped: tuple[str, ...]  # default exclusions the policy does not keep
    include: tuple[str, ...]  # ignored files copied anyway
    image: str | None  # a sandbox image other than ProjectFence's own (owner decision 2026-12-07)
    replacements: tuple[tuple[str, str], ...] = ()  # (excluded path, its stand-in), D68

    def empty(self) -> bool:
        return not (self.domains or self.dropped or self.include or self.image or self.replacements)


def project_id(project_root: Path) -> str:
    """The SHA-256 (hex) of the real path of the repository root."""
    return hashlib.sha256(os.fsencode(os.path.realpath(project_root))).hexdigest()


def extras(policy: Policy) -> Extras:
    """What ``policy`` allows beyond the defaults (FR-POL-011)."""
    return Extras(
        domains=policy.allow,
        dropped=tuple(p for p in DEFAULT_EXCLUDE if p not in policy.exclude),
        include=policy.include,
        image=policy.image,
        replacements=policy.replacements,
    )


def _stored(project_root: Path, environ: Mapping[str, str]) -> bytes | None:
    """The stored approval of this project (at most a few bytes), or ``None`` if unusable."""
    relpath = f"{xdg.APP}/{FOLDER}/{project_id(project_root)}"
    try:
        fd = open_regular(xdg.data_home(environ), relpath)
    except OSError:
        return None
    with os.fdopen(fd, "rb") as handle:
        info = os.fstat(handle.fileno())
        if info.st_uid != os.getuid() or stat.S_IMODE(info.st_mode) & 0o077:
            return None
        return handle.read(_MAX_READ)


def is_approved(project_root: Path, policy: Policy, environ: Mapping[str, str]) -> bool:
    """True for the defaults, or when this exact policy file was approved for this project.

    A policy from a file without a digest (``parse`` alone, not ``load``) is never approved.
    """
    if policy.digest is None:
        return policy.source == "defaults"
    return _stored(project_root, environ) == f"{policy.digest}\n".encode("ascii")


def record(project_root: Path, policy: Policy, environ: Mapping[str, str]) -> None:
    """Store ``policy``'s digest as approved for this project. Raises exit 5 if it cannot."""
    if policy.digest is None or not _DIGEST.fullmatch(policy.digest):
        raise ValueError("only a policy loaded from a file can be approved")
    try:
        with private_dir(xdg.data_home(environ), xdg.APP, FOLDER) as fd:
            write_atomic(fd, project_id(project_root), f"{policy.digest}\n".encode("ascii"))
    except OSError as exc:
        reason = "it is owned by someone else" if exc.errno == errno.EPERM else "it is not writable"
        raise ProjectFenceError(
            f"cannot store the policy approval: {reason}",
            "check the folder ~/.local/share/projectfence/approvals (or $XDG_DATA_HOME)",
            Category.ENVIRONMENT,
        ) from None


def ensure(
    project_root: Path,
    policy: Policy,
    environ: Mapping[str, str],
    ask: Callable[[Extras], bool],
) -> bool:
    """Return True if ``policy`` may be used, asking with ``ask`` when it is new or changed.

    A yes is stored at once. A no returns False and stores nothing: the caller starts nothing.
    ``ask`` raises (exit 2) when there is no terminal.
    """
    if is_approved(project_root, policy, environ):
        return True
    if not ask(extras(policy)):
        return False
    record(project_root, policy, environ)
    return True
