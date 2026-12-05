"""Paths a change set may not touch (SESSION_SPEC § 7; FR-APP-002, FR-POL-010, D38).

``run`` saves the policy it started with in ``<session>/policy`` (0600, JSON): the exclude and
read-only patterns and the submodule paths. Review and apply check each path against it and
against the project's current policy, so a policy loosened later does not open an old session.

``read_session_policy`` fails closed: anything unexpected is a ``ValueError`` or an ``OSError``.
"""

import json
import os
from collections.abc import Iterable
from dataclasses import dataclass
from enum import Enum
from pathlib import Path

from projectfence.policy import FILE_NAME, PatternSet, Policy
from projectfence.system.files import open_regular, write_atomic

SESSION_POLICY = "policy"
_VERSION = 1
_DIR_FLAGS = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC


class Refused(Enum):
    """Why apply will refuse a path. The value is the text shown to the user."""

    POLICY_FILE = "the policy file"
    EXCLUDED = "excluded by the policy"
    READ_ONLY = "read-only"
    SUBMODULE = "inside a submodule, which is read-only"
    OUTSIDE_LINK = "a symlink that points outside the project"
    SPECIAL = "a device, pipe or socket"
    NESTED = "a separate git repository"
    UNREADABLE = "a file that cannot be read"
    UNSUPPORTED = "a path that git cannot store"
    NO_SESSION_POLICY = "the policy of this session is missing or damaged"
    BAD_POLICY = "the current policy file is not valid"


@dataclass(frozen=True)
class Protected:
    """The protected paths of one policy."""

    exclude: PatternSet
    read_only: PatternSet
    submodules: tuple[str, ...] = ()

    @classmethod
    def of(cls, policy: Policy, submodules: Iterable[str] = ()) -> "Protected":
        # The host-path rule was already checked by the loader, with the project's location.
        return cls(
            PatternSet.compile(policy.exclude),
            PatternSet.compile(policy.read_only),
            tuple(submodules),
        )

    def refuses(self, path: str) -> Refused | None:
        """Why ``path`` (normal, relative to the root) may not change, or ``None``."""
        if path.split("/", 1)[0] == FILE_NAME:
            return Refused.POLICY_FILE
        if self.exclude.matches(path):
            return Refused.EXCLUDED
        if self.read_only.matches(path):
            return Refused.READ_ONLY
        if any(path == sub or path.startswith(sub + "/") for sub in self.submodules):
            return Refused.SUBMODULE
        return None


def write_session_policy(session_dir: Path, policy: Policy, submodules: Iterable[str]) -> None:
    document = {
        "version": _VERSION,
        "exclude": list(policy.exclude),
        "read_only": list(policy.read_only),
        "submodules": list(submodules),
    }
    data = (json.dumps(document, ensure_ascii=True, indent=1) + "\n").encode("ascii")
    fd = os.open(session_dir, _DIR_FLAGS)
    try:
        write_atomic(fd, SESSION_POLICY, data)
    finally:
        os.close(fd)


def _texts(document: dict[str, object], key: str) -> list[str]:
    value = document.get(key)
    if not isinstance(value, list) or not all(isinstance(item, str) for item in value):
        raise ValueError("malformed session policy")
    return value


def read_session_policy(session_dir: Path) -> Protected:
    """The policy the session started with. Raises ``ValueError`` or ``OSError``."""
    with os.fdopen(open_regular(session_dir, SESSION_POLICY), "rb") as handle:
        try:
            document = json.loads(handle.read())
        except RecursionError:
            raise ValueError("malformed session policy") from None
    if not isinstance(document, dict) or document.get("version") != _VERSION:
        raise ValueError("unknown session policy version")
    return Protected(
        PatternSet.compile(_texts(document, "exclude")),
        PatternSet.compile(_texts(document, "read_only")),
        tuple(_texts(document, "submodules")),
    )
