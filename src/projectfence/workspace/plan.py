"""The copy plan: what happens to each candidate (POLICY_SPEC § 5, SESSION_SPEC § 4; FR-POL-008,
FR-POL-010, FR-WS-003, D38).

``make_plan(project, policy)`` decides, for each candidate, in this order:

1. **The policy file** (``.projectfence.yaml`` in the root): skipped (FR-POL-010).
2. **Candidates:** tracked, untracked (not ignored) and submodule files. A gitignored file is a
   candidate only if it matches ``include``; the others are not in the plan at all.
3. **Matches ``exclude``** (itself or a parent folder): skipped. Exclusion wins, and silently:
   an excluded item gets no other warning (owner decision 2026-12-04).
4. **What is on disk:** nothing (deleted, a folder now) is skipped silently; a special file is
   skipped. A symlink is skipped if its target leaves the project, points into ``.git``, or
   points to an excluded path or the policy file. The target is judged as text, one step at a
   time: a link that points to another skipped link just dangles in the workspace.
5. **Matches ``read_only``, or is submodule content (D38):** copied read-only.
6. **Otherwise:** copied writable (D18).

``Plan.warnings()`` gives the warnings to print before copying (SESSION_SPEC § 4), for what is
actually skipped or copied. Paths in them are raw: escape them to print.
"""

import enum
import os
import posixpath
from dataclasses import dataclass

from projectfence.policy import FILE_NAME, PatternSet, Policy, host_top
from projectfence.project import (
    Item,
    Kind,
    Origin,
    Project,
    ProjectWarning,
    WarningKind,
    describe,
)


class Action(enum.Enum):
    WRITABLE = "copy"
    READ_ONLY = "copy read-only"
    SKIP = "skip"


class Reason(enum.Enum):
    """Why a candidate is skipped."""

    POLICY_FILE = "the policy file"
    EXCLUDED = "excluded"
    MISSING = "not on disk"
    SPECIAL = "special file"
    OUTSIDE_LINK = "symlink pointing outside the project"
    GIT_LINK = "symlink pointing into .git"
    EXCLUDED_LINK = "symlink pointing to an excluded file"


@dataclass(frozen=True)
class Decision:
    item: Item
    action: Action
    reason: Reason | None = None  # set when skipped
    pattern: str | None = None  # the exclude or read_only pattern that decided, if any

    @property
    def copied(self) -> bool:
        return self.action is not Action.SKIP


@dataclass(frozen=True)
class Plan:
    project: Project
    policy: Policy
    decisions: tuple[Decision, ...]  # sorted by path
    nested: tuple[str, ...]  # separate repositories to name: not ignored, or asked for by include

    def read_only(self) -> tuple[str, ...]:
        """The paths to protect in the sandbox: read-only copies, and the stand-ins (D69)."""
        copies = [d.item.path for d in self.decisions if d.action is Action.READ_ONLY]
        return (*copies, *(path for path, _ in self.policy.replacements))

    def warnings(self) -> tuple[ProjectWarning, ...]:
        """The warnings of SESSION_SPEC § 4, in its order, for this plan."""
        out: list[ProjectWarning] = []
        if self.project.uncommitted:
            out.append(ProjectWarning(WarningKind.UNCOMMITTED))
        for sub in self.project.submodules:
            inside = [d for d in self.decisions if d.item.path.startswith(sub + "/")]
            if any(d.copied for d in inside):
                out.append(ProjectWarning(WarningKind.SUBMODULE, sub))
            elif not inside and not self._excluded(sub):
                out.append(ProjectWarning(WarningKind.SUBMODULE_EMPTY, sub))
        out += [ProjectWarning(WarningKind.NESTED, path) for path in self.nested]
        for reason, kind in (
            (Reason.OUTSIDE_LINK, WarningKind.OUTSIDE_LINK),
            (Reason.EXCLUDED_LINK, WarningKind.EXCLUDED_LINK),
            (Reason.GIT_LINK, WarningKind.GIT_LINK),
        ):
            out += [ProjectWarning(kind, d.item.path) for d in self.decisions if d.reason is reason]
        lfs = sum(1 for d in self.decisions if d.copied and d.item.lfs)
        if lfs:
            out.append(ProjectWarning(WarningKind.LFS, count=lfs))
        out += [
            ProjectWarning(WarningKind.SPECIAL, d.item.path)
            for d in self.decisions
            if d.reason is Reason.SPECIAL
        ]
        return tuple(out)

    def _excluded(self, path: str) -> bool:
        return _Rules.of(self.project, self.policy).exclude.matches(path)


@dataclass(frozen=True)
class _Rules:
    exclude: PatternSet
    read_only: PatternSet
    include: PatternSet

    @classmethod
    def of(cls, project: Project, policy: Policy) -> "_Rules":
        top = host_top(project.root)
        return cls(
            PatternSet.compile(policy.exclude, host_top=top),
            PatternSet.compile(policy.read_only, host_top=top),
            PatternSet.compile(policy.include, host_top=top),
        )


def _link_target(path: str, target: str) -> str | None:
    """The link's target as a normal path relative to the root; ``None`` for the root itself.

    Only called for links that do not leave the project (``Item.outside`` is false), so the
    result never starts with ``..``.
    """
    lexical = posixpath.normpath(posixpath.join(posixpath.dirname(path), target))
    return None if lexical == "." else lexical


def _decide(item: Item, rules: _Rules) -> Decision:
    if item.path == FILE_NAME:
        return Decision(item, Action.SKIP, Reason.POLICY_FILE)
    excluded = rules.exclude.match(item.path)
    if excluded is not None:
        return Decision(item, Action.SKIP, Reason.EXCLUDED, excluded.text)
    if item.kind is Kind.MISSING:
        return Decision(item, Action.SKIP, Reason.MISSING)
    if item.kind is Kind.SPECIAL:
        return Decision(item, Action.SKIP, Reason.SPECIAL)
    if item.kind is Kind.SYMLINK:
        if item.outside or item.target is None:
            return Decision(item, Action.SKIP, Reason.OUTSIDE_LINK)
        target = _link_target(item.path, item.target)
        if target is not None:
            if ".git" in target.split("/"):
                return Decision(item, Action.SKIP, Reason.GIT_LINK)
            if target == FILE_NAME or rules.exclude.matches(target):
                return Decision(item, Action.SKIP, Reason.EXCLUDED_LINK)
    read_only = rules.read_only.match(item.path)
    if read_only is not None:
        return Decision(item, Action.READ_ONLY, pattern=read_only.text)
    if item.origin is Origin.SUBMODULE:
        return Decision(item, Action.READ_ONLY)
    return Decision(item, Action.WRITABLE)


def make_plan(project: Project, policy: Policy) -> Plan:
    """Decide every candidate of ``project`` under ``policy`` (see the module docstring)."""
    rules = _Rules.of(project, policy)
    included = [path for path in project.ignored if rules.include.matches(path)]
    items = [*project.items, *describe(project.root, included, Origin.IGNORED)]
    items.sort(key=lambda item: os.fsencode(item.path))
    nested = [path for path in project.nested if not rules.exclude.matches(path)]
    nested += [
        path
        for path in project.ignored_nested
        if rules.include.matches(path) and not rules.exclude.matches(path)
    ]
    return Plan(
        project=project,
        policy=policy,
        decisions=tuple(_decide(item, rules) for item in items),
        nested=tuple(sorted(nested, key=os.fsencode)),
    )
