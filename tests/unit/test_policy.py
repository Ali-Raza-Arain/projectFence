"""Policy model and loader (T2.1): one table row per rule of POLICY_SPEC § 1, § 2, § 4, § 7, § 8."""

import argparse
import contextlib
import hashlib
import os
import signal
import textwrap
from collections.abc import Iterator
from pathlib import Path

import pytest

import projectfence.cli as cli
from projectfence.cli import main
from projectfence.cli.registry import Command
from projectfence.errors import ExitCode
from projectfence.policy import (
    DEFAULT_EXCLUDE,
    FILE_NAME,
    MAX_BYTES,
    Limits,
    Policy,
    PolicyError,
    Problem,
    load,
    parse,
)

FULL = """\
version: 1
exclude:
  - ".env"
  - "secrets/"
read_only:
  - "docs/adr/"
  - "config/production.json"
include:
  - "vendor/generated/"
network:
  allow:
    - "pypi.org"
limits:
  memory_mib: 2048
  cpus: 1.5
  pids: 512
sandbox:
  image: "docker.io/library/python:3.12"
"""


def _problems(text: str, host_cpus: int = 4) -> list[Problem]:
    with pytest.raises(PolicyError) as caught:
        parse(textwrap.dedent(text), host_cpus=host_cpus, host_top=None)
    return list(caught.value.problems)


@contextlib.contextmanager
def _deadline(seconds: int = 5) -> Iterator[None]:
    """Fail the test instead of hanging (a FIFO, or a parser that blows up)."""

    def _hung(signum: int, frame: object) -> None:
        raise AssertionError("the call hung")

    previous = signal.signal(signal.SIGALRM, _hung)
    signal.alarm(seconds)
    try:
        yield
    finally:
        signal.alarm(0)
        signal.signal(signal.SIGALRM, previous)


def _write(root: Path, data: bytes | str) -> Path:
    path = root / FILE_NAME
    path.write_bytes(data.encode() if isinstance(data, str) else data)
    return path


# --- valid files and defaults (§ 2, § 4, D37) ---------------------------------------------------


def test_no_file_means_the_default_policy(tmp_path: Path) -> None:
    # Covers: FR-POL-004
    policy = load(tmp_path)
    assert policy == Policy()
    assert policy.exclude == (".env", ".env.*", "*.pem", "*.key", "secrets/")
    assert policy.source == "defaults"
    assert policy.limits == Limits(memory_mib=4096, cpus=2, pids=1024)
    assert policy.image is None


def test_a_file_without_exclude_keeps_the_default_exclusions() -> None:
    # Covers: FR-POL-003, FR-POL-004, D37
    policy = parse("version: 1\nread_only: [docs/]\n", host_cpus=4, host_top=None)
    assert policy.exclude == DEFAULT_EXCLUDE
    assert policy.read_only == ("docs/",)
    assert policy.source == "file"


def test_an_empty_exclude_list_means_exactly_that() -> None:
    # Covers: FR-POL-003, D37
    assert parse("version: 1\nexclude: []\n", host_cpus=4, host_top=None).exclude == ()


def test_every_key_of_the_schema_is_read(tmp_path: Path) -> None:
    # Covers: FR-POL-003, FR-POL-005
    _write(tmp_path, FULL)
    policy = load(tmp_path, host_cpus=4)
    assert policy == Policy(
        exclude=(".env", "secrets/"),
        read_only=("docs/adr/", "config/production.json"),
        include=("vendor/generated/",),
        allow=("pypi.org",),
        limits=Limits(memory_mib=2048, cpus=1.5, pids=512),
        image="docker.io/library/python:3.12",
        source="file",
        digest=hashlib.sha256(FULL.encode("utf-8")).hexdigest(),
    )


@pytest.mark.parametrize(
    "image",
    [
        "ubuntu:24.04",
        "docker.io/library/python:3.12",
        "localhost:5000/team/tool_x:v1.2-rc",
        "projectfence-default",
        "busybox@sha256:" + "a" * 64,
    ],
)
def test_image_references_that_are_valid(image: str) -> None:
    # Covers: FR-POL-005 (sandbox.image)
    assert (
        parse(f"version: 1\nsandbox:\n  image: '{image}'\n", host_cpus=4, host_top=None).image
        == image
    )


@pytest.mark.parametrize(
    ("network", "ends"), [("{}", False), ("{on_block: log}", False), ('{on_block: "end"}', True)]
)
def test_on_block_is_off_unless_it_says_end(network: str, ends: bool) -> None:
    # Covers: FR-NET-009, FR-NET-006 (part)
    policy = parse(f"version: 1\nnetwork: {network}\n", host_cpus=4, host_top=None)
    assert policy.end_on_block is ends and Policy().end_on_block is False


# --- one row per validation rule (§ 1, § 2, § 7, § 8) -------------------------------------------

RULES = [
    # (id, text, key path, message part, line)
    ("unknown-key", "version: 1\nwritable: [src/]\n", "", "unknown key 'writable'", 2),
    ("unknown-nested", "version: 1\nnetwork:\n  deny: []\n", "network", "unknown key 'deny'", 3),
    ("missing-version", "exclude: []\n", "", "'version' is missing", 1),
    ("unknown-version", "version: 2\n", "version", "unknown version 2", 1),
    ("quoted-version", "version: '1'\n", "version", "expected a whole number", 1),
    ("bool-version", "version: true\n", "version", "expected a whole number", 1),
    ("list-not-text", "version: 1\nexclude: .env\n", "exclude", "expected a list", 2),
    ("null-list", "version: 1\nexclude:\n", "exclude", "expected a list", 2),
    ("item-number", "version: 1\nexclude:\n  - 12\n", "exclude[0]", "non-empty text", 3),
    ("item-empty", "version: 1\ninclude: ['']\n", "include[0]", "non-empty text", 2),
    ("item-date", "version: 1\nread_only: [2026-01-01]\n", "read_only[0]", "non-empty text", 2),
    (
        "item-bool",
        "version: 1\nnetwork:\n  allow: [yes]\n",
        "network.allow[0]",
        "non-empty text",
        3,
    ),
    (
        "memory-low",
        "version: 1\nlimits:\n  memory_mib: 256\n",
        "limits.memory_mib",
        "at least 512",
        3,
    ),
    ("memory-float", "version: 1\nlimits: {memory_mib: 4096.5}\n", "limits.memory_mib", "whole", 2),
    ("pids-low", "version: 1\nlimits: {pids: 10}\n", "limits.pids", "at least 64", 2),
    ("cpus-zero", "version: 1\nlimits: {cpus: 0}\n", "limits.cpus", "more than 0", 2),
    ("cpus-too-many", "version: 1\nlimits: {cpus: 99}\n", "limits.cpus", "at most 4", 2),
    ("cpus-nan", "version: 1\nlimits: {cpus: .nan}\n", "limits.cpus", "more than 0", 2),
    ("cpus-text", "version: 1\nlimits: {cpus: '2'}\n", "limits.cpus", "expected a number", 2),
    ("on-block-other", "version: 1\nnetwork: {on_block: stop}\n", "network.on_block", "'end'", 2),
    ("on-block-bool", "version: 1\nnetwork: {on_block: yes}\n", "network.on_block", "'end'", 2),
    ("on-block-list", "version: 1\nnetwork: {on_block: [end]}\n", "network.on_block", "'end'", 2),
    ("limits-list", "version: 1\nlimits: [1]\n", "limits", "expected a mapping", 2),
    ("tag-mapping", "version: 1\nlimits: !foo {pids: 64}\n", "limits", "expected a mapping", 2),
    ("image-option", "version: 1\nsandbox: {image: --privileged}\n", "sandbox.image", "image", 2),
    ("image-upper", "version: 1\nsandbox: {image: Ubuntu}\n", "sandbox.image", "image", 2),
    ("image-space", "version: 1\nsandbox: {image: 'a b'}\n", "sandbox.image", "image", 2),
    ("image-number", "version: 1\nsandbox: {image: 3}\n", "sandbox.image", "expected text", 2),
    ("duplicate", "version: 1\nexclude: []\nexclude: [a]\n", "exclude", "appears twice", 3),
    ("alias", "version: 1\nexclude: &x [a]\ninclude: *x\n", "include", "aliases", 3),
    ("alias-item", "version: 1\ninclude: [&a x, *a]\n", "include[1]", "aliases", 2),
    ("tag", "version: 1\nexclude: !!python/object/apply:os.system [x]\n", "exclude", "list", 2),
    ("custom-tag", "version: 1\ninclude: [!secret a]\n", "include[0]", "non-empty text", 2),
    ("key-not-text", "version: 1\n1: x\n", "", "every key must be text", 2),
    ("merge-key", "version: 1\nlimits:\n  <<: {pids: 64}\n", "limits", "key must be text", 3),
    ("top-list", "- version: 1\n", "", "expected a mapping", 1),
    ("empty", "# only a comment\n", "", "the file is empty", None),
    ("syntax", "version: 1\nexclude: [a\n", "", "", 3),
    ("two-documents", "version: 1\n---\nversion: 1\n", "", "", 2),
]


@pytest.mark.parametrize(
    ("text", "path", "message", "line"), [r[1:] for r in RULES], ids=[r[0] for r in RULES]
)
def test_each_rule_reports_its_key_path_and_line(
    text: str, path: str, message: str, line: int | None
) -> None:
    # Covers: FR-POL-005
    problems = _problems(text)
    assert len(problems) == 1, problems
    assert problems[0].path == path
    assert message in problems[0].message
    assert problems[0].line == line
    assert problems[0].fix


def test_all_problems_are_reported_together() -> None:
    # Covers: FR-POL-005 (POLICY_SPEC § 7)
    problems = _problems(
        """\
        version: 1
        writable: [src/]
        read_only:
          - docs/
          - 7
        limits:
          memory_mib: 1
        """
    )
    assert [(p.path, p.line) for p in problems] == [
        ("", 2),
        ("read_only[1]", 5),
        ("limits.memory_mib", 7),
    ]


def test_the_messages_follow_the_spec_format() -> None:
    # Covers: FR-POL-005 (POLICY_SPEC § 7)
    error = PolicyError(_problems("version: 1\nwritable: []\n") + _problems("exclude: []\n"))
    assert error.reports() == [
        (
            ".projectfence.yaml:2: unknown key 'writable'",
            "remove it; every path that is not excluded or read-only is writable",
        ),
        (".projectfence.yaml:1: the key 'version' is missing", "add 'version: 1' at the top"),
    ]
    assert error.exit_code == ExitCode.POLICY


def test_the_cli_prints_every_problem_and_exits_3(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    # Covers: FR-POL-005, CLI_SPEC § 2 (3 POLICY)
    _write(tmp_path, "version: 1\nwritable: []\nlimits: {pids: 1}\n")

    def handler(args: argparse.Namespace) -> int:
        load(tmp_path)
        return 0

    monkeypatch.setattr(cli, "COMMANDS", [Command("policy", "loads the policy", handler)])
    assert main(["policy"]) == ExitCode.POLICY
    assert capsys.readouterr().err.splitlines() == [
        "error: .projectfence.yaml:2: unknown key 'writable'",
        "  fix: remove it; every path that is not excluded or read-only is writable",
        "error: .projectfence.yaml:3: limits.pids: must be at least 64",
        "  fix: use 64 or more",
    ]


def test_no_python_object_is_ever_built(tmp_path: Path) -> None:
    # Covers: FR-POL-005 (safe loader only, POLICY_SPEC § 1)
    marker = tmp_path / "never-created"
    text = f"version: 1\nexclude: !!python/object/apply:os.system ['touch {marker}']\n"
    _problems(text)
    assert not marker.exists()


def test_an_alias_bomb_is_refused_quickly() -> None:
    # Covers: FR-POL-005 (POLICY_SPEC § 1)
    lines = ["version: 1", "a0: &a0 [x, x, x, x, x, x, x, x, x, x]"]
    for level in range(1, 10):
        lines.append(f"a{level}: &a{level} [" + ", ".join([f"*a{level - 1}"] * 10) + "]")
    with _deadline():
        assert _problems("\n".join(lines) + "\n")  # refused, and composing stays linear


# --- the file itself (§ 1) ----------------------------------------------------------------------


def test_a_file_of_exactly_64_kib_is_read_and_one_byte_more_is_refused(tmp_path: Path) -> None:
    # Covers: FR-POL-005 (POLICY_SPEC § 1)
    body = "version: 1\n"
    padded = body + "#" * (MAX_BYTES - len(body) - 1) + "\n"
    _write(tmp_path, padded)
    assert load(tmp_path).source == "file"
    _write(tmp_path, padded + "#")
    with pytest.raises(PolicyError) as caught:
        load(tmp_path)
    assert "64 KiB" in caught.value.message


def test_a_file_that_is_not_utf8_is_refused_with_its_line(tmp_path: Path) -> None:
    # Covers: FR-POL-005 (POLICY_SPEC § 1)
    _write(tmp_path, b"version: 1\nexclude: ['\xff']\n")
    with pytest.raises(PolicyError) as caught:
        load(tmp_path)
    assert caught.value.problems[0].line == 2
    assert "UTF-8" in caught.value.message


@pytest.mark.parametrize("kind", ["symlink", "fifo", "folder"])
def test_a_policy_that_is_not_a_regular_file_is_refused(tmp_path: Path, kind: str) -> None:
    # Covers: FR-POL-005, NFR-SEC-008 (a cloned project cannot point the policy elsewhere)
    target = tmp_path.parent / f"{tmp_path.name}-outside.yaml"
    target.write_text("version: 1\nsecret-line-from-elsewhere: x\n")
    path = tmp_path / FILE_NAME
    if kind == "symlink":
        path.symlink_to(target)
    elif kind == "fifo":
        os.mkfifo(path)
    else:
        path.mkdir()
    with _deadline(), pytest.raises(PolicyError) as caught:
        load(tmp_path)
    assert "not a regular file" in caught.value.message
    assert "secret-line" not in str(caught.value.reports())
