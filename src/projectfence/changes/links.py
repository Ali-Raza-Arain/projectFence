"""Symlinks of a change set (FR-APP-012, TH-14), judged on git trees, never on disk."""

from collections.abc import Mapping

_MAX_STEPS = 40  # the kernel's own limit


def leads_outside(path: str, links: Mapping[str, str]) -> bool:
    """True if the symlink ``path`` leaves the project, following the other ``links`` of the same
    tree (path -> target) on the way. An absolute target always counts (SESSION_SPEC § 4), and so
    does a loop (fail closed).

    Following them matters: with ``d -> a/b``, the target ``d/../../../x`` looks harmless as text
    when it is shortened, but the kernel resolves ``d`` first.
    """
    stack = path.split("/")[:-1]
    target = links[path]
    if target.startswith("/"):
        return True
    pending = target.split("/")[::-1]
    steps = 0
    while pending:
        name = pending.pop()
        if name in ("", "."):
            continue
        if name == "..":
            if not stack:
                return True
            stack.pop()
            continue
        stack.append(name)
        target = links.get("/".join(stack), "")
        if target:
            steps += 1
            if target.startswith("/") or steps > _MAX_STEPS:
                return True
            stack.pop()
            pending += target.split("/")[::-1]
    return False
