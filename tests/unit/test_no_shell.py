"""T1.5: the build fails if any module other than system/run.py starts programs, or uses a shell."""

from pathlib import Path

import pytest

from support.no_shell import find_violations

SRC = Path(__file__).resolve().parents[2] / "src" / "projectfence"
RUNNER = SRC / "system" / "run.py"


def test_only_the_runner_starts_programs_and_nothing_uses_a_shell() -> None:
    # Covers: NFR-SEC-004, TH-16 (golden rule 5)
    files = sorted(SRC.rglob("*.py"))
    assert RUNNER in files
    violations = []
    for path in files:
        violations += find_violations(
            path.read_text(encoding="utf-8"),
            str(path.relative_to(SRC.parent)),
            may_start_programs=path == RUNNER,
        )
    assert violations == []


@pytest.mark.parametrize(
    "snippet",
    [
        "import subprocess",
        "import subprocess as sp",
        "from subprocess import run",
        "import pty",
        "import os\nos.system('ls')",
        "import os\nos.popen('ls')",
        "import os\nos.execv('/bin/ls', ['ls'])",
        "import os\nos.execvpe('ls', ['ls'], {})",
        "import os\nos.spawnv(os.P_WAIT, '/bin/ls', ['ls'])",
        "import os\nos.posix_spawn('/bin/ls', ['ls'], {})",
        "import os\nos.fork()",
        "import os\nlauncher = os.system",
        "from os import system",
        "import asyncio\nasyncio.create_subprocess_exec('ls')",
        "from asyncio import create_subprocess_shell",
        "__import__('subprocess')",
        "import importlib\nimportlib.import_module('subprocess')",
        "run(['ls'], shell=True)",
        "run(['ls'], shell=flag)",
    ],
)
def test_the_check_catches_each_way_of_starting_a_program(snippet: str) -> None:
    # Covers: NFR-SEC-004. The check itself must fail on each pattern (golden rule 9).
    assert find_violations(snippet, "planted.py", may_start_programs=False)


def test_the_runner_may_import_subprocess_but_never_use_a_shell() -> None:
    # Covers: NFR-SEC-004
    assert find_violations("import subprocess", "run.py", may_start_programs=True) == []
    assert find_violations("f(['ls'], shell=True)", "run.py", may_start_programs=True)
    assert find_violations("f(['ls'], shell=False)", "run.py", may_start_programs=True) == []
