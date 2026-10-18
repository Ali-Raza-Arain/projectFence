"""Requirement and threat traceability (NFR-MNT-001, T1.9). Run it with ``make trace``.

It reads:
- every MUST and MUST NOT requirement in ``docs/requirements/*.md`` (table rows);
- every threat in ``docs/security/SECURITY_MODEL.md`` (table rows);
- every ``# Covers:`` tag in ``tests/**/*.py``.

It prints:
- the requirements and threats that no test names;
- those that tests name only with "(part)" or "(helper)" after the ID, so a helper test is not
  mistaken for the whole requirement;
- tags that name an ID the docs do not define.

Report mode (now): exit 0 whatever the gaps. Strict mode, which fails on gaps, comes in M6. Exit 2
if the docs cannot be read or define nothing. It uses only the standard library, reads files and
runs nothing.
"""

import os
import re
import sys
from collections.abc import Iterable
from dataclasses import dataclass, field
from pathlib import Path

REQUIREMENT_ROW = re.compile(
    r"^\|\s*(?P<id>N?FR-[A-Z]+-\d{3})\s*\|\s*(?P<level>MUST NOT|MUST|SHOULD NOT|SHOULD|MAY)\s*\|"
)
THREAT_ROW = re.compile(r"^\|\s*(?P<id>TH-\d{2})\s*\|")
COVERS = re.compile(r"#\s*Covers:(?P<rest>.*)")
TAGGED_ID = re.compile(r"(?P<id>N?FR-[A-Z]+-\d{3}|TH-\d{2})(?:\s*\((?P<note>[^)]*)\))?")
MANDATORY = {"MUST", "MUST NOT"}


@dataclass
class Trace:
    """What the docs define and what the tests name."""

    levels: dict[str, str] = field(default_factory=dict)  # requirement ID -> level
    threats: list[str] = field(default_factory=list)
    full: set[str] = field(default_factory=set)  # named at least once without (part)/(helper)
    partial: set[str] = field(default_factory=set)  # named only with (part)/(helper)
    unknown: dict[str, set[str]] = field(default_factory=dict)  # ID -> test files naming it
    tags: int = 0
    files: int = 0

    @property
    def mandatory(self) -> list[str]:
        return [rid for rid, level in self.levels.items() if level in MANDATORY]

    def gaps(self, ids: Iterable[str]) -> list[str]:
        return [item for item in ids if item not in self.full and item not in self.partial]

    def only_partial(self, ids: Iterable[str]) -> list[str]:
        return [item for item in ids if item in self.partial]


def _key(item: str) -> tuple[str, int]:
    prefix, _, number = item.rpartition("-")
    return prefix, int(number)


def read(root: Path) -> Trace:
    """Collect the IDs from the docs under ``root`` and the tags from its tests."""
    trace = Trace()
    for doc in sorted((root / "docs" / "requirements").glob("*.md")):
        for line in doc.read_text(encoding="utf-8").splitlines():
            if match := REQUIREMENT_ROW.match(line):
                trace.levels[match["id"]] = match["level"]
    model = root / "docs" / "security" / "SECURITY_MODEL.md"
    for line in model.read_text(encoding="utf-8").splitlines():
        if match := THREAT_ROW.match(line):
            trace.threats.append(match["id"])
    known = set(trace.levels) | set(trace.threats)
    named_fully: set[str] = set()
    named_partly: set[str] = set()
    for test in sorted((root / "tests").rglob("*.py")):
        tagged = False
        for line in test.read_text(encoding="utf-8").splitlines():
            if not (covers := COVERS.search(line)):
                continue
            for match in TAGGED_ID.finditer(covers["rest"]):
                tagged = True
                trace.tags += 1
                item, note = match["id"], (match["note"] or "").lower()
                if item not in known:
                    trace.unknown.setdefault(item, set()).add(str(test.relative_to(root)))
                elif "part" in note or "helper" in note:
                    named_partly.add(item)
                else:
                    named_fully.add(item)
        trace.files += tagged
    trace.full = named_fully
    trace.partial = named_partly - named_fully
    return trace


def _block(title: str, ids: list[str]) -> list[str]:
    lines = [f"{title}: {len(ids) or 'none'}"]
    ordered = sorted(ids, key=_key)
    for start in range(0, len(ordered), 8):
        lines.append(
            "  " + "  ".join(f"{item:<11}" for item in ordered[start : start + 8]).rstrip()
        )
    return lines


def render(trace: Trace) -> str:
    """The report as text."""
    mandatory = trace.mandatory
    lines = [
        f"Trace (report mode): {len(mandatory)} MUST requirements, {len(trace.threats)} threats, "
        f"{trace.tags} tags in {trace.files} test files",
        "",
        *_block("MUST requirements no test names", trace.gaps(mandatory)),
        *_block("Threats no test names", trace.gaps(trace.threats)),
        *_block(
            "Named only in part or by a helper test", trace.only_partial(mandatory + trace.threats)
        ),
        f"Tags naming IDs the docs do not define: {len(trace.unknown) or 'none'}",
    ]
    for item in sorted(trace.unknown, key=_key):
        lines.append(f"  {item}: {', '.join(sorted(trace.unknown[item]))}")
    return "\n".join(lines) + "\n"


def main(argv: list[str] | None = None) -> int:
    args = sys.argv[1:] if argv is None else argv
    root = Path(args[0]) if args else Path(__file__).resolve().parent.parent
    try:
        trace = read(root)
    except OSError as exc:
        print(f"error: cannot read the docs or tests ({exc.strerror})", file=sys.stderr)
        return 2
    if not trace.mandatory or not trace.threats:
        print("error: the docs define no MUST requirement or no threat", file=sys.stderr)
        return 2
    try:
        sys.stdout.write(render(trace))
        sys.stdout.flush()
    except BrokenPipeError:  # for example `make trace | head`: stop quietly
        os.dup2(os.open(os.devnull, os.O_WRONLY), sys.stdout.fileno())
    return 0


if __name__ == "__main__":
    sys.exit(main())
