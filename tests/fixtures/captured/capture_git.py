"""Capture the git output the project inspector parses (T2.5). Run from the repository root:

    .venv/bin/python tests/fixtures/captured/capture_git.py

It builds the sample repository (``tests/support/repos.py``) in a temporary folder, runs each
command the inspector runs (hardened, ``system.git``) and writes the raw stdout to
``tests/fixtures/captured/git-<version>/<name>.out``. The outputs hold relative paths only.
"""

import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1]))  # tests/, for support.repos

from projectfence.system.git import git, nul_separated  # noqa: E402
from support.repos import build_sample  # noqa: E402

COMMANDS = {
    "ls-files-stage": ["ls-files", "-z", "--stage"],
    "ls-files-stage-recurse": ["ls-files", "-z", "--stage", "--recurse-submodules"],
    "ls-files-others": ["ls-files", "-z", "--others", "--exclude-standard"],
    "ls-files-ignored": ["ls-files", "-z", "--others", "--ignored", "--exclude-standard"],
    "status": ["status", "-z", "--porcelain=v1", "--ignore-submodules=none"],
    "check-attr-filter": ["check-attr", "-z", "--stdin", "filter"],
}
ATTR_INPUT = ["big.bin", "a.txt", "dir/x.txt"]


def main() -> None:
    version = git(["--version"]).stdout.decode().split()[-1]
    out_dir = HERE / f"git-{version}"
    out_dir.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory() as tmp:
        repo = build_sample(Path(tmp))
        for name, args in COMMANDS.items():
            data = nul_separated(ATTR_INPUT) if name == "check-attr-filter" else None
            result = git(args, cwd=repo, input=data)
            (out_dir / f"{name}.out").write_bytes(result.stdout)
            print(f"{name}: {len(result.stdout)} bytes")


if __name__ == "__main__":
    main()
