"""Hardened git (ARCHITECTURE § 9; recipe proven in the T0.6 spike).

Every git call ProjectFence makes goes through ``git()``:
- **No system or global configuration**, and ``HOME`` points nowhere, so no user setting changes
  behavior.
- **Nothing in a repository's own configuration can run code:** hooks point at an empty path,
  fsmonitor and the pager are off, and ``diff``, ``log`` and ``show`` always get
  ``--no-ext-diff --no-textconv``. Filters come from attributes: neutralize them for a workspace.
- **No background work:** automatic gc and maintenance are off, so nothing outlives the call
  (NFR-REL-005).
- **No network:** ``protocol.allow=never``. ProjectFence never needs a remote.
- **No signing:** ``commit.gpgSign`` and ``tag.gpgSign`` are off, so a repository's
  ``gpg.program`` never runs.
- **File names are literal** (``GIT_LITERAL_PATHSPECS``), so ``*``, ``?`` or ``[`` in a name
  never match other files. They are passed after ``--`` (``with_paths``) or NUL-separated
  (``nul_separated``), never inside a string.
- **The repository's attributes can be neutralized** with ``neutralize_attributes=True``
  (``GIT_ATTR_SOURCE`` = the empty tree). Use it whenever the work tree is a workspace (D32). It
  is refused for ``apply``, which crashes on git 2.43 when it is set (T0.6). Apply runs in the
  trusted original anyway.
"""

from collections.abc import Iterable, Sequence
from pathlib import Path

from projectfence.errors import Category
from projectfence.system.run import Result, run

EMPTY_TREE = "4b825dc642cb6eb9a060e54bf8d69288fbee4904"
DEFAULT_TIMEOUT = 120.0

HARDENED_CONFIG: tuple[str, ...] = (
    "core.hooksPath=/dev/null",
    "core.fsmonitor=false",
    "core.attributesFile=/dev/null",
    "core.pager=cat",
    "core.quotePath=false",  # readable names in a diff; control characters stay quoted
    "core.autocrlf=false",
    "gc.auto=0",
    "maintenance.auto=false",
    "protocol.allow=never",
    "commit.gpgSign=false",  # a repository could name any program as gpg.program
    "tag.gpgSign=false",
)

# Subcommands that can run an external diff or a text conversion from the repository's own
# configuration. A setting cannot be unset with ``-c`` (``diff.external=`` makes git try to run an
# empty command, found in T1.5), so these get ``--no-ext-diff --no-textconv`` instead.
_DIFF_FAMILY = frozenset({"diff", "log", "show"})
_DIFF_GUARDS = ("--no-ext-diff", "--no-textconv")

_PROTECTED = ("core.", "protocol.", "gc.", "maintenance.")
_PROTECTED_NAMES = frozenset(s.split("=", 1)[0].lower() for s in HARDENED_CONFIG)

HARDENED_ENV: dict[str, str] = {
    "GIT_CONFIG_NOSYSTEM": "1",
    "GIT_CONFIG_GLOBAL": "/dev/null",
    "HOME": "/nonexistent",
    "XDG_CONFIG_HOME": "/nonexistent",
    "GIT_TERMINAL_PROMPT": "0",
    "GIT_OPTIONAL_LOCKS": "0",
    "GIT_LITERAL_PATHSPECS": "1",
    "GIT_PAGER": "cat",
}


def git(
    args: Sequence[str],
    *,
    cwd: str | Path | None = None,
    git_dir: str | Path | None = None,
    work_tree: str | Path | None = None,
    index_file: str | Path | None = None,
    neutralize_attributes: bool = False,
    config: Sequence[str] = (),
    input: bytes | None = None,
    timeout: float = DEFAULT_TIMEOUT,
    check: bool = True,
    category: Category = Category.ENVIRONMENT,
) -> Result:
    """Run ``git <args>`` hardened. See the module docstring for what that means.

    ``config`` adds ``-c name=value`` settings after the hardened ones, such as a commit identity
    (T2.8). A setting may not name ``core.*``, ``protocol.*``, ``gc.*`` or ``maintenance.*``, so
    the hardening can never be undone through it.
    """
    if isinstance(args, str | bytes) or not args:
        raise TypeError("git() needs a non-empty list of arguments")
    if isinstance(config, str | bytes):
        raise TypeError("config is a list of name=value settings")
    for setting in config:
        name = setting.split("=", 1)[0].lower()
        if "=" not in setting or name.startswith(_PROTECTED) or name in _PROTECTED_NAMES:
            raise ValueError("config may not change a hardened setting")
    if neutralize_attributes and args[0] == "apply":
        raise ValueError("never set GIT_ATTR_SOURCE for 'git apply' (it crashes on git 2.43)")
    env = dict(HARDENED_ENV)
    if index_file is not None:
        env["GIT_INDEX_FILE"] = str(index_file)
    if neutralize_attributes:
        env["GIT_ATTR_SOURCE"] = EMPTY_TREE
    command = ["git", "--no-pager"]
    for setting in (*HARDENED_CONFIG, *config):
        command += ["-c", setting]
    if git_dir is not None:
        command.append(f"--git-dir={git_dir}")
    if work_tree is not None:
        command.append(f"--work-tree={work_tree}")
    command.append(args[0])
    if args[0] in _DIFF_FAMILY:
        command += _DIFF_GUARDS
    command += list(args[1:])
    return run(
        command,
        timeout=timeout,
        env=env,
        cwd=cwd,
        input=input,
        check=check,
        category=category,
    )


def with_paths(args: Sequence[str], paths: Iterable[str]) -> list[str]:
    """Return ``args`` followed by ``--`` and ``paths``, so no path is ever read as an option."""
    return [*args, "--", *paths]


def nul_separated(paths: Iterable[str]) -> bytes:
    """Encode ``paths`` as NUL-separated input for ``--pathspec-from-file=-`` (with
    ``--pathspec-file-nul``)."""
    out = bytearray()
    for path in paths:
        if "\0" in path:
            raise ValueError("a path cannot contain a NUL byte")
        out += path.encode("utf-8", "surrogateescape") + b"\0"
    return bytes(out)
