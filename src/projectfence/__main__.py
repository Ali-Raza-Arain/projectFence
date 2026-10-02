"""Allow ``python -m projectfence``."""

import sys

from projectfence.cli import main

if __name__ == "__main__":
    sys.exit(main())
