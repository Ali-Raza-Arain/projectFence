"""Escaping untrusted text for the terminal (CLI_SPEC § 1, "Untrusted text").

T1.6 adds the shared ``system.text.escape_untrusted()``; the two must agree.
"""

import unicodedata

# Characters that can hide, fake or reorder terminal output: control characters (Cc), format
# characters such as bidi overrides (Cf), and line and paragraph separators (Zl, Zp).
UNSAFE_CATEGORIES = frozenset({"Cc", "Cf", "Zl", "Zp"})


def one_line(text: str) -> str:
    """Escape every character that could break a one-line message or fool the terminal.

    A backslash is escaped too, so a real newline (shown as ``\\n``) and a literal backslash-n
    (shown as ``\\\\n``) can be told apart.
    """
    return "".join(
        "\\\\"
        if ch == "\\"
        else ch.encode("unicode_escape").decode("ascii")
        if unicodedata.category(ch) in UNSAFE_CATEGORIES
        else ch
        for ch in text
    )
