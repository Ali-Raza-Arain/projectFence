"""Sample repositories built at test time (TESTING_STRATEGY § 4). Never committed as blobs.

``build_sample(base)`` makes ``base/repo`` with one of every kind SESSION_SPEC § 4 names. The
submodule is cloned from ``base/lib``; ``base/outside`` is the target of an outside symlink. git
runs hardened (``system.git``), with a fixed identity and file-protocol clones allowed for the
submodule only. The expected inspection is in ``SAMPLE_*`` below.
"""

import os
from pathlib import Path

from projectfence.system.git import git

IDENTITY = ("-c", "user.name=pf", "-c", "user.email=pf@local")
NEWLINE_NAME = "new\nline.txt"
BAD_UTF8_NAME = os.fsdecode(b"bad\xffname.txt")


def commit(repo: Path, message: str, *extra: str) -> None:
    git([*IDENTITY, *extra, "commit", "-q", "--no-verify", "-m", message], cwd=repo)


def new_repo(path: Path) -> Path:
    path.mkdir(parents=True)
    git(["init", "-q", "-b", "main"], cwd=path)
    return path


def build_sample(base: Path) -> Path:
    lib = new_repo(base / "lib")
    (lib / "lib.py").write_text("x = 1\n")
    git(["add", "-A"], cwd=lib)
    commit(lib, "lib")
    (base / "outside").write_text("not part of the project\n")

    repo = new_repo(base / "repo")
    files = {
        "a.txt": "a\n",
        "deleted.txt": "d\n",
        "changed.txt": "c\n",
        "pipe": "becomes a FIFO\n",
        "dir/x.txt": "x\n",
        NEWLINE_NAME: "n\n",
        BAD_UTF8_NAME: "b\n",
        ".gitignore": "*.log\nbuild/\nvendor/\n",
        ".gitattributes": "*.bin filter=lfs diff=lfs merge=lfs -text\n",
        "big.bin": "version https://git-lfs.github.com/spec/v1\noid sha256:00\nsize 1\n",
    }
    for name, text in files.items():
        (repo / name).parent.mkdir(parents=True, exist_ok=True)
        (repo / name).write_text(text)
    os.symlink("a.txt", repo / "link_in")
    os.symlink("../outside", repo / "link_out")
    os.symlink(str(repo / "a.txt"), repo / "link_abs")
    os.symlink("../repo/a.txt", repo / "link_back")  # comes back in only under this root name
    os.symlink("missing.txt", repo / "link_dangling")
    git(["add", "-A"], cwd=repo)
    commit(repo, "base")
    git(
        ["-c", "protocol.file.allow=always", "submodule", "add", "-q", str(lib), "sub"],
        cwd=repo,
    )
    commit(repo, "submodule")

    # The working tree now differs from the commit.
    (repo / "deleted.txt").unlink()
    (repo / "changed.txt").write_text("changed\n")
    (repo / "pipe").unlink()
    os.mkfifo(repo / "pipe")
    (repo / "untracked.txt").write_text("u\n")
    (repo / "app.log").write_text("ignored\n")
    (repo / "build").mkdir()
    (repo / "build" / "out.o").write_text("ignored\n")
    (repo / "empty").mkdir()
    new_repo(repo / "tools" / "other")  # a separate repository, not ignored (D64)
    (repo / "tools" / "other" / "f.txt").write_text("f\n")
    new_repo(repo / "vendor" / "dep")  # a separate repository inside an ignored folder
    (repo / "vendor" / "dep" / "g.txt").write_text("g\n")
    return repo


# (path, origin, kind, outside, lfs), sorted by the path's bytes.
SAMPLE_ITEMS = [
    (".gitattributes", "tracked", "file", False, False),
    (".gitignore", "tracked", "file", False, False),
    (".gitmodules", "tracked", "file", False, False),
    ("a.txt", "tracked", "file", False, False),
    (BAD_UTF8_NAME, "tracked", "file", False, False),
    ("big.bin", "tracked", "file", False, True),
    ("changed.txt", "tracked", "file", False, False),
    ("deleted.txt", "tracked", "missing", False, False),
    ("dir/x.txt", "tracked", "file", False, False),
    ("link_abs", "tracked", "symlink", True, False),
    ("link_back", "tracked", "symlink", True, False),
    ("link_dangling", "tracked", "symlink", False, False),
    ("link_in", "tracked", "symlink", False, False),
    ("link_out", "tracked", "symlink", True, False),
    (NEWLINE_NAME, "tracked", "file", False, False),
    ("pipe", "tracked", "special", False, False),
    ("sub/lib.py", "submodule", "file", False, False),
    ("untracked.txt", "untracked", "file", False, False),
]
SAMPLE_IGNORED = ["app.log", "build/out.o"]
SAMPLE_WARNINGS = [
    "the project has uncommitted changes; the copy includes them as they are",
    "submodule sub is copied read-only",
    "tools/other is a separate git repository inside the project and is not copied",
    "symlink link_abs points outside the project and is not copied",
    "symlink link_back points outside the project and is not copied",
    "symlink link_out points outside the project and is not copied",
    "1 Git LFS file is copied as checked out",
    "pipe is a special file and is not copied",
]
