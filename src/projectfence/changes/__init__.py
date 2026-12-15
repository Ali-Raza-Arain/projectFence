"""The change set: what the agent changed, read from an untrusted workspace (ARCHITECTURE § 7)."""

from projectfence.changes.build import (
    Change,
    ChangeKind,
    ChangeSet,
    Refusal,
    build,
    change_set,
    contents,
    recheck,
)
from projectfence.changes.diff import Diff, readable
from projectfence.changes.protected import (
    Protected,
    Refused,
    read_session_policy,
    write_session_policy,
)

__all__ = [
    "Change",
    "ChangeKind",
    "ChangeSet",
    "Diff",
    "Protected",
    "Refusal",
    "Refused",
    "build",
    "change_set",
    "contents",
    "read_session_policy",
    "readable",
    "recheck",
    "write_session_policy",
]
