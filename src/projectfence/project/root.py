"""Find the project root: the top-level folder of the git repository around a folder (FR-WS-001).

Git is asked through the hardened wrapper (``system.git``), so no setting of the user or of the
repository can run code. Anything git cannot answer, such as a folder outside any repository, a
bare repository or a ``.git`` folder, is a project error (exit 4). The answer must be a real
folder that contains the starting folder; a work tree that lies elsewhere is refused too.
"""

import os
from pathlib import Path

from projectfence.errors import Category, ProjectFenceError
from projectfence.system.git import git
from projectfence.system.paths import inside

TIMEOUT = 30.0

NOT_A_REPOSITORY = "the current folder is not inside a git repository"
NOT_A_REPOSITORY_FIX = (
    "run the command inside your project's git repository, or create one with 'git init'"
)


def _not_a_repository() -> ProjectFenceError:
    return ProjectFenceError(NOT_A_REPOSITORY, NOT_A_REPOSITORY_FIX, Category.PROJECT)


def current_folder() -> Path:
    """The current folder, as a real path. A folder that was deleted meanwhile is exit 4."""
    try:
        return Path(os.path.realpath(os.getcwd()))
    except OSError:
        raise ProjectFenceError(
            "the current folder cannot be read; it may have been deleted",
            "change to your project's folder and run the command again",
            Category.PROJECT,
        ) from None


def find_root(start: Path) -> Path:
    """The real path of the top-level folder of the git work tree that contains ``start``."""
    result = git(
        ["rev-parse", "--show-toplevel"],
        cwd=start,
        check=False,
        timeout=TIMEOUT,
        category=Category.PROJECT,
    )
    # git prints the path and one newline. The path itself may hold newlines, so strip only one.
    out = result.stdout
    if not result.ok or not out.startswith(b"/") or not out.endswith(b"\n") or b"\0" in out:
        raise _not_a_repository()
    root = Path(os.path.realpath(os.fsdecode(out[:-1])))
    if not root.is_dir() or not inside(root, start):
        raise _not_a_repository()
    return root
