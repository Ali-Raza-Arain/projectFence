"""The trusted baseline and the agent's repository (ARCHITECTURE § 4.3 step 4, ADR-0004; FR-WS-004,
FR-WS-007, TH-03). The recipe is the one proven in the T0.6 spike.

- **Baseline:** ``<session>/baseline/`` is ProjectFence's own bare git folder, outside the
  workspace and never seen by the sandbox. It is used with ``--work-tree=<session>/workspace``
  and the workspace's attributes neutralized, so nothing in the workspace (``.gitattributes``,
  and later the agent's ``.git``) changes what it records (``baseline_git``).
- **Agent repository:** a fresh ``workspace/.git`` with one commit of the copied tree, on
  ``main``, and an identity for the agent's own commits (owner decisions 2026-12-04). The
  original ``.git`` is never copied (the copy plan never lists it), so no history comes along.
- Both use ``add --all --force``: the copied ``.gitignore`` must not leave out the ignored files
  that ``include`` asked for. ``init --template=`` copies no template (hook samples,
  ``info/exclude``). The first commit's author is ProjectFence, never a person.
"""

import os
from collections.abc import Sequence
from pathlib import Path

from projectfence.system.git import git
from projectfence.system.run import Result

BASELINE = "baseline"
WORKSPACE = "workspace"
BRANCH = "main"
MESSAGE = "ProjectFence baseline"
AUTHOR = ("user.name=ProjectFence", "user.email=projectfence@localhost.invalid")
AGENT_NAME = "Claude"
AGENT_EMAIL = "claude@projectfence.invalid"
TIMEOUT = 600.0  # 50,000 files took about 5 s in the T0.6 spike


def _tree_git(
    git_dir: Path,
    work_tree: Path,
    args: Sequence[str],
    config: Sequence[str] = (),
    index_file: Path | None = None,
    input: bytes | None = None,
) -> Result:
    """Hardened git on ``git_dir`` with ``work_tree``, attributes neutralized, run from a folder
    that is not a project (the session folder)."""
    return git(
        args,
        cwd=work_tree.parent,
        git_dir=git_dir,
        work_tree=work_tree,
        index_file=index_file,
        input=input,
        neutralize_attributes=True,
        config=config,
        timeout=TIMEOUT,
    )


def baseline_git(
    session_dir: Path,
    args: Sequence[str],
    *,
    index_file: Path | None = None,
    input: bytes | None = None,
) -> Result:
    """Run hardened git on the baseline, with the workspace as the work tree, attributes
    neutralized. The workspace's own ``.git`` is never read. The change set passes its own
    ``index_file`` (T5.1)."""
    return _tree_git(
        session_dir / BASELINE, session_dir / WORKSPACE, args, index_file=index_file, input=input
    )


def _commit_all(git_dir: Path, work_tree: Path) -> str:
    """Stage everything in ``work_tree`` (ignored files too) and make the first commit."""
    _tree_git(git_dir, work_tree, ["add", "--all", "--force"])
    _tree_git(
        git_dir,
        work_tree,
        ["commit", "-q", "--allow-empty", "--no-verify", "-m", MESSAGE],
        config=AUTHOR,
    )
    head = _tree_git(git_dir, work_tree, ["rev-parse", "--verify", "HEAD"])
    return head.stdout.decode("ascii").strip()


def create_baseline(session_dir: Path) -> str:
    """Create ``<session>/baseline`` (0700) holding the copied tree. Returns the commit ID."""
    baseline = session_dir / BASELINE
    os.mkdir(baseline, 0o700)  # never wider than 0700; the session folder is 0700 as well
    git(["init", "-q", "--bare", "--template=", "-b", BRANCH, str(baseline)], cwd=session_dir)
    return _commit_all(baseline, session_dir / WORKSPACE)


def create_agent_repository(workspace: Path) -> str:
    """Create ``workspace/.git`` with one commit of the copied tree. Returns the commit ID."""
    git_dir = workspace / ".git"
    git(["init", "-q", "--template=", "-b", BRANCH, str(workspace)], cwd=workspace.parent)
    git(["config", "user.name", AGENT_NAME], cwd=workspace.parent, git_dir=git_dir)
    git(["config", "user.email", AGENT_EMAIL], cwd=workspace.parent, git_dir=git_dir)
    return _commit_all(git_dir, workspace)


def create_repositories(session_dir: Path) -> tuple[str, str]:
    """The baseline first, while the workspace holds only the copy; then the agent's repository.

    Both commits hold the same tree. Returns (baseline commit, agent commit).
    """
    base = create_baseline(session_dir)
    agent = create_agent_repository(session_dir / WORKSPACE)
    return base, agent
