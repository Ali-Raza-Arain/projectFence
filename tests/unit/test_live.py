"""The live look at a workspace (T7.4): real files and a real baseline, no container."""

import contextlib
import os
import socket
import time
from collections.abc import Iterator
from pathlib import Path

import pytest

from projectfence.workspace import live
from projectfence.workspace.baseline import create_repositories
from projectfence.workspace.live import LiveKind, LiveTree, Look


@pytest.fixture
def session(tmp_path: Path) -> Path:
    work = tmp_path / "session" / "workspace"
    (work / "src").mkdir(parents=True)
    (work / "a.txt").write_text("one\n")
    (work / "b.txt").write_text("two\n")
    (work / "src" / "app.py").write_text("x = 1\n")
    (work / "link").symlink_to("a.txt")
    (work / ".gitignore").write_text("build/\n")
    create_repositories(work.parent)
    return work.parent


def shown(look: Look) -> list[tuple[str, str, int]]:
    return [(change.kind.value, change.path, change.files) for change in look.changes]


def test_changed_added_and_deleted_files(session: Path) -> None:
    # Covers: FR-SES-009, NFR-SEC-008 (part)
    tree, work = LiveTree(session), session / "workspace"
    assert shown(tree.look()) == []  # the agent's own .git does not count
    (work / "a.txt").write_text("uno\n")  # the same size
    (work / "b.txt").chmod(0o755)
    (work / "link").unlink()
    (work / "link").symlink_to("b.txt")
    (work / "src" / "app.py").unlink()
    (work / "src" / "new.py").write_text("")
    look = tree.look()
    assert shown(look) == [
        ("changed", "a.txt", 1),
        ("changed", "b.txt", 1),
        ("changed", "link", 1),
        ("added", "src/new.py", 1),
        ("deleted", "src/app.py", 1),
    ]
    assert (look.unread, look.cut) == (0, False)


def test_a_new_folder_is_one_entry_even_if_git_ignores_it(session: Path) -> None:
    # Covers: FR-SES-009
    work = session / "workspace"
    for name in ("build/x/1", "build/x/2", "build/3", "src/pkg/4"):
        (work / name).parent.mkdir(parents=True, exist_ok=True)
        (work / name).write_text("")
    look = LiveTree(session).look()
    assert shown(look) == [("added", "build/", 3), ("added", "src/pkg/", 1)]
    assert look.count(LiveKind.ADDED) == 4


def test_links_are_not_followed_and_special_files_do_not_block(
    session: Path, tmp_path: Path
) -> None:
    # Covers: FR-SES-009, NFR-SEC-008
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "secret.txt").write_text("FAKE")
    work = session / "workspace"
    (work / "out").symlink_to(outside)
    (work / "a.txt").unlink()
    os.mkfifo(work / "a.txt")  # opening it for reading would wait for ever
    with socket.socket(socket.AF_UNIX) as sock:
        here = Path.cwd()
        os.chdir(work)  # a socket's path must be short
        try:
            sock.bind("sock")
        finally:
            os.chdir(here)
    (work / "src" / "app.py").unlink()
    (work / "src").rmdir()
    (work / "src").symlink_to(outside)  # a folder swapped for a link
    assert shown(LiveTree(session).look()) == [
        ("changed", "a.txt", 1),
        ("added", "out", 1),
        ("added", "sock", 1),
        ("added", "src", 1),
        ("deleted", "src/app.py", 1),
    ]


def test_a_planted_git_folder_has_no_say(session: Path) -> None:
    # Covers: NFR-SEC-008
    work = session / "workspace"
    (work / ".git" / "config").write_text("[core]\n\tfsmonitor = touch /tmp/never\n\tbare = x\n")
    (work / ".gitattributes").write_text("* text eol=crlf\n")
    (work / "b.txt").write_text("2\n")
    assert shown(LiveTree(session).look()) == [
        ("changed", "b.txt", 1),
        ("added", ".gitattributes", 1),
    ]


def test_what_disappears_or_changes_while_it_is_read_is_no_error(
    session: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Covers: FR-SES-009
    work = session / "workspace"
    real_stat, real_read = os.stat, os.read

    def stat_then_gone(path: object, **kwargs: object) -> os.stat_result:
        info = real_stat(path, **kwargs)  # type: ignore[call-overload]
        if path == "a.txt" and (work / "a.txt").exists():
            (work / "a.txt").unlink()
        if path == "src" and (work / "src").exists():
            (work / "src").rename(session / "moved")
        return info  # type: ignore[no-any-return]

    def read_while_it_grows(fd: int, size: int) -> bytes:
        with (work / "b.txt").open("a") as handle:
            handle.write("more")
        return real_read(fd, size)

    tree = LiveTree(session)
    with monkeypatch.context() as patch:
        patch.setattr(live.os, "stat", stat_then_gone)
        patch.setattr(live.os, "read", read_while_it_grows)
        first = tree.look()
    assert ("changed", "b.txt", 1) in shown(first)
    assert first.unread == 0  # gone is not "could not be read"
    assert shown(tree.look()) == [
        ("changed", "b.txt", 1),
        ("deleted", "a.txt", 1),
        ("deleted", "src/app.py", 1),
    ]


def test_what_is_swapped_after_the_first_look_at_it_is_not_opened(
    session: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Covers: NFR-SEC-008
    work, outside = session / "workspace", tmp_path / "outside"
    outside.mkdir()
    (outside / "secret.txt").write_text("FAKE")
    real_stat, real_read = os.stat, os.read
    reads: list[int] = []

    def stat_then_swapped(path: object, **kwargs: object) -> os.stat_result:
        info = real_stat(path, **kwargs)  # type: ignore[call-overload]
        if path == "src" and not (work / "src").is_symlink():
            (work / "src").rename(session / "moved")
            (work / "src").symlink_to(outside)
        if path == "a.txt":
            (work / "a.txt").unlink()
            (work / "a.txt").write_text("one\n")
        return info  # type: ignore[no-any-return]

    def read(fd: int, size: int) -> bytes:
        reads.append(os.fstat(fd).st_ino)
        return real_read(fd, size)

    tree = LiveTree(session)
    monkeypatch.setattr(live.os, "stat", stat_then_swapped)
    monkeypatch.setattr(live.os, "read", read)
    look = tree.look()
    assert not any("secret" in path or path == "src/" for _, path, _ in shown(look))
    assert real_stat(work / "a.txt").st_ino not in reads


def test_an_empty_file_that_became_a_fifo_is_changed(tmp_path: Path) -> None:
    # Covers: FR-SES-009
    work = tmp_path / "session" / "workspace"
    work.mkdir(parents=True)
    (work / "empty").write_text("")
    create_repositories(work.parent)
    (work / "empty").unlink()
    os.mkfifo(work / "empty")
    assert shown(LiveTree(work.parent).look()) == [("changed", "empty", 1)]


def test_only_the_git_folder_at_the_top_is_left_out(session: Path) -> None:
    # Covers: FR-SES-009
    nested = session / "workspace" / "src" / ".git"
    nested.mkdir()
    (nested / "config").write_text("")
    assert shown(LiveTree(session).look()) == [("added", "src/.git/", 1)]


def test_an_unreadable_file_is_counted(session: Path) -> None:
    # Covers: FR-SES-009
    (session / "workspace" / "a.txt").chmod(0)
    look = LiveTree(session).look()
    assert shown(look) == [] and look.unread == 1


def test_an_unreadable_folder_is_counted_and_not_called_deleted(session: Path) -> None:
    # Covers: FR-SES-009
    folder = session / "workspace" / "src"
    folder.chmod(0)
    try:
        look = LiveTree(session).look()
    finally:
        folder.chmod(0o755)
    assert shown(look) == [] and look.unread == 1


def test_the_work_is_bounded(session: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    # Covers: FR-SES-009
    work = session / "workspace"
    (work / "d1" / "d2" / "d3").mkdir(parents=True)
    (work / "d1" / "d2" / "d3" / "deep").write_text("")
    with monkeypatch.context() as patch:
        patch.setattr(live, "MAX_DEPTH", 3)
        assert LiveTree(session).look().unread == 1
    monkeypatch.setattr(live, "MAX_ITEMS", 2)
    look = LiveTree(session).look()
    assert look.cut and look.count(LiveKind.DELETED) == 0  # unseen is not deleted
    folder = os.open(work, os.O_RDONLY)
    try:
        assert len(live._names(folder)) == 4  # a folder with millions of names is not read whole
    finally:
        os.close(folder)


@pytest.mark.parametrize("git_first", [True, False])
def test_a_cut_list_says_so_wherever_the_git_folder_is(
    session: Path, monkeypatch: pytest.MonkeyPatch, git_first: bool
) -> None:
    # Covers: FR-SES-009
    real = os.scandir  # its order depends on the file system

    @contextlib.contextmanager
    def in_order(folder: int) -> Iterator[Iterator[os.DirEntry[str]]]:
        with real(folder) as entries:
            yield iter(sorted(entries, key=lambda e: (e.name == ".git") != git_first))

    monkeypatch.setattr(live.os, "scandir", in_order)
    work = session / "workspace"
    (work / "src" / "app.py").unlink()
    (work / "src").rmdir()  # so that nothing below the top fills the count
    top = len(os.listdir(work)) - 1  # without .git
    monkeypatch.setattr(live, "MAX_ITEMS", top - 1)
    assert LiveTree(session).look().cut


def test_an_unchanged_file_is_hashed_only_once(
    session: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Covers: FR-SES-009
    tree = LiveTree(session)
    hashed: list[str] = []
    real = LiveTree._blob

    def count(self: LiveTree, item: live._Item) -> str | None:
        hashed.append(item.path)
        return real(self, item)

    monkeypatch.setattr(LiveTree, "_blob", count)
    tree.look()
    tree.look()
    assert hashed.count("a.txt") == 2  # written a moment ago: the clock is too coarse to trust
    later = time.time_ns() + 10 * live.FRESH_NS
    monkeypatch.setattr(live.time, "time_ns", lambda: later)
    tree.look()
    hashed.clear()
    tree.look()
    assert hashed == []
    (session / "workspace" / "a.txt").write_text("uno\n")
    assert shown(tree.look()) == [("changed", "a.txt", 1)]


def test_looking_changes_nothing(session: Path) -> None:
    # Covers: FR-SES-009
    def state() -> dict[str, tuple[int, int]]:
        found = {}
        for folder, folders, files in os.walk(session):
            for name in [*folders, *files]:
                info = os.lstat(os.path.join(folder, name))
                found[os.path.join(folder, name)] = (info.st_mtime_ns, info.st_ctime_ns)
        return found

    (session / "workspace" / "a.txt").write_text("other\n")
    before = state()
    LiveTree(session).look()
    assert state() == before
