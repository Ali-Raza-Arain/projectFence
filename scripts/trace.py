"""Requirement and threat traceability (NFR-MNT-001, T1.9). Run it with ``make trace``.

It reads:
- every MUST and MUST NOT requirement in ``docs/requirements/*.md`` (table rows);
- every threat in ``docs/security/SECURITY_MODEL.md`` (table rows);
- every ``# Covers:`` tag in ``tests/**/*.py``;
- the exception table in ``docs/engineering/TESTING_STRATEGY.md`` § 5: requirements that no
  automated test can prove, each with a reason and a step of the release checklist.

It prints:
- the requirements and threats that no test names;
- those that tests name only with "(part)" or "(helper)" after the ID, so a helper test is not
  mistaken for the whole requirement;
- tags that name an ID the docs do not define;
- the exceptions, and what is wrong with them.

Without an option it only reports: exit 0 whatever the gaps. With ``--strict`` (``make trace`` and
CI, T6.4) it exits 1 if anything above is left that no valid exception allows. Exit 2 if the docs
cannot be read or define nothing. It uses only the standard library, reads files and runs nothing.
"""

import argparse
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
ID_LIKE = re.compile(r"\b(?:N?FR|TH)-[A-Za-z0-9-]*")  # also a mistyped one, such as FR-APP-03
KNOWN_FORM = re.compile(r"N?FR-[A-Z]+-\d{3}|TH-\d{2}")
EXCEPTION_HEADER = ["Exception", "Reason", "Release checklist step"]
CHECKBOX = re.compile(r"^\s*- \[[ xX]\] ")
MANDATORY = {"MUST", "MUST NOT"}


@dataclass
class Trace:
    """What the docs define and what the tests name."""

    levels: dict[str, str] = field(default_factory=dict)  # requirement ID -> level
    threats: list[str] = field(default_factory=list)
    full: set[str] = field(default_factory=set)  # named at least once without (part)/(helper)
    partial: set[str] = field(default_factory=set)  # named only with (part)/(helper)
    unknown: dict[str, set[str]] = field(default_factory=dict)  # ID -> test files naming it
    exceptions: dict[str, str] = field(default_factory=dict)  # ID -> release checklist step
    bad_exceptions: list[str] = field(default_factory=list)  # what is wrong, one line each
    tags: int = 0
    files: int = 0

    @property
    def mandatory(self) -> list[str]:
        return [rid for rid, level in self.levels.items() if level in MANDATORY]

    def gaps(self, ids: Iterable[str]) -> list[str]:
        return [item for item in ids if item not in self.full and item not in self.partial]

    def only_partial(self, ids: Iterable[str]) -> list[str]:
        return [item for item in ids if item in self.partial]

    @property
    def problems(self) -> int:
        """What strict mode fails on: everything that no exception allows."""
        needed = self.mandatory + self.threats
        left = [
            i for i in self.gaps(needed) + self.only_partial(needed) if i not in self.exceptions
        ]
        return len(left) + len(self.unknown) + len(self.bad_exceptions)


def _key(item: str) -> tuple[str, int]:
    prefix, _, number = item.rpartition("-")
    return prefix, int(number) if number.isdecimal() else -1


def _cells(line: str) -> list[str]:
    return [cell.strip() for cell in line.strip().strip("|").split("|")]


def _exception_rows(text: str) -> list[list[str]]:
    """The rows of the exception table. If its header is missing, there are no exceptions."""
    rows: list[list[str]] = []
    inside = False
    for line in text.splitlines():
        if not line.lstrip().startswith("|"):
            inside = False
        elif _cells(line) == EXCEPTION_HEADER:
            inside = True
        elif inside and not set(line) <= set("|-: "):
            rows.append(_cells(line))
    return rows


def _read_exceptions(root: Path, trace: Trace) -> None:
    """Fill in the exceptions. Only a valid one hides a gap; every other one is a problem."""
    folder = root / "docs" / "engineering"
    rows = _exception_rows((folder / "TESTING_STRATEGY.md").read_text(encoding="utf-8"))
    checklist = (folder / "RELEASE_CHECKLIST.md").read_text(encoding="utf-8")
    proven = {
        item
        for line in checklist.splitlines()
        if CHECKBOX.match(line)
        for item in ID_LIKE.findall(line)
    }
    for row in rows:
        item, reason, step = [*row, "", "", ""][:3]
        name = item or "(no ID)"
        if len(row) != len(EXCEPTION_HEADER):
            problem = f"the row has {len(row)} cells instead of {len(EXCEPTION_HEADER)}"
        elif item not in trace.levels and item not in trace.threats:
            problem = "the docs do not define this ID"
        elif item in trace.exceptions:
            problem = "listed twice"
        elif not reason:
            problem = "no reason"
        elif not step:
            problem = "no release checklist step"
        elif item not in proven:
            problem = "no checkbox line in RELEASE_CHECKLIST.md names it"
        elif item in trace.full:
            problem = "no longer needed: a test covers it"
        elif item in trace.levels and trace.levels[item] not in MANDATORY:
            problem = f"not needed: the requirement is {trace.levels[item]}"
        else:
            trace.exceptions[item] = step
            continue
        trace.bad_exceptions.append(f"{name}: {problem}")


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
            for item in ID_LIKE.findall(covers["rest"]):
                if not KNOWN_FORM.fullmatch(item):  # mistyped: it must not vanish silently
                    trace.unknown.setdefault(item, set()).add(str(test.relative_to(root)))
        trace.files += tagged
    trace.full = named_fully
    trace.partial = named_partly - named_fully
    _read_exceptions(root, trace)
    return trace


def _block(title: str, ids: list[str]) -> list[str]:
    lines = [f"{title}: {len(ids) or 'none'}"]
    ordered = sorted(ids, key=_key)
    for start in range(0, len(ordered), 8):
        lines.append(
            "  " + "  ".join(f"{item:<11}" for item in ordered[start : start + 8]).rstrip()
        )
    return lines


def render(trace: Trace, strict: bool = False) -> str:
    """The report as text. Gaps with a valid exception stay in the lists, and are named below."""
    mandatory = trace.mandatory
    mode = "strict" if strict else "report"
    lines = [
        f"Trace ({mode} mode): {len(mandatory)} MUST requirements, {len(trace.threats)} threats, "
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
    lines.append(f"Exceptions, proven by the release checklist: {len(trace.exceptions) or 'none'}")
    for item in sorted(trace.exceptions, key=_key):
        lines.append(f"  {item}: {trace.exceptions[item]}")
    lines.append(f"Exceptions that are not valid: {len(trace.bad_exceptions) or 'none'}")
    lines.extend(f"  {problem}" for problem in trace.bad_exceptions)
    if strict:
        result = f"FAIL, {trace.problems} to fix" if trace.problems else "PASS"
        lines += ["", f"Result: {result}"]
    return "\n".join(lines) + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Requirements and threats that no test names.")
    parser.add_argument("--strict", action="store_true", help="exit 1 if there is a gap")
    parser.add_argument("root", nargs="?", type=Path, help="the repository (default: this one)")
    args = parser.parse_args(argv)
    strict: bool = args.strict
    root: Path = args.root or Path(__file__).resolve().parent.parent
    try:
        trace = read(root)
    except OSError as exc:
        print(f"error: cannot read the docs or tests ({exc.strerror})", file=sys.stderr)
        return 2
    if not trace.mandatory or not trace.threats:
        print("error: the docs define no MUST requirement or no threat", file=sys.stderr)
        return 2
    try:
        sys.stdout.write(render(trace, strict))
        sys.stdout.flush()
    except BrokenPipeError:  # for example `make trace | head`: stop quietly
        os.dup2(os.open(os.devnull, os.O_WRONLY), sys.stdout.fileno())
    return 1 if strict and trace.problems else 0


if __name__ == "__main__":
    sys.exit(main())
