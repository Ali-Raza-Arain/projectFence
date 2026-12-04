"""``update``: the pinned Claude Code binary, the default image build and the command's output
(T4.2). Nothing is downloaded and no container is built here: podman is faked."""

import io
import os
import shutil
import stat
import sys
from collections.abc import Sequence
from pathlib import Path
from typing import Any

import pytest

from projectfence.cli.update_command import BUILDING, update, version_line
from projectfence.errors import Category, ProjectFenceError
from projectfence.sandbox import build, pin
from projectfence.sandbox.podman import DEFAULT_IMAGE
from projectfence.system.run import Result

ELF_SOURCE = Path(shutil.which("true") or "/bin/true")


@pytest.fixture
def host(tmp_path: Path) -> dict[str, str]:
    """A fake host: ``claude`` on PATH is a link to a native (ELF) file, like the real install."""
    versions = tmp_path / "home/.local/share/claude/versions"
    versions.mkdir(parents=True)
    real = versions / "2.1.319"
    shutil.copyfile(ELF_SOURCE, real)
    real.chmod(0o755)
    bindir = tmp_path / "bin"
    bindir.mkdir()
    (bindir / "claude").symlink_to(real)
    return {
        "PATH": str(bindir),
        "HOME": str(tmp_path / "home"),
        "XDG_DATA_HOME": str(tmp_path / "data"),
    }


def pins(environ: dict[str, str]) -> Path:
    return Path(environ["XDG_DATA_HOME"]) / "projectfence" / "claude-bin"


def fake_version(*versions: str) -> Any:
    answers = iter(versions)
    seen: list[Path] = []

    def read(binary: Path) -> str:
        seen.append(binary)
        return next(answers)

    read.seen = seen  # type: ignore[attr-defined]
    return read


# --- pin -------------------------------------------------------------------------------------


def test_first_pin_copies_the_resolved_binary(
    host: dict[str, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    # Covers: FR-SBX-010, NFR-SEC-006 (part)
    monkeypatch.setattr(pin, "read_version", fake_version("2.1.319"))
    assert pin.pin(host) == pin.Pinned(None, "2.1.319")
    folder = pins(host)
    copy = folder / "2.1.319"
    assert stat.S_IMODE(os.lstat(folder).st_mode) == 0o700
    assert stat.S_ISREG(os.lstat(copy).st_mode)  # a copy, never a link
    assert stat.S_IMODE(os.lstat(copy).st_mode) == 0o755
    assert copy.read_bytes() == ELF_SOURCE.read_bytes()
    assert (folder / "current").read_text() == "2.1.319\n"
    assert stat.S_IMODE(os.lstat(folder / "current").st_mode) == 0o600
    assert sorted(p.name for p in folder.iterdir()) == ["2.1.319", "current"]
    assert pin.current(host) == "2.1.319"
    assert pin.current_binary(host) == copy


def test_the_version_is_read_from_the_copy_not_the_host(
    host: dict[str, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    # Covers: FR-SBX-010
    reader = fake_version("2.1.319")
    monkeypatch.setattr(pin, "read_version", reader)
    pin.pin(host)
    assert reader.seen[0].parent == pins(host)
    assert reader.seen[0].name.startswith(".tmp-")


def test_new_version_replaces_old_copies_only(
    host: dict[str, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    # Covers: FR-SBX-010, FR-SBX-011
    monkeypatch.setattr(pin, "read_version", fake_version("2.1.300", "2.1.319"))
    pin.pin(host)
    (pins(host) / "notes.txt").write_text("not ours")
    assert pin.pin(host) == pin.Pinned("2.1.300", "2.1.319")
    assert sorted(p.name for p in pins(host).iterdir()) == ["2.1.319", "current", "notes.txt"]


def test_pinned_copy_does_not_follow_a_host_self_update(
    host: dict[str, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    # Covers: FR-SBX-010
    monkeypatch.setattr(pin, "read_version", fake_version("2.1.319"))
    pin.pin(host)
    real = Path(os.path.realpath(Path(host["PATH"]) / "claude"))
    real.write_bytes(b"\x7fELF self-updated")
    assert pin.current_binary(host) is not None
    assert pin.current_binary(host).read_bytes() == ELF_SOURCE.read_bytes()  # type: ignore[union-attr]


def test_same_version_is_unchanged(host: dict[str, str], monkeypatch: pytest.MonkeyPatch) -> None:
    # Covers: FR-SBX-011
    monkeypatch.setattr(pin, "read_version", fake_version("2.1.319", "2.1.319"))
    pin.pin(host)
    assert pin.pin(host) == pin.Pinned("2.1.319", "2.1.319")
    assert version_line(pin.Pinned("2.1.319", "2.1.319")) == "Claude Code: 2.1.319 (unchanged)"


def test_no_claude_on_path_is_exit_5(host: dict[str, str]) -> None:
    # Covers: FR-SBX-010
    host["PATH"] = str(Path(host["HOME"]))
    with pytest.raises(ProjectFenceError) as caught:
        pin.pin(host)
    assert caught.value.category is Category.ENVIRONMENT
    assert not pins(host).exists()


def test_a_script_install_is_refused(host: dict[str, str]) -> None:
    # Covers: FR-SBX-010
    real = Path(os.path.realpath(Path(host["PATH"]) / "claude"))
    real.write_text("#!/usr/bin/env node\nconsole.log('hi')\n")
    with pytest.raises(ProjectFenceError, match="not a native binary"):
        pin.pin(host)
    assert list(pins(host).iterdir()) == []
    assert pin.current(host) is None


def test_unreadable_version_leaves_nothing(
    host: dict[str, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    # Covers: FR-SBX-010
    def bad(binary: Path) -> str:
        raise ProjectFenceError("no version", "fix", Category.ENVIRONMENT)

    monkeypatch.setattr(pin, "read_version", bad)
    with pytest.raises(ProjectFenceError):
        pin.pin(host)
    assert list(pins(host).iterdir()) == []


def test_read_version_runs_with_a_throwaway_home_and_no_host_env(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Covers: FR-SBX-012 (part), NFR-SEC-006 (part)
    monkeypatch.setenv("PF_FAKE_SECRET", "nope")
    script = tmp_path / "claude"
    script.write_text(
        f"#!{sys.executable} -I\n"
        "import os\n"
        "env = os.environ\n"
        f"ok = 'PF_FAKE_SECRET' not in env and env['HOME'] != {os.environ.get('HOME', '')!r}\n"
        "ok = ok and env['DISABLE_AUTOUPDATER'] == '1' and os.listdir(env['HOME']) == []\n"
        "ok = ok and env['CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC'] == '1'\n"
        "print('2.1.319 (Claude Code)' if ok else 'bad')\n"
    )
    script.chmod(0o755)
    assert pin.read_version(script) == "2.1.319"


@pytest.mark.parametrize("answer", ["bad", "", "2.1", "2.1.319x", "../2.1.319"])
def test_read_version_refuses_odd_answers(tmp_path: Path, answer: str) -> None:
    # Covers: FR-SBX-010
    script = tmp_path / "claude"
    script.write_text(f"#!{sys.executable} -I\nprint({answer!r})\n")
    script.chmod(0o755)
    with pytest.raises(ProjectFenceError) as caught:
        pin.read_version(script)
    assert caught.value.category is Category.ENVIRONMENT


@pytest.mark.parametrize("record", [None, b"../../etc/passwd\n", b"2.1.400\n"])
def test_current_binary_is_none_without_a_usable_record(
    host: dict[str, str], record: bytes | None
) -> None:
    # Covers: FR-SBX-010
    folder = pins(host)
    folder.mkdir(parents=True)
    if record is not None:
        (folder / "current").write_bytes(record)
    assert pin.current_binary(host) is None
    assert pin.current(host) == ("2.1.400" if record == b"2.1.400\n" else None)


def test_a_link_is_never_the_pinned_binary(host: dict[str, str], tmp_path: Path) -> None:
    # Covers: FR-SBX-010
    folder = pins(host)
    folder.mkdir(parents=True)
    (folder / "current").write_bytes(b"2.1.400\n")
    (tmp_path / "other").write_bytes(b"x")
    (folder / "2.1.400").symlink_to(tmp_path / "other")
    assert pin.current_binary(host) is None


# --- build -----------------------------------------------------------------------------------


class FakePodman:
    def __init__(self, ids: Sequence[str | None], build_ok: bool = True) -> None:
        self.ids = list(ids)
        self.build_ok = build_ok
        self.calls: list[tuple[tuple[str, ...], Any, Any]] = []

    def run(self, args: Sequence[str], *, timeout: float, env: Any, cwd: Any, **_: Any) -> Result:
        self.calls.append((tuple(args), cwd, timeout))
        if args[1] == "image":
            image_id = self.ids.pop(0)
            return Result(tuple(args), 0 if image_id else 1, (image_id or "").encode(), b"")
        if args[1] == "build":
            if self.build_ok:
                return Result(tuple(args), 0, b"", b"")
            noise = "".join(f"STEP {n}\n" for n in range(20))
            return Result(tuple(args), 1, noise.encode(), f"E: bad{chr(0x1B)}[31m\n".encode())
        return Result(tuple(args), 0, b"", b"")


def test_build_tags_the_default_and_removes_only_our_old_image(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Covers: FR-SBX-014, NFR-SEC-002 (part), FR-SBX-013
    fake = FakePodman(["abc123", "def456"])
    monkeypatch.setattr(build, "run", fake.run)
    assert build.build_default({}) == build.Built(DEFAULT_IMAGE, True)
    args = [call[0][1:] for call in fake.calls]
    assert args[1] == (
        "build",
        "--pull=newer",
        f"--tag={DEFAULT_IMAGE}",
        f"--file={build.CONTEXT / 'Containerfile'}",
        str(build.CONTEXT),
    )
    assert args[3] == ("rmi", "abc123")
    assert fake.calls[1][2] == 30 * 60
    for _, cwd, _ in fake.calls:
        assert cwd != os.getcwd() and Path(cwd).name.startswith("projectfence-build-")
    assert not any("prune" in arg for call in args for arg in call)


@pytest.mark.parametrize("ids", [[None, "def456"], ["abc123", "abc123"]])
def test_no_removal_without_a_different_old_image(
    monkeypatch: pytest.MonkeyPatch, ids: list[str | None]
) -> None:
    # Covers: FR-SBX-014
    fake = FakePodman(ids)
    monkeypatch.setattr(build, "run", fake.run)
    assert build.build_default({}).removed_old is False
    assert not any(call[0][1] == "rmi" for call in fake.calls)


def test_failed_build_is_exit_6_with_escaped_tail(monkeypatch: pytest.MonkeyPatch) -> None:
    # Covers: FR-SBX-014
    monkeypatch.setattr(build, "run", FakePodman(["abc123"], build_ok=False).run)
    with pytest.raises(build.BuildFailed) as caught:
        build.build_default({})
    assert caught.value.category is Category.SANDBOX
    lines = caught.value.tail.splitlines()
    assert len(lines) == build.TAIL_LINES
    assert chr(0x1B) not in caught.value.tail
    assert lines[-1].startswith("E: bad")


def test_containerfile_is_ubuntu_with_git_and_python() -> None:
    # Covers: FR-SBX-014
    text = (build.CONTEXT / "Containerfile").read_text()
    assert "FROM docker.io/library/ubuntu:24.04\n" in text
    for package in ("git", "python3", "ca-certificates"):
        assert f" {package}" in text


# --- the command -----------------------------------------------------------------------------


def test_update_prints_versions_then_builds() -> None:
    # Covers: FR-SBX-011, CLI_SPEC § 3.9
    out, err = io.StringIO(), io.StringIO()
    code = update(
        {},
        out,
        err,
        pin_claude=lambda env: pin.Pinned(None, "2.1.319"),
        build_image=lambda env: build.Built(DEFAULT_IMAGE, False),
    )
    assert code == 0
    assert out.getvalue() == (
        "Claude Code: none -> 2.1.319 (pinned)\n"
        f"{BUILDING}\n"
        f"sandbox image: {DEFAULT_IMAGE} (built)\n"
    )
    assert err.getvalue() == ""


def test_update_shows_the_build_tail_then_fails() -> None:
    # Covers: CLI_SPEC § 3.9
    def fail(env: Any) -> build.Built:
        raise build.BuildFailed("E: one\nE: two")

    out, err = io.StringIO(), io.StringIO()
    with pytest.raises(build.BuildFailed):
        update(
            {}, out, err, pin_claude=lambda env: pin.Pinned("2.1.300", "2.1.319"), build_image=fail
        )
    assert out.getvalue().startswith("Claude Code: 2.1.300 -> 2.1.319 (pinned)\n")
    assert err.getvalue() == "  | E: one\n  | E: two\n"
