"""Escaping untrusted text before it reaches a terminal (FR-REV-007, CLI_SPEC § 1).

Text that comes from a workspace (file names, contents, git output) is hostile input (golden
rule 3). It must never be able to hide, fake or reorder what the user sees, so every character
that a terminal could act on is shown as an escape instead:
- control characters (Unicode category Cc), such as ESC, CR, BEL and the C1 controls;
- format characters (Cf), such as bidi overrides and zero-width characters;
- line and paragraph separators (Zl, Zp);
- surrogates (Cs). Python decodes bytes that are not valid UTF-8, for example in a file name,
  to lone surrogates, and writes them back to the terminal as the raw bytes, which can be C1
  controls (found in the T1.6 review);
- unassigned code points (Cn). A newer Unicode version than Python's may make one a format
  character that the terminal knows (T1.6 review);
- the backslash itself, so an escape can never be confused with literal text.

``keep_newlines`` and ``keep_tabs`` let multi-line output, such as a diff, keep its layout.
"""

import unicodedata

UNSAFE_CATEGORIES = frozenset({"Cc", "Cf", "Cn", "Cs", "Zl", "Zp"})


def escape_untrusted(
    text: str, *, keep_newlines: bool = False, keep_tabs: bool = False, keep_backslash: bool = False
) -> str:
    """Return ``text`` with every terminal-active character escaped (see the module docstring).
    ``keep_backslash`` is only for a diff, whose caller names the files that hold escapes."""
    out = []
    for ch in text:
        if ch == "\\":
            out.append(ch if keep_backslash else "\\\\")
        elif (ch == "\n" and keep_newlines) or (ch == "\t" and keep_tabs):
            out.append(ch)
        elif unicodedata.category(ch) in UNSAFE_CATEGORIES:
            out.append(ch.encode("unicode_escape").decode("ascii"))
        else:
            out.append(ch)
    return "".join(out)
