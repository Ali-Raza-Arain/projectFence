"""T2.8: the trusted baseline and the agent repository (real git, builder-made projects)."""

import os
import stat
from collections.abc import Iterator
from dataclasses import replace
from pathlib import Path

import pytest

from projectfence.policy import Policy
from projectfence.project import inspect
from projectfence.system.git import git
from projectfence.system.paths import inside
from projectfence.system.tracker import TRACKER
from projectfence.workspace import (
    Workspace,
    baseline_git,
    create_repositories,
    create_workspace,
    make_plan,
)
from support.repos import build_sample, commit, new_repo

SECRET = b"FAKE-HISTORY-SECRET-not-a-real-key"


@pytest.fixture(autouse=True)
def clean_tracker() -> Iterator[None]:
    yield
    TRACKER.teardown()


def _workspace(repo: Path, tmp_path: Path, policy: Policy | None = None) -> Workspace:
    environ = {"XDG_DATA_HOME": str(tmp_path / "data"), "HOME": str(tmp_path / "home")}
    return create_workspace(make_plan(inspect(repo), policy or Policy()), environ, "abc123")


def _agent(ws: Workspace, args: list[str]) -> str:
    out = git(args, cwd=ws.session_dir, git_dir=ws.path / ".git", work_tree=ws.path)
    return out.stdout.decode("utf-8", "surrogateescape")


def _base(ws: Workspace, args: list[str]) -> str:
    return baseline_git(ws.session_dir, args).stdout.decode("utf-8", "surrogateescape")


def _history_repo(tmp_path: Path) -> tuple[Path, str]:
    """A project whose history once held a secret that is no longer in any file."""
    repo = new_repo(tmp_path / "orig")
    (repo / "old-secret.txt").write_bytes(SECRET)
    (repo / "a.txt").write_text("a\n")
    git(["add", "-A"], cwd=repo)
    commit(repo, "with a secret")
    secret_blob = git(["rev-parse", "HEAD:old-secret.txt"], cwd=repo).stdout.decode().strip()
    (repo / "old-secret.txt").unlink()
    git(["add", "-A"], cwd=repo)
    commit(repo, "secret removed")
    return repo, secret_blob


# --- What the two repositories hold ---------------------------------------------------------------


def test_both_repositories_hold_exactly_the_copied_tree(tmp_path: Path) -> None:
    # Covers: FR-WS-007, ADR-0004
    repo = build_sample(tmp_path / "s")
    ws = _workspace(repo, tmp_path, replace(Policy(), include=("build/",)))
    base, agent = create_repositories(ws.session_dir)
    copied = sorted(fp.path for fp in ws.fingerprints)
    listed = _base(ws, ["ls-tree", "-r", "-z", "--name-only", "HEAD"]).split("\0")[:-1]
    assert sorted(listed) == copied  # includes build/out.o, ignored but included
    assert _base(ws, ["rev-parse", "HEAD^{tree}"]) == _agent(ws, ["rev-parse", "HEAD^{tree}"])
    assert _agent(ws, ["rev-list", "--count", "HEAD"]).strip() == "1"
    assert _agent(ws, ["rev-parse", "HEAD"]).strip() == agent
    assert _base(ws, ["rev-parse", "HEAD"]).strip() == base
    modes = _base(ws, ["ls-tree", "HEAD", "link_in"])
    assert modes.startswith("120000 ")  # a symlink stays a link


def test_identities_branch_and_no_templates(tmp_path: Path) -> None:
    # Covers: FR-WS-007 (part)
    ws = _workspace(build_sample(tmp_path / "s"), tmp_path)
    create_repositories(ws.session_dir)
    author = "ProjectFence <projectfence@localhost.invalid> | ProjectFence baseline"
    assert _agent(ws, ["log", "-1", "--format=%an <%ae> | %s"]).strip() == author
    assert _base(ws, ["log", "-1", "--format=%an <%ae> | %s"]).strip() == author
    assert _agent(ws, ["symbolic-ref", "HEAD"]).strip() == "refs/heads/main"
    assert _agent(ws, ["config", "user.name"]).strip() == "Claude"
    assert _agent(ws, ["config", "user.email"]).strip() == "claude@projectfence.invalid"
    assert not (ws.path / ".git" / "hooks").exists()
    assert not (ws.session_dir / "baseline" / "hooks").exists()


def test_the_baseline_is_private_and_outside_the_workspace(tmp_path: Path) -> None:
    # Covers: ADR-0004, TH-24 (part)
    ws = _workspace(build_sample(tmp_path / "s"), tmp_path)
    create_repositories(ws.session_dir)
    baseline = ws.session_dir / "baseline"
    assert not inside(ws.path, baseline)
    assert stat.S_IMODE(baseline.stat().st_mode) == 0o700
    assert _base(ws, ["status", "--porcelain", "--untracked-files=all"]) == ""  # .git not seen


def test_an_empty_copy_still_gets_both_commits(tmp_path: Path) -> None:
    # Covers: FR-WS-007
    ws = _workspace(new_repo(tmp_path / "empty"), tmp_path)
    create_repositories(ws.session_dir)
    assert _agent(ws, ["rev-list", "--count", "HEAD"]).strip() == "1"


# --- No history from the original (TH-03) ---------------------------------------------------------


def test_no_history_of_the_original_reaches_the_workspace(tmp_path: Path) -> None:
    # Covers: FR-WS-004, TH-03
    repo, secret_blob = _history_repo(tmp_path)
    original_head = git(["rev-parse", "HEAD"], cwd=repo).stdout.decode().strip()
    ws = _workspace(repo, tmp_path)
    create_repositories(ws.session_dir)
    for git_dir in (ws.path / ".git", ws.session_dir / "baseline"):
        for obj in (secret_blob, original_head):
            found = git(["cat-file", "-e", obj], cwd=ws.session_dir, git_dir=git_dir, check=False)
            assert not found.ok
    refs = _agent(ws, ["for-each-ref", "--format=%(refname)"]).split()
    assert refs == ["refs/heads/main"]
    for path in ws.path.rglob("*"):
        if path.is_file() and not path.is_symlink():
            assert SECRET not in path.read_bytes()


# --- The workspace's .git cannot reach the baseline -----------------------------------------------


def test_planted_settings_in_the_workspace_do_not_affect_the_baseline(tmp_path: Path) -> None:
    # Covers: ADR-0004, TH-11 (part), TH-12 (part), NFR-SEC-008 (part)
    ws = _workspace(build_sample(tmp_path / "s"), tmp_path)
    create_repositories(ws.session_dir)
    head = _base(ws, ["rev-parse", "HEAD"])
    config_before = (ws.session_dir / "baseline" / "config").read_bytes()
    marker = tmp_path / "PWNED"
    evil = tmp_path / "evil.sh"
    evil.write_text(f"#!/bin/sh\ntouch {marker}\ncat\n")
    evil.chmod(0o755)
    agent_git = ws.path / ".git"
    for key, value in (
        ("core.fsmonitor", str(evil)),
        ("core.hooksPath", str(tmp_path)),
        ("core.pager", str(evil)),
        ("filter.evil.clean", str(evil)),
        ("filter.evil.smudge", str(evil)),
        ("diff.evil.textconv", str(evil)),
        ("core.excludesFile", str(tmp_path / "hide")),
    ):
        git(["config", key, value], cwd=ws.session_dir, git_dir=agent_git)
    (tmp_path / "hide").write_text("*.txt\n")
    (agent_git / "info").mkdir(exist_ok=True)
    (agent_git / "info" / "exclude").write_text("*\n")
    (agent_git / "info" / "attributes").write_text("* filter=evil diff=evil\n")
    # "-diff" would show the change as "Binary files differ" and hide it from review (TH-12).
    (ws.path / ".gitattributes").write_text("* filter=evil diff=evil\na.txt -diff\n")
    (agent_git / "hooks").mkdir()
    for hook in ("post-index-change", "reference-transaction", "pre-commit"):
        (agent_git / "hooks" / hook).write_text(f"#!/bin/sh\ntouch {marker}\n")
        (agent_git / "hooks" / hook).chmod(0o755)
    (ws.path / "a.txt").write_text("changed by the agent\n")

    status = _base(ws, ["status", "--porcelain", "-z"]).split("\0")[:-1]
    assert sorted(status) == [" M .gitattributes", " M a.txt"]  # nothing hidden
    diff = _base(ws, ["diff", "HEAD", "--", "a.txt"])
    assert "+changed by the agent" in diff  # no textconv, no filter
    assert not marker.exists()
    assert _base(ws, ["rev-parse", "HEAD"]) == head
    assert (ws.session_dir / "baseline" / "config").read_bytes() == config_before


# --- The guarded config option of git() -----------------------------------------------------------


@pytest.mark.parametrize(
    "setting",
    [
        "core.hooksPath=/tmp/x",
        "CORE.fsmonitor=x",
        "protocol.allow=always",
        "protocol.file.allow=always",
        "gc.auto=1",
        "maintenance.auto=true",
        "commit.gpgSign=true",
        "tag.gpgsign=true",
        "user.name",  # no value
    ],
)
def test_git_config_option_cannot_undo_the_hardening(tmp_path: Path, setting: str) -> None:
    # Covers: NFR-SEC-004 (part), TH-11 (part)
    with pytest.raises(ValueError):
        git(["status"], cwd=tmp_path, config=[setting])


def test_git_config_option_takes_a_list_and_works(tmp_path: Path) -> None:
    # Covers: FR-WS-007 (helper)
    with pytest.raises(TypeError):
        git(["status"], cwd=tmp_path, config="user.name=x")
    repo = new_repo(tmp_path / "r")
    out = git(["config", "user.name"], cwd=repo, config=["user.name=Someone"])
    assert out.stdout.decode().strip() == "Someone"
    assert os.path.isdir(repo / ".git")
