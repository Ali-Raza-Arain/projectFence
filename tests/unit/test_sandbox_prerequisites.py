"""Runtime prerequisites with fake sources (T4.1). Nothing on the machine is checked."""

from collections.abc import Mapping, Sequence
from pathlib import Path

import pytest

from projectfence.envcheck.checks import Status
from projectfence.errors import Category, ProjectFenceError
from projectfence.sandbox.prerequisites import Sources, prerequisites
from projectfence.system.run import Result

UID = 4242


def fake_podman(present: bool = True, image: bool = True, version: str = "4.9.3"):  # type: ignore[no-untyped-def]
    def podman(environ: Mapping[str, str], args: Sequence[str]) -> Result:
        if not present:
            raise ProjectFenceError("podman was not found", "install it", Category.ENVIRONMENT)
        if args[0] == "--version":
            return Result(tuple(args), 0, f"podman version {version}\n".encode(), b"")
        return Result(tuple(args), 0 if image else 1, b"", b"")

    return podman


def sources(
    tmp_path: Path,
    *,
    ids: str = "u:100000:65536\n",
    controllers: str = "cpu memory pids",
    **kwargs: object,
) -> Sources:
    for name in ("subuid", "subgid"):
        (tmp_path / name).write_text(ids)
    slice_dir = tmp_path / f"cg/user.slice/user-{UID}.slice/user@{UID}.service"
    slice_dir.mkdir(parents=True)
    (slice_dir / "cgroup.controllers").write_text(controllers + "\n")
    return Sources(
        podman=kwargs.get("podman", fake_podman()),  # type: ignore[arg-type]
        subuid=tmp_path / "subuid",
        subgid=tmp_path / "subgid",
        cgroup_root=tmp_path / "cg",
        uid=UID,
        user="u",
    )


@pytest.fixture
def binary(tmp_path: Path) -> Path:
    path = tmp_path / "2.1.319"
    path.write_bytes(b"#!fake")
    path.chmod(0o755)
    return path


def statuses(rows: list) -> dict[str, Status]:  # type: ignore[type-arg]
    return {row.name: row.status for row in rows}


def test_all_present(tmp_path: Path, binary: Path) -> None:
    # Covers: FR-ENV-001 (part)
    rows = prerequisites({}, image=None, binary=binary, sources=sources(tmp_path))
    assert set(statuses(rows).values()) == {Status.OK}
    assert rows[0].detail == "4.9.3"


def test_each_missing_item_fails_with_a_fix(tmp_path: Path, binary: Path) -> None:
    # Covers: FR-ENV-001 (part), NFR-USE-001 (part)
    src = sources(
        tmp_path,
        ids="u:100000:1000\nother:1:70000\n",
        controllers="cpu",
        podman=fake_podman(image=False),
    )
    rows = prerequisites({}, image=None, binary=None, sources=src)
    assert statuses(rows) == {
        "podman": Status.OK,
        "user ids": Status.FAIL,
        "cgroups": Status.FAIL,
        "image": Status.FAIL,
        "claude": Status.FAIL,
    }
    assert all(row.fix for row in rows if row.status is Status.FAIL)
    assert "memory, pids" in rows[2].detail


def test_no_podman_skips_the_image_row(tmp_path: Path, binary: Path) -> None:
    # Covers: FR-ENV-001 (part)
    src = sources(tmp_path, podman=fake_podman(present=False))
    rows = prerequisites({}, image="docker.io/library/busybox:1.36", binary=binary, sources=src)
    assert statuses(rows)["podman"] is Status.FAIL
    assert "image" not in statuses(rows)


def test_binary_must_be_an_executable_file_not_a_link(tmp_path: Path, binary: Path) -> None:
    # Covers: FR-SBX-010 (part)
    link = tmp_path / "link"
    link.symlink_to(binary)
    plain = tmp_path / "plain"
    plain.write_bytes(b"x")
    for index, path in enumerate((link, plain, tmp_path / "missing")):
        folder = tmp_path / f"src{index}"
        folder.mkdir()
        rows = prerequisites({}, image=None, binary=path, sources=sources(folder))
        assert statuses(rows)["claude"] is Status.FAIL


@pytest.mark.parametrize(
    ("version", "status"),
    [
        ("4.8.9", Status.FAIL),
        ("3.10.0", Status.FAIL),
        ("odd", Status.FAIL),
        ("4.9.0", Status.OK),
        ("4.10.1", Status.OK),
        ("5.0.0-dev", Status.OK),
    ],
)
def test_podman_older_than_the_tested_version_fails(
    tmp_path: Path, binary: Path, version: str, status: Status
) -> None:
    # Covers: FR-ENV-001 (part), FR-ENV-002 (part)
    src = sources(tmp_path, podman=fake_podman(version=version))
    rows = prerequisites({}, image=None, binary=binary, sources=src)
    assert rows[0].status is status
    assert ("image" in statuses(rows)) is (status is Status.OK)


def test_run_always_asks_for_the_image(tmp_path: Path, binary: Path) -> None:
    # Covers: FR-ENV-005 (part). No storage folder here, and the default must still ask.
    src = sources(tmp_path, podman=fake_podman(image=False))
    environ = {"XDG_DATA_HOME": str(tmp_path / "data")}
    rows = prerequisites(environ, image=None, binary=binary, sources=src)
    assert statuses(rows)["image"] is Status.FAIL
