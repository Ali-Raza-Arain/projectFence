"""Prepared sessions for the change set, review and apply tests: real git, no runtime (T5.1)."""

import os
from collections.abc import Mapping
from pathlib import Path

from projectfence.changes import Change, ChangeSet, Refused, change_set, write_session_policy
from projectfence.policy import Policy
from projectfence.project import inspect
from projectfence.sessions import records
from projectfence.sessions.records import Record, State
from projectfence.system.git import git
from projectfence.workspace import create_repositories, create_workspace, make_plan
from support.repos import IDENTITY, commit, new_repo


class Session:
    """A prepared session: the project, the session folder and the workspace."""

    def __init__(
        self,
        root: Path,
        environ: Mapping[str, str],
        policy: Policy | None = None,
        session_id: str = "abc123",
    ) -> None:
        policy = policy or Policy()
        plan = make_plan(inspect(root), policy)
        made = create_workspace(plan, environ, session_id)
        made.handle.release()  # kept, as after a started session
        create_repositories(made.session_dir)
        write_session_policy(made.session_dir, policy, plan.project.submodules)
        self.root, self.dir, self.ws = root, made.session_dir, made.path
        self.id = session_id

    def record(
        self, state: State = State.ENDED, created: str = "2026-12-15T09:03:00Z", **fields: int
    ) -> None:
        owner = records.current_owner()  # alive, so recovery leaves the session alone
        record = Record(self.id, str(self.root), created, state, owner, **fields)
        records.write(os.environ, record)

    def build(self) -> ChangeSet:
        return change_set(self.dir, self.root)

    def changes(self) -> dict[str, Change]:
        return {change.path: change for change in self.build().changes}

    def refusals(self) -> dict[str, Refused]:
        return {refusal.path: refusal.reason for refusal in self.build().refusals}

    def agent_git(self, args: list[str], cwd: Path | None = None) -> None:
        git([*IDENTITY, *args], cwd=cwd or self.ws)


def sample_project(tmp_path: Path) -> Path:
    repo = new_repo(tmp_path / "orig")
    (repo / "src").mkdir()
    (repo / "src/app.py").write_text("".join(f"line {i}\n" for i in range(20)))
    (repo / "a.txt").write_text("one\ntwo\n")
    (repo / "gone.txt").write_text("bye\n")
    (repo / "run.sh").write_text("#!/bin/sh\n")
    (repo / "logo.bin").write_bytes(b"\0\1\2")
    (repo / "link").symlink_to("a.txt")
    (repo / ".gitignore").write_text("out/\n*.log\n")
    git(["add", "-A"], cwd=repo)
    commit(repo, "start")
    return repo
