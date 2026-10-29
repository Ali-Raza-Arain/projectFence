"""T2.6: the copy plan (POLICY_SPEC § 5, SESSION_SPEC § 4), as table tests on built projects."""

import os
from dataclasses import replace
from pathlib import Path

import pytest

from projectfence.policy import Policy
from projectfence.project import Item, Kind, Origin, Project
from projectfence.workspace import Action, Plan, Reason, make_plan


def item(
    path: str,
    origin: str = "tracked",
    kind: str = "file",
    target: str | None = None,
    outside: bool = False,
    lfs: bool = False,
) -> Item:
    return Item(path, Origin(origin), Kind(kind), target, outside, lfs)


def project(root: Path, items: list[Item], **fields: object) -> Project:
    values: dict[str, object] = {
        "root": root,
        "items": tuple(items),
        "ignored": (),
        "submodules": (),
        "nested": (),
        "ignored_nested": (),
        "uncommitted": False,
    }
    values.update(fields)
    return Project(**values)  # type: ignore[arg-type]


def plan(root: Path, items: list[Item], policy: Policy | None = None, **fields: object) -> Plan:
    return make_plan(project(root, items, **fields), policy or Policy())


def texts(result: Plan) -> list[str]:
    return [w.text for w in result.warnings()]


W, RO, SKIP = Action.WRITABLE, Action.READ_ONLY, Action.SKIP

# (item, policy changes, action, reason, pattern)
RULES = [
    # 1. The policy file (FR-POL-010)
    (item(".projectfence.yaml"), {}, SKIP, Reason.POLICY_FILE, None),
    (item(".projectfence.yaml"), {"read_only": ("*.yaml",)}, SKIP, Reason.POLICY_FILE, None),
    (item("dir/.projectfence.yaml"), {}, W, None, None),  # only the root's file is the policy
    (item("sub/.projectfence.yaml", "submodule"), {}, RO, None, None),
    # 3. Exclude (itself or a parent folder), the default list (FR-POL-003)
    (item(".env"), {}, SKIP, Reason.EXCLUDED, ".env"),
    (item("api/.env"), {}, SKIP, Reason.EXCLUDED, ".env"),
    (item(".env.example"), {}, SKIP, Reason.EXCLUDED, ".env.*"),
    (item("certs/server.pem"), {}, SKIP, Reason.EXCLUDED, "*.pem"),
    (item("x/secrets/a/b.txt"), {}, SKIP, Reason.EXCLUDED, "secrets/"),
    (item(".env"), {"exclude": ()}, W, None, None),  # an explicit empty list (D37)
    # Exclude beats read-only (FR-POL-008)
    (item("config/.env"), {"read_only": ("config/",)}, SKIP, Reason.EXCLUDED, ".env"),
    # Exclusions apply inside submodules too (D38)
    (item("sub/.env", "submodule"), {}, SKIP, Reason.EXCLUDED, ".env"),
    # Exclusion wins over what is on disk (owner decision 2026-12-04)
    (item("secrets", kind="special"), {}, SKIP, Reason.EXCLUDED, "secrets/"),
    (
        item("k.key", kind="symlink", target="/etc/x", outside=True),
        {},
        SKIP,
        Reason.EXCLUDED,
        "*.key",
    ),
    (item(".env", kind="missing"), {}, SKIP, Reason.EXCLUDED, ".env"),
    # 4. What is on disk (SESSION_SPEC § 4)
    (item("deleted.txt", kind="missing"), {}, SKIP, Reason.MISSING, None),
    (item("pipe", kind="special"), {}, SKIP, Reason.SPECIAL, None),
    (item("l", kind="symlink", target="../x", outside=True), {}, SKIP, Reason.OUTSIDE_LINK, None),
    (item("l", kind="symlink", target=".git/config"), {}, SKIP, Reason.GIT_LINK, None),
    (item("d/l", kind="symlink", target="../.git"), {}, SKIP, Reason.GIT_LINK, None),
    (item("l", kind="symlink", target="sub/.git"), {}, SKIP, Reason.GIT_LINK, None),
    (item("l", kind="symlink", target=".env"), {}, SKIP, Reason.EXCLUDED_LINK, None),
    (item("l", kind="symlink", target="secrets/x"), {}, SKIP, Reason.EXCLUDED_LINK, None),
    (item("d/l", kind="symlink", target="../secrets"), {}, SKIP, Reason.EXCLUDED_LINK, None),
    (item("l", kind="symlink", target=".projectfence.yaml"), {}, SKIP, Reason.EXCLUDED_LINK, None),
    (item("l", kind="symlink", target="a.txt"), {}, W, None, None),
    (item("d/l", kind="symlink", target=".."), {}, W, None, None),  # the root itself
    (item("l", kind="symlink", target="."), {}, W, None, None),
    (item("l", kind="symlink", target="missing.txt"), {}, W, None, None),  # dangles, harmless
    (item("l", kind="symlink", target=".gitignore"), {}, W, None, None),  # not the .git folder
    # 5. Read-only, and submodule content (D38)
    (item("docs/adr/1.md"), {"read_only": ("docs/adr/",)}, RO, None, "docs/adr/"),
    (item("l", kind="symlink", target="a"), {"read_only": ("l",)}, RO, None, "l"),
    (item("sub/lib.py", "submodule"), {}, RO, None, None),
    (item("sub/lib.py", "submodule"), {"read_only": ("*.py",)}, RO, None, "*.py"),
    # 6. Everything else is writable (D18)
    (item("src/app.py"), {}, W, None, None),
    (item("new.txt", "untracked"), {}, W, None, None),
    (item("run.sh"), {"read_only": ("docs/",)}, W, None, None),
]


@pytest.mark.parametrize(("entry", "changes", "action", "reason", "pattern"), RULES)
def test_each_rule_decides_as_the_specs_say(
    tmp_path: Path,
    entry: Item,
    changes: dict[str, tuple[str, ...]],
    action: Action,
    reason: Reason | None,
    pattern: str | None,
) -> None:
    # Covers: FR-POL-008, FR-POL-010, FR-WS-003 (part), FR-WS-005 (part), FR-POL-003 (part)
    (decision,) = plan(tmp_path, [entry], replace(Policy(), **changes)).decisions
    assert (decision.action, decision.reason, decision.pattern) == (action, reason, pattern)
    assert decision.copied is (action is not SKIP)


# --- Ignored files and include (POLICY_SPEC § 5 step 2, D26) -------------------------------------


def _ignored(root: Path) -> list[str]:
    (root / "build").mkdir()
    (root / "build" / "gen.py").write_text("g\n")
    (root / "build" / ".env").write_text("FAKE=1\n")
    (root / "build" / "out").symlink_to("/etc/hostname")
    (root / "cache.log").write_text("c\n")
    return ["build/.env", "build/gen.py", "build/out", "cache.log"]


def test_ignored_files_are_candidates_only_when_included(tmp_path: Path) -> None:
    # Covers: FR-WS-003, FR-POL-008
    ignored = tuple(_ignored(tmp_path))
    assert plan(tmp_path, [], ignored=ignored).decisions == ()
    result = plan(tmp_path, [], replace(Policy(), include=("build/",)), ignored=ignored)
    rows = [(d.item.path, d.item.origin, d.action, d.reason) for d in result.decisions]
    assert rows == [
        ("build/.env", Origin.IGNORED, SKIP, Reason.EXCLUDED),  # include never beats exclude
        ("build/gen.py", Origin.IGNORED, W, None),
        ("build/out", Origin.IGNORED, SKIP, Reason.OUTSIDE_LINK),  # looked at on disk too
    ]


def test_an_included_file_can_still_be_read_only(tmp_path: Path) -> None:
    # Covers: FR-POL-008
    policy = replace(Policy(), include=("build/",), read_only=("*.py",))
    result = plan(tmp_path, [], policy, ignored=tuple(_ignored(tmp_path)))
    assert {d.item.path: d.action for d in result.decisions}["build/gen.py"] is RO


def test_decisions_are_sorted_by_path_across_origins(tmp_path: Path) -> None:
    # Covers: FR-WS-003 (helper)
    _ignored(tmp_path)
    result = plan(
        tmp_path,
        [item("z.txt"), item("a.txt", "untracked")],
        replace(Policy(), include=("cache.log",)),
        ignored=("cache.log",),
    )
    assert [d.item.path for d in result.decisions] == ["a.txt", "cache.log", "z.txt"]


# --- Warnings (SESSION_SPEC § 4) ------------------------------------------------------------------


def test_warnings_name_only_what_is_skipped_or_copied_in_spec_order(tmp_path: Path) -> None:
    # Covers: FR-WS-009, FR-WS-010
    items = [
        item("big.bin", lfs=True),
        item("gone.bin", kind="missing"),
        item("secret.key", lfs=True),  # excluded: not counted
        item("pipe", kind="special"),
        item("l_git", kind="symlink", target=".git/config"),
        item("l_env", kind="symlink", target=".env"),
        item("l_out", kind="symlink", target="/x", outside=True),
        item("sub/a.py", "submodule"),
    ]
    result = plan(tmp_path, items, uncommitted=True, submodules=("sub",), nested=("tools/o",))
    assert texts(result) == [
        "the project has uncommitted changes; the copy includes them as they are",
        "submodule sub is copied read-only",
        "tools/o is a separate git repository inside the project and is not copied",
        "symlink l_out points outside the project and is not copied",
        "symlink l_env points to an excluded file and is not copied",
        "symlink l_git points into .git and is not copied",
        "1 Git LFS file is copied as checked out",
        "pipe is a special file and is not copied",
    ]


def test_excluded_items_get_no_other_warning(tmp_path: Path) -> None:
    # Covers: FR-WS-010 (part)
    items = [
        item("secrets", kind="special"),
        item("a.pem", kind="symlink", target="/etc/ssl", outside=True),
        item("k.key", lfs=True),
        item("secrets/sub/x.py", "submodule"),
    ]
    result = plan(
        tmp_path,
        items,
        submodules=("secrets/sub", "secrets/empty"),
        nested=("secrets/repo",),
    )
    assert texts(result) == []


def test_submodule_warnings(tmp_path: Path) -> None:
    # Covers: FR-WS-010 (part)
    result = plan(tmp_path, [item("lib/.env", "submodule")], submodules=("lib", "empty"))
    assert texts(result) == ["submodule empty is not checked out; nothing of it is copied"]


@pytest.mark.parametrize(
    ("include", "named"),
    [
        (("vendor/",), True),
        (("vendor/dep",), True),
        (("**/*.py",), False),  # asks for files inside, which git never lists
        ((), False),
    ],
)
def test_an_ignored_nested_repository_is_named_only_when_include_asks(
    tmp_path: Path, include: tuple[str, ...], named: bool
) -> None:
    # Covers: FR-WS-010 (part)
    result = plan(tmp_path, [], replace(Policy(), include=include), ignored_nested=("vendor/dep",))
    expected = ["vendor/dep is a separate git repository inside the project and is not copied"]
    assert texts(result) == (expected if named else [])


def test_an_excluded_nested_repository_is_never_named(tmp_path: Path) -> None:
    # Covers: FR-WS-010 (part)
    policy = replace(Policy(), include=("vendor/",), exclude=("dep/",))
    result = plan(tmp_path, [], policy, nested=("x/dep",), ignored_nested=("vendor/dep",))
    assert texts(result) == []


def test_no_file_on_disk_is_touched_for_tracked_items(tmp_path: Path) -> None:
    # Covers: FR-WS-003 (helper): only ignored, included paths are looked at on disk.
    result = plan(tmp_path / "does-not-exist", [item("a.txt")])
    assert [d.action for d in result.decisions] == [W]
    assert not os.path.exists(tmp_path / "does-not-exist")
