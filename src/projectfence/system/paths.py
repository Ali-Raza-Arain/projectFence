"""Path containment (NFR-SEC-005, CODING_STANDARDS § 4 "Path containment").

``inside(root, path)`` is the single containment check in the code base. It resolves ``path``
on disk the way the kernel would, following symlinks and ``..``, and says whether the result
stays inside ``root``. So:
- ``..`` that climbs out of ``root`` is outside;
- an absolute path is judged by where it points;
- a symlink that leads out of ``root``, even a dangling one, is outside;
- a path that does not exist yet is judged by its existing parents, so a change set's new file
  under a symlinked folder is caught.

``inside`` answers for the moment it is called. Code that then reads or writes must still use the
descriptor-based helpers in ``system.files``, which refuse symlinks and ``..`` at use time.
"""

import os
from pathlib import Path


def inside(root: str | Path, path: str | Path) -> bool:
    """True if ``path`` (relative to ``root``, or absolute) resolves to ``root`` or below it.

    Raises ``ValueError`` if either path holds a NUL character.
    """
    real_root = os.path.realpath(root)
    real = os.path.realpath(os.path.join(root, path))  # join keeps only an absolute ``path``
    return real == real_root or real.startswith(real_root.rstrip(os.sep) + os.sep)
