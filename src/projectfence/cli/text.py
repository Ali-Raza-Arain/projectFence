"""Escaping for one-line terminal messages (CLI_SPEC § 1, "Untrusted text").

``one_line`` is ``system.text.escape_untrusted`` with nothing kept, so there is a single escaping
rule in the code base (T1.6).
"""

from projectfence.system.text import UNSAFE_CATEGORIES, escape_untrusted

__all__ = ["UNSAFE_CATEGORIES", "one_line"]


def one_line(text: str) -> str:
    """Escape every character that could break a one-line message or fool the terminal."""
    return escape_untrusted(text)
