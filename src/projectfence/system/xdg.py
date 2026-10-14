"""XDG base folders (ARCHITECTURE § 4.1, the XDG Base Directory Specification).

ProjectFence keeps its data under ``$XDG_DATA_HOME/projectfence`` and its logs under
``$XDG_STATE_HOME/projectfence``.
- A variable that is unset, empty or not absolute is ignored, as the XDG spec says. The default
  under the home folder is then used.
- The home folder is ``$HOME`` if it is absolute, else the password database entry.
- A relative path is never returned, so nothing can land in the current folder, which is usually
  a project (golden rule 1).

The base folder is not checked for its owner (the XDG spec asks that only of
``XDG_RUNTIME_DIR``). ProjectFence's own ``projectfence/`` folder below it is checked, by
``system.files.private_dir``. Failures raise ``OSError``.
"""

import errno
import os
import pwd
from collections.abc import Mapping
from pathlib import Path

APP = "projectfence"


def home(environ: Mapping[str, str]) -> Path:
    """Return the absolute home folder: ``$HOME`` if absolute, else the password database."""
    value = environ.get("HOME", "")
    if not os.path.isabs(value):
        try:
            value = pwd.getpwuid(os.getuid()).pw_dir
        except KeyError as exc:
            raise OSError(errno.ENOENT, "no home folder") from exc
    if not os.path.isabs(value):
        raise OSError(errno.ENOENT, "no absolute home folder")
    return Path(value)


def _base(environ: Mapping[str, str], variable: str, default: tuple[str, ...]) -> Path:
    value = environ.get(variable, "")
    if os.path.isabs(value):
        return Path(value)
    return home(environ).joinpath(*default)


def data_home(environ: Mapping[str, str]) -> Path:
    """``$XDG_DATA_HOME``, default ``~/.local/share``."""
    return _base(environ, "XDG_DATA_HOME", (".local", "share"))


def state_home(environ: Mapping[str, str]) -> Path:
    """``$XDG_STATE_HOME``, default ``~/.local/state``."""
    return _base(environ, "XDG_STATE_HOME", (".local", "state"))
