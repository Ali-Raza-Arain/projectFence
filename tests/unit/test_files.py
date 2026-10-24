"""Private files, atomic writes and no-follow reading (T1.6)."""

import contextlib
import errno
import os
import resource
import signal
import socket
import stat
from collections.abc import Iterator
from pathlib import Path
from types import FrameType
from typing import Any

import pytest

from projectfence.system import files
from projectfence.system.files import (
    Kind,
    create_private_file,
    open_regular,
    private_dir,
    read_regular,
    scan,
    write_atomic,
)

UMASKS = [0o000, 0o277]  # permissive, and one that would leave our own folders unwritable


def _mode(path: Path) -> int:
    return stat.S_IMODE(path.lstat().st_mode)


def _open_fds() -> int:
    return len(os.listdir("/proc/self/fd"))


def _dir_fd(path: Path) -> int:
    return os.open(path, os.O_RDONLY | os.O_DIRECTORY)


@pytest.fixture(params=UMASKS, ids=["umask-000", "umask-277"])
def umask(request: pytest.FixtureRequest) -> Iterator[int]:
    old = os.umask(request.param)
    try:
        yield request.param
    finally:
        os.umask(old)


@contextlib.contextmanager
def _deadline(seconds: int) -> Iterator[None]:
    """Fail instead of hanging forever (an opened FIFO waits for a writer)."""

    def _timeout(signum: int, frame: FrameType | None) -> None:
        raise AssertionError("the call hung")

    previous = signal.signal(signal.SIGALRM, _timeout)
    signal.alarm(seconds)
    try:
        yield
    finally:
        signal.alarm(0)
        signal.signal(signal.SIGALRM, previous)


# --- private folders and files ------------------------------------------------------------------


def test_private_folders_are_0700_whatever_the_umask(tmp_path: Path, umask: int) -> None:
    # Covers: NFR-SEC-006, TH-24
    with private_dir(tmp_path, "projectfence", "crash") as fd:
        os.close(create_private_file(fd, "probe"))
    assert _mode(tmp_path / "projectfence") == 0o700
    assert _mode(tmp_path / "projectfence" / "crash") == 0o700
    assert _mode(tmp_path / "projectfence" / "crash" / "probe") == 0o600


def test_a_missing_base_and_its_parents_are_created_private(tmp_path: Path) -> None:
    # Covers: NFR-SEC-006, TH-24
    base = tmp_path / "a" / "b"
    old = os.umask(0)
    try:
        with private_dir(base, "projectfence"):
            pass
    finally:
        os.umask(old)
    assert _mode(tmp_path / "a") == 0o700
    assert _mode(base) == 0o700
    assert _mode(base / "projectfence") == 0o700


def test_an_existing_loose_folder_is_tightened(tmp_path: Path) -> None:
    # Covers: NFR-SEC-006, TH-24
    (tmp_path / "projectfence").mkdir()
    (tmp_path / "projectfence").chmod(0o777)
    with private_dir(tmp_path, "projectfence"):
        pass
    assert _mode(tmp_path / "projectfence") == 0o700


def test_new_items_are_private_even_before_fchmod(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Covers: NFR-SEC-006, TH-24 (no window where another user could read them)
    monkeypatch.setattr(files.os, "fchmod", lambda fd, mode: None)
    old = os.umask(0)
    try:
        with private_dir(tmp_path, "projectfence") as fd:
            os.close(create_private_file(fd, "probe"))
    finally:
        os.umask(old)
    assert _mode(tmp_path / "projectfence") == 0o700
    assert _mode(tmp_path / "projectfence" / "probe") == 0o600


def test_a_symlinked_folder_is_refused(tmp_path: Path) -> None:
    # Covers: NFR-SEC-006
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir(mode=0o755)
    elsewhere.chmod(0o755)
    (tmp_path / "projectfence").symlink_to(elsewhere)
    with pytest.raises(OSError), private_dir(tmp_path, "projectfence"):
        pass
    assert _mode(elsewhere) == 0o755


def test_a_folder_owned_by_someone_else_is_refused(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Covers: NFR-SEC-006
    (tmp_path / "projectfence").mkdir()
    (tmp_path / "projectfence").chmod(0o755)
    real_uid = os.getuid()
    monkeypatch.setattr(files.os, "getuid", lambda: real_uid + 4242)
    with pytest.raises(OSError) as caught, private_dir(tmp_path, "projectfence"):
        pass
    assert caught.value.errno == errno.EPERM
    assert _mode(tmp_path / "projectfence") == 0o755


@pytest.mark.parametrize("name", ["", ".", "..", "a/b", "a" + chr(0) + "b"])
def test_a_name_must_be_one_component(tmp_path: Path, name: str) -> None:
    # Covers: NFR-SEC-006
    with pytest.raises(ValueError), private_dir(tmp_path, name):
        pass
    fd = _dir_fd(tmp_path)
    try:
        with pytest.raises(ValueError):
            create_private_file(fd, name)
        with pytest.raises(ValueError):
            write_atomic(fd, name, b"x")
    finally:
        os.close(fd)


def test_private_dir_needs_a_name(tmp_path: Path) -> None:
    # Covers: NFR-SEC-006
    with pytest.raises(ValueError), private_dir(tmp_path):
        pass


def test_private_dir_closes_its_descriptors(tmp_path: Path) -> None:
    # Covers: NFR-SEC-006
    before = _open_fds()
    with private_dir(tmp_path, "a", "b", "c") as fd:
        pass
    with pytest.raises(OSError):
        os.fstat(fd)
    (tmp_path / "a" / "x").symlink_to(tmp_path)
    with pytest.raises(OSError), private_dir(tmp_path, "a", "x"):
        pass
    assert _open_fds() == before


@pytest.mark.parametrize("planted", ["file", "symlink", "dangling"])
def test_create_private_file_never_reuses_a_name(tmp_path: Path, planted: str) -> None:
    # Covers: NFR-SEC-006
    victim = tmp_path / "victim"
    if planted == "file":
        (tmp_path / "log").write_text("old\n")
    else:
        (tmp_path / "log").symlink_to(victim)
    if planted == "symlink":
        victim.write_text("keep\n")
    fd = _dir_fd(tmp_path)
    try:
        with pytest.raises(FileExistsError):
            create_private_file(fd, "log")
    finally:
        os.close(fd)
    if planted == "symlink":
        assert victim.read_text() == "keep\n"
    if planted == "dangling":
        assert not victim.exists()


# --- atomic writes ------------------------------------------------------------------------------


def test_write_atomic_writes_a_private_file(tmp_path: Path, umask: int) -> None:
    # Covers: NFR-SEC-006, TH-24
    fd = _dir_fd(tmp_path)
    try:
        write_atomic(fd, "session.json", b'{"state": "running"}\n')
    finally:
        os.close(fd)
    assert (tmp_path / "session.json").read_bytes() == b'{"state": "running"}\n'
    assert _mode(tmp_path / "session.json") == 0o600
    assert os.listdir(tmp_path) == ["session.json"]


def test_write_atomic_replaces_a_loose_file(tmp_path: Path) -> None:
    # Covers: NFR-SEC-006
    record = tmp_path / "session.json"
    record.write_text("old\n")
    record.chmod(0o644)
    fd = _dir_fd(tmp_path)
    try:
        write_atomic(fd, "session.json", b"new\n")
    finally:
        os.close(fd)
    assert record.read_text() == "new\n"
    assert _mode(record) == 0o600


def test_write_atomic_replaces_a_symlink_and_never_follows_it(tmp_path: Path) -> None:
    # Covers: NFR-SEC-006
    victim = tmp_path / "victim"
    victim.write_text("keep\n")
    (tmp_path / "session.json").symlink_to(victim)
    fd = _dir_fd(tmp_path)
    try:
        write_atomic(fd, "session.json", b"new\n")
    finally:
        os.close(fd)
    assert victim.read_text() == "keep\n"
    assert not (tmp_path / "session.json").is_symlink()
    assert (tmp_path / "session.json").read_text() == "new\n"


@pytest.mark.parametrize("failing", ["fsync", "replace"])
def test_a_failed_write_keeps_the_old_record_and_leaves_no_temp(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, failing: str
) -> None:
    # Covers: NFR-SEC-006 (atomic records)
    (tmp_path / "session.json").write_text("old\n")

    def _fail(*args: Any, **kwargs: Any) -> None:
        raise OSError(errno.EIO, "simulated")

    monkeypatch.setattr(files.os, failing, _fail)
    fd = _dir_fd(tmp_path)
    try:
        with pytest.raises(OSError):
            write_atomic(fd, "session.json", b"new\n")
    finally:
        os.close(fd)
    monkeypatch.undo()
    assert (tmp_path / "session.json").read_text() == "old\n"
    assert os.listdir(tmp_path) == ["session.json"]


def test_write_atomic_onto_a_folder_fails_cleanly(tmp_path: Path) -> None:
    # Covers: NFR-SEC-006
    (tmp_path / "session.json").mkdir()
    fd = _dir_fd(tmp_path)
    try:
        with pytest.raises(OSError):
            write_atomic(fd, "session.json", b"new\n")
    finally:
        os.close(fd)
    assert os.listdir(tmp_path) == ["session.json"]


# --- reading without following links ------------------------------------------------------------


@pytest.fixture
def tree(tmp_path: Path) -> Path:
    """A workspace with a planted link to a host secret."""
    secret = tmp_path / "host-secret"
    secret.write_text("TOKEN=obviously-fake\n")
    root = tmp_path / "workspace"
    (root / "src").mkdir(parents=True)
    (root / "src" / "main.py").write_text("print('hi')\n")
    (root / "leak").symlink_to(secret)
    (root / "inner").symlink_to("src/main.py")
    (root / "linked-dir").symlink_to(tmp_path)
    return root


def test_a_regular_file_is_read(tree: Path) -> None:
    # Covers: NFR-SEC-008
    assert read_regular(tree, "src/main.py") == b"print('hi')\n"
    assert read_regular(tree, "./src//main.py") == b"print('hi')\n"


@pytest.mark.parametrize("path", ["leak", "inner", "linked-dir/host-secret", "linked-dir"])
def test_no_symlink_is_followed(tree: Path, path: str) -> None:
    # Covers: NFR-SEC-008, FR-WS-005 (helper)
    with pytest.raises(OSError):
        read_regular(tree, path)


@pytest.mark.parametrize(
    "path", ["", ".", "..", "../host-secret", "src/../../host-secret", "/etc/passwd", "a" + chr(0)]
)
def test_a_path_that_could_climb_out_is_refused(tree: Path, path: str) -> None:
    # Covers: NFR-SEC-005, NFR-SEC-008
    with pytest.raises(ValueError):
        read_regular(tree, path)


def test_a_folder_is_not_a_regular_file(tree: Path) -> None:
    # Covers: NFR-SEC-008
    with pytest.raises(OSError) as caught:
        read_regular(tree, "src")
    assert caught.value.errno == errno.EINVAL


def test_a_fifo_is_refused_and_never_opened(tree: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    # Covers: NFR-SEC-008
    os.mkfifo(tree / "pipe")
    real_open = os.open
    opened: list[Any] = []

    def _recording_open(path: Any, *args: Any, **kwargs: Any) -> int:
        opened.append(path)
        return real_open(path, *args, **kwargs)

    monkeypatch.setattr(files.os, "open", _recording_open)
    with _deadline(5), pytest.raises(OSError):
        read_regular(tree, "pipe")
    assert "pipe" not in opened


def test_a_fifo_swapped_in_after_the_check_is_refused_without_hanging(
    tree: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Covers: NFR-SEC-008
    os.mkfifo(tree / "pipe")
    real_stat = os.stat
    regular = real_stat(tree / "src" / "main.py")

    def _stale_stat(path: Any, *args: Any, **kwargs: Any) -> os.stat_result:
        return regular if path == "pipe" else real_stat(path, *args, **kwargs)

    monkeypatch.setattr(files.os, "stat", _stale_stat)
    before = _open_fds()
    with _deadline(5), pytest.raises(OSError) as caught:
        open_regular(tree, "pipe")
    assert caught.value.errno == errno.EINVAL
    assert _open_fds() == before


def test_a_symlink_swapped_in_after_the_check_is_not_followed(
    tree: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Covers: NFR-SEC-008, FR-WS-005 (helper)
    real_stat = os.stat
    regular = real_stat(tree / "src" / "main.py")

    def _stale_stat(path: Any, *args: Any, **kwargs: Any) -> os.stat_result:
        return regular if path == "leak" else real_stat(path, *args, **kwargs)

    monkeypatch.setattr(files.os, "stat", _stale_stat)
    with pytest.raises(OSError) as caught:
        read_regular(tree, "leak")
    assert caught.value.errno == errno.ELOOP


def test_a_socket_is_refused(tree: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    # Covers: NFR-SEC-008
    monkeypatch.chdir(tree)  # a short relative name keeps under the socket path limit
    with socket.socket(socket.AF_UNIX) as server:
        server.bind("sock")
        with pytest.raises(OSError):
            read_regular(tree, "sock")


def test_a_symlinked_root_is_refused(tree: Path) -> None:
    # Covers: NFR-SEC-008
    link = tree.parent / "root-link"
    link.symlink_to(tree)
    with pytest.raises(OSError):
        read_regular(link, "src/main.py")
    with pytest.raises(OSError):
        scan(link)


def test_open_regular_closes_what_it_opened(tree: Path) -> None:
    # Covers: NFR-SEC-008
    before = _open_fds()
    for path in ("leak", "src", "linked-dir/host-secret", "missing/file"):
        with pytest.raises(OSError):
            open_regular(tree, path)
    os.close(open_regular(tree, "src/main.py"))
    assert _open_fds() == before


def test_the_returned_descriptor_blocks_normally(tree: Path) -> None:
    # Covers: NFR-SEC-008
    fd = open_regular(tree, "src/main.py")
    try:
        assert os.get_blocking(fd)
    finally:
        os.close(fd)


# --- scanning -----------------------------------------------------------------------------------


def test_scan_lists_items_without_following_links(
    tree: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Covers: NFR-SEC-008, FR-WS-005 (helper)
    os.mkfifo(tree / "pipe")
    os.link(tree / "src" / "main.py", tree / "hard")
    odd = os.fsencode(tree) + b"/odd-" + bytes([0x9B])
    os.close(os.open(odd, os.O_WRONLY | os.O_CREAT, 0o600))
    monkeypatch.chdir(tree)
    with socket.socket(socket.AF_UNIX) as server:
        server.bind("sock")
        found = {entry.path: entry for entry in scan(tree)}
    assert sorted(found) == [
        "hard",
        "inner",
        "leak",
        "linked-dir",
        "odd-" + chr(0xDC9B),
        "pipe",
        "sock",
        "src",
        "src/main.py",
    ]
    assert found["src"].kind is Kind.DIR
    assert found["src/main.py"].kind is Kind.FILE
    assert found["hard"].kind is Kind.FILE and found["hard"].stat.st_nlink == 2
    assert found["leak"].kind is Kind.SYMLINK
    assert found["leak"].target == str(tree.parent / "host-secret")
    assert found["inner"].target == "src/main.py"
    assert found["linked-dir"].kind is Kind.SYMLINK  # not descended
    assert found["pipe"].kind is Kind.OTHER
    assert found["sock"].kind is Kind.OTHER
    assert all(entry.target is None for entry in found.values() if entry.kind is not Kind.SYMLINK)


def test_scan_lists_parents_before_children_in_name_order(tmp_path: Path) -> None:
    # Covers: NFR-SEC-008
    for folder in ("b/y", "a/z", "a/x"):
        (tmp_path / folder).mkdir(parents=True)
    (tmp_path / "a" / "x" / "f").write_text("")
    assert [entry.path for entry in scan(tmp_path)] == ["a", "a/x", "a/x/f", "a/z", "b", "b/y"]


def test_scan_handles_deep_and_wide_trees_with_few_descriptors(tmp_path: Path) -> None:
    # Covers: NFR-SEC-008
    deep = tmp_path / "deep"
    deep.mkdir()
    current = deep
    for _ in range(40):
        current = current / "d"
        current.mkdir()
    for index in range(300):
        (tmp_path / "wide" / f"w{index:03}").mkdir(parents=True)
    soft, hard = resource.getrlimit(resource.RLIMIT_NOFILE)
    before = _open_fds()
    highest = max(int(fd) for fd in os.listdir("/proc/self/fd"))
    resource.setrlimit(resource.RLIMIT_NOFILE, (highest + 60, hard))  # far below 300 folders
    try:
        entries = scan(tmp_path)
    finally:
        resource.setrlimit(resource.RLIMIT_NOFILE, (soft, hard))
    assert len(entries) == 1 + 40 + 1 + 300
    assert _open_fds() == before


def _swap_on_open(monkeypatch: pytest.MonkeyPatch, folder: Path, replace: str) -> None:
    """Replace ``folder`` just before scan opens it, as a racing process would."""
    real_open = os.open
    swapped = []

    def _racing_open(path: Any, flags: int, *args: Any, **kwargs: Any) -> int:
        if path == folder.name and kwargs.get("dir_fd") is not None and not swapped:
            swapped.append(True)
            folder.rename(folder.with_name("moved"))
            if replace == "folder":
                folder.mkdir()
            else:
                folder.symlink_to(folder.parent.parent)
        return real_open(path, flags, *args, **kwargs)

    monkeypatch.setattr(files.os, "open", _racing_open)


@pytest.mark.parametrize("replace", ["folder", "symlink"])
def test_scan_stops_if_a_folder_is_swapped_under_it(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, replace: str
) -> None:
    # Covers: NFR-SEC-008
    root = tmp_path / "root"
    (root / "sub").mkdir(parents=True)
    _swap_on_open(monkeypatch, root / "sub", replace)
    before = _open_fds()
    with pytest.raises(OSError) as caught:
        scan(root)
    if replace == "folder":
        assert caught.value.errno == errno.ESTALE
    assert _open_fds() == before


# --- create_new (T2.4) ----------------------------------------------------------------------------


def test_create_new_writes_a_new_file_and_never_overwrites(tmp_path: Path) -> None:
    # Covers: FR-POL-002 (helper)
    files.create_new(tmp_path, "new.txt", b"data")
    assert (tmp_path / "new.txt").read_bytes() == b"data"
    with pytest.raises(FileExistsError):
        files.create_new(tmp_path, "new.txt", b"other")
    assert (tmp_path / "new.txt").read_bytes() == b"data"


def test_create_new_refuses_a_symlinked_root_and_bad_names(tmp_path: Path) -> None:
    # Covers: FR-POL-002 (helper)
    real = tmp_path / "real"
    real.mkdir()
    (tmp_path / "link").symlink_to(real)
    with pytest.raises(OSError):
        files.create_new(tmp_path / "link", "new.txt", b"data")
    assert list(real.iterdir()) == []
    for bad in ("", ".", "..", "a/b"):
        with pytest.raises(ValueError):
            files.create_new(real, bad, b"data")
