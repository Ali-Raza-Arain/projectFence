"""ProjectFence: run Claude Code on a protected copy of a project.

The program is the ``projectfence`` command (``projectfence.cli``). There is no public Python API.
"""

from importlib.metadata import PackageNotFoundError, version

try:
    __version__ = version("projectfence")
except PackageNotFoundError:  # running from a source tree that is not installed
    __version__ = "0+unknown"

__all__ = ["__version__"]
