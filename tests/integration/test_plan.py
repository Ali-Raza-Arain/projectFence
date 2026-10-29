"""T2.6: the copy plan on the builder's sample repository, with a real policy file (real git)."""

from pathlib import Path

from projectfence.policy import FILE_NAME, load
from projectfence.project import inspect
from projectfence.workspace import make_plan
from support.repos import BAD_UTF8_NAME, NEWLINE_NAME, SAMPLE_WARNINGS, build_sample

POLICY = """\
version: 1
read_only: ["dir/"]
include: ["build/", "vendor/"]
"""

EXPECTED = [
    (".gitattributes", "copy", None),
    (".gitignore", "copy", None),
    (".gitmodules", "copy", None),
    (FILE_NAME, "skip", "the policy file"),
    ("a.txt", "copy", None),
    (BAD_UTF8_NAME, "copy", None),
    ("big.bin", "copy", None),
    ("build/out.o", "copy", None),  # ignored, included
    ("changed.txt", "copy", None),
    ("deleted.txt", "skip", "not on disk"),
    ("dir/x.txt", "copy read-only", None),
    ("link_abs", "skip", "symlink pointing outside the project"),
    ("link_back", "skip", "symlink pointing outside the project"),
    ("link_dangling", "copy", None),
    ("link_in", "copy", None),
    ("link_out", "skip", "symlink pointing outside the project"),
    (NEWLINE_NAME, "copy", None),
    ("pipe", "skip", "special file"),
    ("sub/lib.py", "copy read-only", None),
    ("untracked.txt", "copy", None),
]


def test_the_sample_repository_gets_the_exact_plan_and_warnings(tmp_path: Path) -> None:
    # Covers: FR-POL-008, FR-POL-010, FR-WS-003, FR-WS-009, FR-WS-010; D38
    repo = build_sample(tmp_path)
    (repo / FILE_NAME).write_text(POLICY)
    result = make_plan(inspect(repo), load(repo))
    rows = [
        (d.item.path, d.action.value, d.reason.value if d.reason else None)
        for d in result.decisions
    ]
    assert rows == EXPECTED
    nested = "vendor/dep is a separate git repository inside the project and is not copied"
    expected = list(SAMPLE_WARNINGS)
    expected.insert(expected.index(SAMPLE_WARNINGS[2]) + 1, nested)
    assert [w.text for w in result.warnings()] == expected
