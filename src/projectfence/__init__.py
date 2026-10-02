"""ProjectFence: run Claude Code on a protected copy of a project.

In development. Only ``projectfence --version`` exists so far; see docs/ for the plan.
"""

from importlib.metadata import PackageNotFoundError, version

try:
    __version__ = version("projectfence")
except PackageNotFoundError:  # running from a source tree that is not installed
    __version__ = "0+unknown"

__all__ = ["__version__"]
