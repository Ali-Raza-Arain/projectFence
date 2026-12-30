"""The stand-ins for excluded files, checked against the project (POLICY_SPEC § 5.1, D68; T7.1).

A stand-in must be a regular file that git tracks in the project itself. An ignored or untracked
file, such as the real ``.env``, can then never be named as one, and a symlink cannot lead to it.
Only what ``inspect`` already found is used: nothing is opened here.
"""

from dataclasses import dataclass

from projectfence.policy import Policy, PolicyError, Problem
from projectfence.project.inspect import Kind, Origin, Project

_NOT_FOLDERS = (Kind.FILE, Kind.SYMLINK, Kind.SPECIAL)


@dataclass(frozen=True)
class BadStandIn:
    """An entry that cannot be used. ``message`` holds raw paths: escape it to print."""

    path: str  # the excluded path
    message: str
    fix: str


def bad_stand_ins(project: Project, policy: Policy) -> tuple[BadStandIn, ...]:
    """What is wrong with the files named in ``replace``, in the order of the policy."""
    items = {item.path: item for item in project.items}
    found = []
    for path, source in policy.replacements:
        parents = path.split("/")[:-1]
        folders = ["/".join(parents[:end]) for end in range(1, len(parents) + 1)]
        blocked = [name for name in folders if name in items and items[name].kind in _NOT_FOLDERS]
        if blocked:
            message = f"{path} cannot be replaced: {blocked[0]} is not a folder in this project"
            found.append(BadStandIn(path, message, "remove the entry"))
            continue
        item = items.get(source)
        if item is not None and item.origin is Origin.SUBMODULE:
            reason = "it is inside a submodule"
        elif item is None or item.origin is not Origin.TRACKED:
            reason = "git does not track it in this project"
        elif item.kind is Kind.MISSING:
            reason = "it is not there"
        elif item.kind is not Kind.FILE:
            reason = "it is not a regular file"
        else:
            continue
        found.append(
            BadStandIn(
                path,
                f"{source} cannot stand in for {path}: {reason}",
                "name a regular file without secrets that is added to git",
            )
        )
    return tuple(found)


def require_stand_ins(project: Project, policy: Policy) -> None:
    """Stop the session (exit 3) if an entry of ``replace`` cannot be used."""
    bad = bad_stand_ins(project, policy)
    if bad:
        raise PolicyError([Problem(f"replace[{b.path}]", b.message, b.fix) for b in bad])
