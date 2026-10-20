"""Policy patterns (POLICY_SPEC § 3; FR-POL-008, FR-POL-009).

A pattern selects paths relative to the project root, with ``/`` between segments. Matching is
case-sensitive, and works on the text of the path only; it never touches the file system.

- No ``/`` (apart from a trailing one): that name at any depth. A ``/`` anywhere else (leading
  or inside): anchored to the project root.
- ``*`` is any run of characters except ``/``, ``?`` is one character except ``/``, and ``**`` is
  any number (zero or more) of whole segments. Every other character is literal. ``*`` and ``?``
  also match a leading dot, so ``*.pem`` matches ``.server.pem``.
- **A path matches when the path itself or any of its parent folders matches** (§ 3). So
  ``secrets/`` covers everything under any folder named ``secrets``. A trailing ``/`` changes
  nothing else: a file or symlink named ``secrets`` matches too (owner decision 2026-11-19, fail
  closed). The pattern therefore needs no "folder only" flag and the caller no file type.

Rejected (``problem()``): empty patterns; empty, ``.`` or ``..`` segments; a leading ``!``;
``[``; backslashes; ``**`` that is not a whole segment; host paths: ``~`` or ``~/...``, and a
pattern with a leading ``/`` whose first segment is the first segment of the project's real
location (``host_top``, such as ``home``; owner decision 2026-11-19). The last rule compares the
literal first segment only, so ``/*/config.json`` stays valid.

Paths given to ``matches`` must already be normal and relative: the caller resolves ``.`` and
``..`` and checks containment first (FR-POL-009, ``system.paths.inside``). Anything else raises
``ValueError``: fail closed.
"""

from collections.abc import Iterable
from dataclasses import dataclass

_ANY = None  # the "**" segment


def problem(text: str, *, host_top: str | None) -> tuple[str, str] | None:
    """``(message, fix)`` if ``text`` is a rejected pattern, else ``None``."""
    body = text[1:] if text.startswith("/") else text
    body = body[:-1] if body.endswith("/") else body
    if not body:
        return "pattern is empty", "remove it, or write a path such as 'secrets/'"
    if "\\" in text:
        return "pattern may not contain a backslash", "use '/' between folders"
    if text.startswith("!"):
        return (
            "negation ('!') is not supported",
            "remove the pattern, or replace it with narrower ones",
        )
    if "[" in text:
        return "character classes ('[...]') are not supported", "use '?' for one character"
    if text == "~" or text.startswith("~/"):
        return "pattern looks like a host path", "write the path relative to the project root"
    segments = body.split("/")
    if ".." in segments:
        return "pattern may not contain '..'", "use a path inside the project, relative to its root"
    if "" in segments:
        return "pattern has an empty segment ('//')", "remove the extra '/'"
    if "." in segments:
        return (
            "pattern may not contain a '.' segment",
            "remove the './'; a pattern with '/' already starts at the project root",
        )
    if any("**" in segment and segment != "**" for segment in segments):
        return "'**' must be a whole segment, such as 'docs/**/x.md'", "use '*' inside a name"
    if text.startswith("/") and host_top is not None and segments[0] == host_top:
        return (
            "pattern looks like an absolute host path",
            "write the path relative to the project root; a leading '/' already means the root"
            f" (for a project folder with this name, write '{host_top}/**')",
        )
    return None


def _glob(part: str, name: str) -> bool:
    """``*`` and ``?`` against one segment, in O(len(part) * len(name)) at worst.

    No regular expression: a backtracking engine takes exponential time on a pattern such as
    ``*a*a*a*a*b``, and the policy file comes from the (untrusted) project. Segments never hold
    ``/``, so ``*`` and ``?`` cannot cross one.
    """
    p = n = 0
    star, mark = -1, 0
    while n < len(name):
        if p < len(part) and part[p] == "*":
            star, mark = p, n  # first try: the star matches nothing
            p += 1
        elif p < len(part) and part[p] in ("?", name[n]):
            p += 1
            n += 1
        elif star >= 0:
            mark += 1  # backtrack: the last star takes one more character
            p, n = star + 1, mark
        else:
            return False
    while p < len(part) and part[p] == "*":
        p += 1
    return p == len(part)


def _names(path: str) -> list[str]:
    """The segments of a normal relative path. Raises ``ValueError`` for anything else."""
    if not isinstance(path, str) or "\0" in path:
        raise ValueError("a pattern is matched only against a normal path relative to the root")
    names = path.split("/")
    if any(name in ("", ".", "..") for name in names):
        raise ValueError("a pattern is matched only against a normal path relative to the root")
    return names


@dataclass(frozen=True)
class Pattern:
    """One checked pattern. Build it with ``Pattern.compile``."""

    text: str
    parts: tuple[str | None, ...]  # None is "**"

    @classmethod
    def compile(cls, text: str, *, host_top: str | None = None) -> "Pattern":
        """Raises ``ValueError`` if ``text`` is a rejected pattern (fail closed)."""
        found = problem(text, host_top=host_top)
        if found is not None:
            raise ValueError(found[0])
        body = text.removesuffix("/")
        anchored = "/" in body
        body = body.removeprefix("/")
        parts = tuple(_ANY if part == "**" else part for part in body.split("/"))
        return cls(text, parts if anchored else (_ANY, *parts))

    def _closure(self, states: set[int]) -> set[int]:
        out = set(states)
        for start in states:
            index = start
            while index < len(self.parts) and self.parts[index] is _ANY:
                index += 1
                out.add(index)
        return out

    def matches(self, path: str) -> bool:
        """True if the pattern selects ``path`` itself or one of its parent folders."""
        end = len(self.parts)
        states = self._closure({0})
        for name in _names(path):
            step: set[int] = set()
            for index in states:
                if index == end:
                    continue
                part = self.parts[index]
                if part is _ANY:
                    step.add(index)
                elif _glob(part, name):
                    step.add(index + 1)
            states = self._closure(step)
            if end in states:
                return True
            if not states:
                return False
        return False


@dataclass(frozen=True)
class PatternSet:
    """A list of patterns, such as ``Policy.exclude``."""

    patterns: tuple[Pattern, ...]

    @classmethod
    def compile(cls, texts: Iterable[str], *, host_top: str | None = None) -> "PatternSet":
        return cls(tuple(Pattern.compile(text, host_top=host_top) for text in texts))

    def match(self, path: str) -> Pattern | None:
        """The first pattern that selects ``path`` (or a parent folder of it), or ``None``."""
        _names(path)  # check the path even when the list is empty
        return next((pattern for pattern in self.patterns if pattern.matches(path)), None)

    def matches(self, path: str) -> bool:
        return self.match(path) is not None
