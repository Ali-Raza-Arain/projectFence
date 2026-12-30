"""T7.1: the ``replace`` key of the policy (POLICY_SPEC § 5.1, D68)."""

from pathlib import Path

import pytest

from projectfence.policy import FILE_NAME, Policy, PolicyError, Problem, load, parse

HEAD = "version: 1\nreplace:\n"


def _problems(text: str) -> list[Problem]:
    with pytest.raises(PolicyError) as caught:
        parse(text, host_cpus=4, host_top="home")
    return list(caught.value.problems)


def test_replacements_are_read_in_the_order_of_the_file() -> None:
    # Covers: FR-POL-004
    text = HEAD + '  "api/.env": ".env.example"\n  ".env": "config/dev env"\n'
    policy = parse(text, host_cpus=4, host_top="home")
    assert policy.replacements == (("api/.env", ".env.example"), (".env", "config/dev env"))
    assert policy.exclude == Policy().exclude  # the default exclusions still apply


@pytest.mark.parametrize("text", ["version: 1\n", "version: 1\nreplace: {}\n"])
def test_without_entries_nothing_is_replaced(text: str) -> None:
    # Covers: FR-POL-004
    assert parse(text, host_cpus=4, host_top="home").replacements == ()


def test_the_exclude_list_may_come_after_replace() -> None:
    # Covers: FR-POL-004
    text = 'version: 1\nreplace: {"conf/db": "conf/db.sample"}\nexclude: ["conf/db"]\n'
    assert parse(text, host_cpus=4, host_top=None).replacements == (("conf/db", "conf/db.sample"),)


BAD_PATHS = [
    # (id, path as YAML, message part)
    ("empty", '""', "path is empty"),
    ("star", '".env*"', "not a pattern"),
    ("question", '".en?"', "not a pattern"),
    ("class", '".en[v]"', "not a pattern"),
    ("negation", '"!.env"', "not a pattern"),
    ("absolute", '"/etc/passwd"', "relative to the project root"),
    ("root-anchor", '"/.env"', "relative to the project root"),
    ("home", '"~/.env"', "relative to the project root"),
    ("dot-dot", '"../.env"', "'..'"),
    ("inner-dot-dot", '"a/../.env"', "'..'"),
    ("dot", '"./.env"', "'.' segment"),
    ("double-slash", '"a//.env"', "'.' segment"),
    ("folder", '"secrets/"', "not a folder"),
    ("backslash", "'a\\.env'", "backslash"),
    ("nul", '".env\\0"', "control characters"),
    ("newline", '".env\\n"', "control characters"),
    ("surrogate", '".env\\ud800"', "not valid text"),
    ("git", '".git/config"', ".git"),
    ("git-case", '"sub/.GIT/config"', ".git"),
]


@pytest.mark.parametrize(
    ("bad", "message"), [r[1:] for r in BAD_PATHS], ids=[r[0] for r in BAD_PATHS]
)
@pytest.mark.parametrize("side", ["replaced", "stand-in"])
def test_only_plain_paths_inside_the_project_are_accepted(
    bad: str, message: str, side: str
) -> None:
    # Covers: FR-POL-005, FR-POL-009, TH-15 (part)
    entry = f'{bad}: ".env.example"' if side == "replaced" else f'".env": {bad}'
    problems = _problems(f"{HEAD}  {entry}\n")
    assert len(problems) == 1, problems
    assert problems[0].path.startswith("replace[")
    assert message in problems[0].message
    assert problems[0].line == 3
    assert problems[0].fix


RULES = [
    # (id, text after "version: 1", key path, message part, line)
    ("not-a-mapping", "replace: [.env]\n", "replace", "expected a mapping", 2),
    ("tagged", 'replace: !x {".env": "a"}\n', "replace", "expected a mapping", 2),
    ("null", "replace:\n", "replace", "expected a mapping", 2),
    ("key-not-text", 'replace:\n  1: "a"\n', "replace", "every key must be text", 3),
    ("value-not-text", "replace:\n  .env: 1\n", "replace[.env]", "expected a path", 3),
    ("value-list", "replace:\n  .env: [a]\n", "replace[.env]", "expected a path", 3),
    ("twice", "replace:\n  .env: a\n  .env: b\n", "replace[.env]", "appears twice", 4),
    ("alias", "replace:\n  .env: &x a\n  b.key: *x\n", "replace[b.key]", "aliases", 4),
    ("whole-alias", "limits: &x {}\nreplace: *x\n", "replace", "aliases", 3),
    ("not-excluded", "replace:\n  src/a.py: a\n", "replace[src/a.py]", "is not excluded", 3),
    ("dropped", "exclude: []\nreplace:\n  .env: a\n", "replace[.env]", "is not excluded", 4),
    ("itself", "replace:\n  .env: .env\n", "replace[.env]", "stand in for itself", 3),
    (
        "nested",
        "replace:\n  secrets/a: x\n  secrets/a/b/c: x\n",
        "replace[secrets/a/b/c]",
        "inside another replaced path",
        4,
    ),
    (
        "policy-file",
        f"replace:\n  {FILE_NAME}: a\n",
        f"replace[{FILE_NAME}]",
        "policy file cannot",
        3,
    ),
    ("policy-source", f"replace:\n  .env: {FILE_NAME}\n", "replace[.env]", "policy file cannot", 3),
]


@pytest.mark.parametrize(
    ("text", "path", "message", "line"), [r[1:] for r in RULES], ids=[r[0] for r in RULES]
)
def test_each_rule_reports_its_key_path_and_line(
    text: str, path: str, message: str, line: int
) -> None:
    # Covers: FR-POL-005
    problems = _problems("version: 1\n" + text)
    assert len(problems) == 1, problems
    assert (problems[0].path, problems[0].line) == (path, line)
    assert message in problems[0].message
    assert problems[0].fix


def test_a_bad_exclude_list_is_reported_alone() -> None:
    # Covers: FR-POL-005
    problems = _problems('version: 1\nexclude: ["../x"]\nreplace: {".env": "a"}\n')
    assert [problem.path for problem in problems] == ["exclude[0]"]


def test_load_reads_replacements_and_their_digest(tmp_path: Path) -> None:
    # Covers: FR-POL-004, FR-POL-011 (part)
    (tmp_path / FILE_NAME).write_text(HEAD + "  .env: .env.example\n")
    first = load(tmp_path)
    (tmp_path / FILE_NAME).write_text(HEAD + "  .env: .env.test\n")
    second = load(tmp_path)
    assert first.replacements == ((".env", ".env.example"),)
    assert first.digest != second.digest
