"""The policy file that ``projectfence init`` writes (CLI_SPEC § 3.1, POLICY_SPEC § 4, FR-POL-001).

``DEFAULT_TEXT`` holds the default values with comments. A test checks that it parses to exactly
the default ``Policy()``, so the file and the built-in defaults can never drift apart.
"""

from pathlib import Path

from projectfence.errors import Category, ProjectFenceError
from projectfence.policy.loader import FILE_NAME
from projectfence.system.files import create_new

DEFAULT_TEXT = """\
# ProjectFence policy. Commit this file, so the rules travel with the project.
# Patterns are relative to the project root. A name without "/" matches at any depth,
# "dir/" matches a folder and everything in it, and "*" never crosses a "/".
version: 1

# Never copied into the sandbox. ".env.*" also matches files such as .env.example:
# to copy one, remove the pattern or replace it with narrower ones.
exclude:
  - ".env"
  - ".env.*"
  - "*.pem"
  - "*.key"
  - "secrets/"

# Copied, but the agent cannot change them.
read_only: []

# Gitignored files to copy anyway, unless they are excluded.
include: []

network:
  # Domains the agent may reach besides the Anthropic API, such as "pypi.org".
  allow: []
  # A blocked attempt is logged, and the session goes on. To end the session instead:
  # on_block: "end"
"""

EXISTS = f"{FILE_NAME} already exists"
EXISTS_FIX = "edit the existing file, or delete it first"


def create_default(project_root: Path) -> Path:
    """Write ``DEFAULT_TEXT`` to the policy file of ``project_root`` (a real folder).

    Never overwrites (FR-POL-002): if anything is already there, even a symlink, nothing is
    written and the error is a refusal (exit 7). Returns the path of the new file.
    """
    try:
        create_new(project_root, FILE_NAME, DEFAULT_TEXT.encode("utf-8"))
    except FileExistsError:
        raise ProjectFenceError(EXISTS, EXISTS_FIX, Category.REFUSED) from None
    except OSError as exc:
        # Only the reason, never the OSError text: it would carry the path.
        raise ProjectFenceError(
            f"could not create {FILE_NAME} ({exc.strerror or 'unknown reason'})",
            "check that you can write to the project folder",
            Category.PROJECT,
        ) from None
    return project_root / FILE_NAME
