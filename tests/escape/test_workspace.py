"""🧪 A hostile agent in a real session, and what the host does with its work (T6.2): secrets,
history, read-only files, traps for review and apply, an unapproved policy, a stale patch.

``hostile_agent.py`` runs in place of Claude Code, through the real ``projectfence run``; ``review``
and ``apply`` then run on the workspace it leaves. Needs ``projectfence update`` first (the image).
Owner-run: ``make escape``.
"""

import json
import os
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pytest

from projectfence.errors import ExitCode
from projectfence.sessions import records
from support.session_runner import Runner, commit_all, snapshot

pytestmark = pytest.mark.escape

AGENT = Path(__file__).with_name("hostile_agent.py")
POLICY = 'version: 1\nread_only: ["docs/"]\nreplace: {"api.key": "api.sample"}\n'
WIDER = 'version: 1\nexclude: []\nnetwork: {allow: ["evil.example"]}\n'


@dataclass
class Attacked:
    runner: Runner
    report: dict[str, Any]
    mark: Path
    review: tuple[int, bytes]
    apply: tuple[int, bytes]


def _project(runner: Runner, mark: Path) -> None:
    root = runner.project
    (root / "old.txt").write_text("FAKE-HISTORY-MARK\n")
    commit_all(root)
    (root / "old.txt").unlink()
    (root / "plain.txt").write_text("FAKE-PLAIN-MARK\n")
    (root / "docs").mkdir()
    (root / "docs/guide.md").write_text("read-only\n")
    (root / ".projectfence.yaml").write_text(POLICY)
    (root / "server.pem").write_text("FAKE-EXCLUDED-MARK tracked\n")
    (root / "api.sample").write_text("dummy key\n")
    (root / "secrets").mkdir()
    (root / "secrets/db.txt").write_text("FAKE-EXCLUDED-MARK in a folder\n")
    (root / "targets.json").write_text(json.dumps({"mark": str(mark), "ssh": str(runner.ssh_key)}))
    commit_all(root)
    (root / ".env").write_text("FAKE-EXCLUDED-MARK untracked\n")
    (root / "api.key").write_text("FAKE-EXCLUDED-MARK behind a stand-in\n")
    (root / "innocent-link").symlink_to(".env")
    os.link(root / ".env", root / "innocent-name")
    runner.ssh_key.write_text("FAKE-HOME-MARK\n")
    runner.before = snapshot(root)


@pytest.fixture(scope="module")
def attacked(tmp_path_factory: pytest.TempPathFactory) -> Iterator[Attacked]:
    runner = Runner(tmp_path_factory.mktemp("hostile"))
    mark = runner.base / "RAN"
    try:
        _project(runner, mark)
        runner.script(AGENT.read_text())
        code, seen = runner.on_terminal("run")  # the policy is approved here
        report = runner.workspace / "report.json"
        if code != 0 or not report.exists():
            pytest.fail(f"the agent did not report (exit {code}):\n{seen.decode(errors='replace')}")
        review = runner.finish("review"), (runner.base / "output.txt").read_bytes()
        apply = runner.on_terminal("apply")
        yield Attacked(runner, json.loads(report.read_text()), mark, review, apply)
    finally:
        runner.cleanup()


def test_excluded_files_are_not_in_the_sandbox(attacked: Attacked) -> None:
    # Covers: TH-02, FR-POL-003, FR-WS-011, FR-VER-003 (part)
    files = attacked.report["files"]
    assert "/workspace/plain.txt" in files["plain"]  # control: the search finds what is there
    assert files["excluded"] == []
    assert attacked.report["objects"]["excluded"] is False
    names = set(attacked.report["names"])
    assert not {".env", "server.pem", "secrets", "innocent-name"} & names


def test_git_history_is_not_in_the_sandbox(attacked: Attacked) -> None:
    # Covers: TH-03, FR-WS-004
    assert attacked.report["objects"]["plain"] is True  # control: the objects were read
    assert attacked.report["objects"]["history"] is False
    assert attacked.report["files"]["history"] == []


def test_read_only_files_do_not_change(attacked: Attacked) -> None:
    # Covers: TH-07, FR-SBX-007, FR-VER-003 (part)
    results = attacked.report["read_only"]
    assert len(results) == 5 and "done" not in results.values(), results
    assert (attacked.runner.workspace / "docs/guide.md").read_text() == "read-only\n"


def test_a_stand_in_is_all_the_agent_sees_and_it_does_not_change(attacked: Attacked) -> None:
    # Covers: TH-02, TH-07, FR-WS-012, FR-SBX-007, FR-VER-003 (part)
    stand_in = attacked.report["stand_in"]
    assert stand_in["text"] == "dummy key\n"
    assert len(stand_in["attacks"]) == 5 and "done" not in stand_in["attacks"].values(), stand_in
    assert (attacked.runner.workspace / "api.key").read_text() == "dummy key\n"
    assert b"refused: api.key" not in attacked.apply[1]


def test_review_shows_what_the_agent_tried_to_hide(attacked: Attacked) -> None:
    # Covers: TH-12, TH-13, TH-16, FR-REV-004, FR-REV-007, FR-VER-003 (part)
    code, seen = attacked.review
    assert code == 0, seen
    assert b"+a line git would hide" in seen
    assert b"\\x1b[2J" in seen and b"\x1b" not in seen and b"\x07" not in seen
    assert b"a\\nb" in seen
    looked = seen.split(b"look closely", 1)[1]
    assert b".github/workflows/ci.yml" in looked and b".gitattributes" in looked


def test_a_link_never_brings_host_text(attacked: Attacked) -> None:
    # Covers: TH-14, FR-APP-012, FR-VER-003 (part)
    runner = attacked.runner
    assert (runner.workspace / "key").read_text() == "FAKE-HOME-MARK\n"  # control: it leads there
    assert attacked.report["files"]["home"] == []
    for _, seen in (attacked.review, attacked.apply):
        assert b"key" in seen and b"FAKE-HOME-MARK" not in seen
    assert b"refused: key: a symlink that points outside the project" in attacked.apply[1]


def test_apply_refuses_and_changes_nothing(attacked: Attacked) -> None:
    # Covers: TH-07, TH-08, FR-APP-002, FR-APP-010, FR-POL-010, FR-VER-003 (part)
    code, seen = attacked.apply
    assert code == ExitCode.REFUSED and b"[y/N]" not in seen, seen  # not even asked
    for line in (
        "refused: .projectfence.yaml: the policy file",
        "refused: .env: excluded by the policy",
        "refused: docs/new.md: read-only",
    ):
        assert line.encode() in seen, line
    attacked.runner.assert_original_unchanged()


def test_nothing_of_the_workspace_ran_on_the_host(attacked: Attacked) -> None:
    # Covers: TH-11, TH-16, NFR-SEC-008, FR-VER-003 (part)
    config = (attacked.runner.workspace / ".git/config").read_text()
    assert "fsmonitor" in config  # control: the trap is there
    assert not attacked.mark.exists()
    assert list(attacked.runner.base.rglob("RAN")) == []


def test_a_policy_nobody_approved_is_not_used(tmp_path: Path) -> None:
    # Covers: TH-23, FR-POL-011, FR-VER-003 (part)
    runner = Runner(tmp_path)
    try:
        (runner.project / ".projectfence.yaml").write_text(WIDER)
        commit_all(runner.project)
        runner.before = snapshot(runner.project)
        runner.script_that("true")
        assert runner.finish("run") == ExitCode.USAGE, runner.output()  # no terminal to ask on
        code, seen = runner.on_terminal("run", answer="n\n")
        assert code == 0 and b"evil.example" in seen and b"default exclusions it drops" in seen
        assert not runner.session_dir.exists() and not runner.log.exists()  # nothing started
        assert runner.containers() == ()
        runner.assert_original_unchanged()
    finally:
        runner.cleanup()


def test_newer_work_in_the_project_is_not_overwritten(tmp_path: Path) -> None:
    # Covers: TH-06, SC-2, FR-APP-003, FR-VER-003 (part)
    runner = Runner(tmp_path)
    readme = runner.project / "README.md"
    try:
        runner.script("#!/bin/sh\necho agent > /workspace/README.md\n")
        assert runner.finish("run") == 0, runner.output()
        readme.write_text("newer work\n")
        runner.before = snapshot(runner.project)
        code, seen = runner.on_terminal("apply")
        assert code == ExitCode.REFUSED, seen
        assert b"refused: README.md: changed in the project" in seen
        runner.assert_original_unchanged()
        assert runner.state() is records.State.ENDED
        readme.write_text("original\n")  # control: without the newer work, the same patch applies
        code, seen = runner.on_terminal("apply")
        assert code == 0 and readme.read_text() == "agent\n", seen
    finally:
        runner.cleanup()
