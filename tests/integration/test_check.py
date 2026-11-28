"""T2.10: the environment check and ``check`` (CLI_SPEC § 3.2)."""

import io
import os
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path

import pytest

from projectfence.cli import check_command, main
from projectfence.cli.approval import approve
from projectfence.envcheck import Check, Sources, Status
from projectfence.errors import Category, ProjectFenceError
from projectfence.policy import FILE_NAME, load
from projectfence.sandbox import prerequisites
from projectfence.sandbox.prerequisites import Sources as RuntimeSources
from projectfence.system.git import git
from projectfence.system.run import Result

RLO = chr(0x202E)

UBUNTU = {"ID": "ubuntu", "VERSION_ID": "24.04", "PRETTY_NAME": "Ubuntu 24.04.5 LTS"}
GOOD = Sources(
    os_release=lambda: UBUNTU,
    apparmor_label=lambda: "unconfined",
    git_version=lambda: "git version 2.43.0",
)


class _Runtime:
    def __init__(self, rows: list[Check] | None = None) -> None:
        self.rows = rows or []

    def __call__(self, environ: Mapping[str, str], image: str | None) -> list[Check]:
        self.image = image
        return self.rows


class _Terminal(io.StringIO):
    def isatty(self) -> bool:
        return True


@pytest.fixture
def environ(tmp_path: Path) -> dict[str, str]:
    return {
        "HOME": str(tmp_path / "home"),
        "XDG_DATA_HOME": str(tmp_path / "data"),
        "XDG_STATE_HOME": str(tmp_path / "state"),
    }


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    path = tmp_path / "repo"
    path.mkdir()
    git(["init", "-q"], cwd=path)
    (path / "README.md").write_text("hi\n")
    (path / ".env").write_text("TOKEN=fake-not-a-secret\n")
    (path / "secrets").mkdir()
    (path / "secrets" / "db.txt").write_text("fake\n")
    (path / "docs").mkdir()
    (path / "docs" / "a.md").write_text("a\n")
    (path / ".gitignore").write_text("build/\n")
    (path / "build").mkdir()
    (path / "build" / "out.txt").write_text("o\n")
    return path


def _run(
    start: Path,
    environ: dict[str, str],
    sources: Sources = GOOD,
    *,
    files: bool = False,
    runtime: _Runtime | None = None,
) -> tuple[str, int]:
    return check_command.check(
        start, environ, files=files, sources=sources, runtime=runtime or _Runtime()
    )


def _golden(text: str, tmp_path: Path) -> str:
    return text.replace("<tmp>", str(tmp_path))


def test_a_passing_machine(tmp_path: Path, repo: Path, environ: dict[str, str]) -> None:
    # Covers: FR-ENV-001, FR-ENV-004, FR-ENV-006, FR-POL-006, FR-POL-007
    out, code = _run(repo, environ)
    assert code == 0
    assert out == _golden(
        "ok    os        Ubuntu 24.04.5 LTS\n"
        "ok    apparmor  unconfined\n"
        "ok    git       2.43.0\n"
        "ok    folders   <tmp>/data/projectfence, <tmp>/state/projectfence\n"
        "ok    project   <tmp>/repo\n"
        "ok    policy    no .projectfence.yaml: the defaults apply\n"
        "ok    approval  not needed for the defaults\n"
        "ok    exclude   2 files\n"
        "        .env\n"
        "        secrets/db.txt\n"
        "ok    read_only 0 files\n"
        "ok    include   0 files\n",
        tmp_path,
    )


def test_a_warning_machine(repo: Path, environ: dict[str, str]) -> None:
    # Covers: FR-ENV-002, FR-ENV-004, FR-ENV-006
    sources = Sources(
        os_release=lambda: {"ID": "debian", "VERSION_ID": "12", "PRETTY_NAME": "Debian 12"},
        apparmor_label=lambda: "snap.code.code (complain)",
        git_version=lambda: "git version 2.47.1",
    )
    out, code = _run(repo, environ, sources)
    assert code == 0
    assert out.startswith(
        "warn  os        Debian 12 is untested; ProjectFence is tested on Ubuntu 24.04\n"
        "      fix: it may work; use Ubuntu 24.04 for a tested setup\n"
        "warn  apparmor  snap.code.code (complain): the sandbox may behave differently than in"
        " a normal terminal\n"
        "      fix: run ProjectFence from a normal terminal, not from an IDE's built-in terminal\n"
        "ok    git       2.47.1\n"
    )


def _git_missing() -> str:
    raise ProjectFenceError(
        "git was not found", "install git, or check that it is on PATH", Category.ENVIRONMENT
    )


@pytest.mark.parametrize(
    ("git_version", "row"),
    [
        (
            lambda: "git version 2.39.5",
            "fail  git       2.39.5 is older than 2.43\n      fix: install git 2.43 or newer\n",
        ),
        (
            _git_missing,
            "fail  git       git was not found\n"
            "      fix: install git, or check that it is on PATH\n",
        ),
        (
            lambda: "hub version 1.0",
            "fail  git       unexpected version text: hub version 1.0\n"
            "      fix: install git 2.43\n",
        ),
    ],
    ids=["old", "missing", "odd-text"],
)
def test_a_failing_machine_is_exit_5(
    repo: Path, environ: dict[str, str], git_version: Callable[[], str], row: str
) -> None:
    # Covers: FR-ENV-001, FR-ENV-002
    sources = Sources(
        os_release=lambda: UBUNTU, apparmor_label=lambda: None, git_version=git_version
    )
    out, code = _run(repo, environ, sources)
    assert code == 5
    assert row in out
    assert "ok    apparmor  no label (AppArmor is not active)\n" in out


def test_runtime_rows_are_shown_and_counted(repo: Path, environ: dict[str, str]) -> None:
    # Covers: FR-ENV-001, FR-ENV-002
    runtime = _Runtime([Check(Status.FAIL, "podman", "not found", "install podman")])
    out, code = _run(repo, environ, runtime=runtime)
    assert code == 5
    assert "fail  podman    not found\n      fix: install podman\n" in out


GOLDEN_RUNTIME = {
    "ready": (
        0,
        "ok    podman    4.9.3\n"
        "ok    user ids  subordinate ID ranges present\n"
        "ok    cgroups   cpu, memory and pids delegated\n"
        "ok    image     example.org/team/agent:1\n"
        "ok    claude    Claude Code 2.1.319\n",
    ),
    "nothing": (
        5,
        "fail  podman    not found\n"
        "      fix: install podman: sudo apt install podman\n"
        "fail  user ids  no subordinate ID range of at least 65536 in /etc/subuid and /etc/subgid\n"
        "      fix: sudo usermod --add-subuids 100000-165535 --add-subgids 100000-165535 $USER\n"
        "fail  cgroups   not delegated: cpu, memory, pids\n"
        "      fix: run 'sudo systemctl edit user@.service', add the lines [Service] and "
        "Delegate=cpu memory pids, then restart the machine\n"
        "fail  claude    Claude Code is not pinned yet\n"
        "      fix: run 'projectfence update'\n",
    ),
    "no-image": (
        5,
        "fail  image     missing: example.org/team/agent:1\n"
        "      fix: pull or build that image yourself, or remove sandbox.image from the policy\n",
    ),
    "unused-podman": (
        0,
        "warn  image     not checked: Podman has not been used yet\n"
        "      fix: run 'projectfence update'\n",
    ),
}


@pytest.mark.parametrize("state", list(GOLDEN_RUNTIME))
def test_runtime_rows(tmp_path: Path, repo: Path, environ: dict[str, str], state: str) -> None:
    # Covers: FR-ENV-001, FR-ENV-002, FR-ENV-003
    (repo / FILE_NAME).write_text("version: 1\nsandbox:\n  image: example.org/team/agent:1\n")
    calls: list[tuple[str, ...]] = []

    def podman(env: Mapping[str, str], args: Sequence[str]) -> Result:
        calls.append(tuple(args))
        if state == "nothing":
            raise ProjectFenceError("no", "fix", Category.ENVIRONMENT)
        failed = args[0] != "--version" and state == "no-image"
        return Result(tuple(args), int(failed), b"podman version 4.9.3\n", b"")

    binary = None
    if state != "nothing":
        binary = tmp_path / "2.1.319"
        binary.write_bytes(b"fake")
        binary.chmod(0o755)
        (tmp_path / "ids").write_text("u:100000:65536\n")
        cgroup = tmp_path / "cg/user.slice/user-7.slice/user@7.service"
        cgroup.mkdir(parents=True)
        (cgroup / "cgroup.controllers").write_text("cpu memory pids\n")
    if state != "unused-podman":
        (Path(environ["XDG_DATA_HOME"]) / "containers" / "storage").mkdir(parents=True)
    ids = tmp_path / "ids"
    fakes = RuntimeSources(podman, ids, ids, tmp_path / "cg", uid=7, user="u")

    def runtime(env: Mapping[str, str], image: str | None) -> list[Check]:
        return prerequisites(env, image=image, binary=binary, create_storage=False, sources=fakes)

    out, code = check_command.check(repo, environ, sources=GOOD, runtime=runtime)
    expected_code, golden = GOLDEN_RUNTIME[state]
    assert code == expected_code
    assert golden in out
    asked = ("image", "exists", "example.org/team/agent:1") in calls
    assert asked is (state in ("ready", "no-image"))


def test_the_runtime_rows_never_let_podman_create_storage(
    environ: dict[str, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    # Covers: FR-ENV-003
    seen: dict[str, object] = {}

    def fake(env: Mapping[str, str], **kwargs: object) -> list[Check]:
        seen.update(kwargs)
        return []

    monkeypatch.setattr(check_command, "prerequisites", fake)
    check_command.runtime_checks(environ, "example.org/a:1")
    assert seen == {"image": "example.org/a:1", "binary": None, "create_storage": False}


def test_outside_a_repository_is_exit_4_before_5(tmp_path: Path, environ: dict[str, str]) -> None:
    # Covers: FR-ENV-001, CLI_SPEC § 3.2 (exit order)
    outside = tmp_path / "plain"
    outside.mkdir()
    sources = Sources(
        os_release=lambda: UBUNTU,
        apparmor_label=lambda: None,
        git_version=lambda: "git version 2.30.0",
    )
    out, code = _run(outside, environ, sources)
    assert code == 4
    assert "fail  project   " in out
    assert "policy" not in out


def test_an_invalid_policy_is_exit_3_after_5(repo: Path, environ: dict[str, str]) -> None:
    # Covers: FR-POL-006, CLI_SPEC § 3.2 (exit order)
    (repo / FILE_NAME).write_text("version: 1\nwritable: []\n")
    out, code = _run(repo, environ)
    assert code == 3
    assert "fail  policy    " in out
    assert "ok    exclude" not in out
    old_git = Sources(
        os_release=lambda: UBUNTU,
        apparmor_label=lambda: None,
        git_version=lambda: "git version 2.30.0",
    )
    assert _run(repo, environ, old_git)[1] == 5


def test_approval_is_reported_never_given(repo: Path, environ: dict[str, str]) -> None:
    # Covers: FR-POL-011 (part), FR-ENV-003
    (repo / FILE_NAME).write_text('version: 1\ninclude:\n  - "build/"\n')
    out, code = _run(repo, environ)
    assert code == 0
    assert "ok    policy    .projectfence.yaml is valid\n" in out
    assert "warn  approval  new or changed since you last approved it for this project\n" in out
    assert not Path(environ["XDG_DATA_HOME"]).exists()
    assert approve(repo, load(repo), environ, stdin=_Terminal("y\n"), stderr=io.StringIO())
    out, _ = _run(repo, environ)
    assert "ok    approval  approved for this project\n" in out


def test_files_lists_read_only_and_include_paths(repo: Path, environ: dict[str, str]) -> None:
    # Covers: FR-POL-007
    (repo / FILE_NAME).write_text('version: 1\nread_only:\n  - "docs/"\ninclude:\n  - "build/"\n')
    out, _ = _run(repo, environ)
    assert "ok    read_only 1 file\nok    include   1 file\n" in out
    out, _ = _run(repo, environ, files=True)
    assert "ok    read_only 1 file\n        docs/a.md\n" in out
    assert "ok    include   1 file\n        build/out.txt\n" in out


def test_paths_are_escaped(repo: Path, environ: dict[str, str]) -> None:
    # Covers: FR-REV-007 (part)
    (repo / f"key{RLO}.pem").write_text("fake\n")
    out, _ = _run(repo, environ)
    assert RLO not in out
    assert "        key\\u202e.pem\n" in out


def _snapshot(root: Path) -> dict[str, tuple[int, int]]:
    out = {}
    for folder, dirs, names in os.walk(root):
        for name in dirs + names:
            path = Path(folder) / name
            info = path.lstat()
            out[str(path)] = (info.st_mtime_ns, info.st_size)
    return out


def test_check_writes_nothing(tmp_path: Path, repo: Path, environ: dict[str, str]) -> None:
    # Covers: FR-ENV-003
    (repo / FILE_NAME).write_text("version: 1\n")
    git(["add", "-A"], cwd=repo)
    before = _snapshot(tmp_path)
    _run(repo, environ, files=True)
    assert _snapshot(tmp_path) == before


@pytest.mark.parametrize("case", ["file", "readonly-parent", "readonly-folder"])
def test_unusable_folders_fail(
    tmp_path: Path, repo: Path, environ: dict[str, str], case: str
) -> None:
    # Covers: FR-ENV-001, FR-ENV-002
    data = Path(environ["XDG_DATA_HOME"])
    if case == "file":
        data.mkdir()
        (data / "projectfence").write_text("x")
        (data / "projectfence").chmod(0o700)  # writable and executable: only the folder check
    elif case == "readonly-parent":
        data.mkdir(mode=0o500)
    else:
        (data / "projectfence").mkdir(parents=True, mode=0o500)
    try:
        out, code = _run(repo, environ)
    finally:
        data.chmod(0o700)
        if (data / "projectfence").is_dir():
            (data / "projectfence").chmod(0o700)
    assert code == 5
    assert "fail  folders   " in out
    if case == "file":
        assert "is not a folder" in out


def test_a_folder_owned_by_someone_else_fails(
    repo: Path, environ: dict[str, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    # Covers: FR-ENV-001, FR-ENV-002
    (Path(environ["XDG_DATA_HOME"]) / "projectfence").mkdir(parents=True)
    uid = os.getuid()
    monkeypatch.setattr(os, "getuid", lambda: uid + 1)
    out, code = _run(repo, environ)
    assert code == 5
    assert "is owned by someone else" in out


def test_the_check_command_is_wired(
    repo: Path,
    environ: dict[str, str],
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    # Covers: FR-ENV-001, FR-POL-006 (helper)
    for name, value in environ.items():
        monkeypatch.setenv(name, value)
    monkeypatch.setattr(
        check_command,
        "prerequisites",
        lambda env, **kwargs: [Check(Status.OK, "podman", "fake")],
    )
    monkeypatch.chdir(repo)
    code = main(["check", "--files"])
    out, _ = capsys.readouterr()
    assert "ok    podman    fake\n" in out
    assert code in (0, 5)
    assert "ok    project   " in out
