"""The escape suite, with one result per threat (FR-VER-001 to 003, T6.2). Run ``make escape``.

It runs every test that names a threat of SECURITY_MODEL § 3 in a ``# Covers:`` comment:
- the escape tests (``tests/escape/``): attacks from inside the real sandbox;
- the host-side tests (``tests/unit/``, ``tests/integration/``): what ProjectFence does with a
  hostile workspace, policy or change set.

Then it prints one line per threat:
- ``FAIL``: a test that names the threat failed. The boundary may be broken on this machine.
- ``NOT RUN``: a test was skipped, or nothing here proves the threat. This is never a pass.
- ``PASS``: every test that names it ran and passed, at least one of them for the whole threat, and
  at least one in the real sandbox (except for the threats in ``HOST_ONLY``).

Exit 0 only if every threat passes, 1 otherwise, 2 if the suite cannot start. It refuses to run as
root: ProjectFence never needs it, and the results would say nothing about a normal user.
"""

import importlib.util
import inspect
import os
import re
import sys
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from types import ModuleType

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tests"))

from projectfence.envcheck import Status  # noqa: E402
from projectfence.sandbox.prerequisites import Sources, check_image  # noqa: E402
from support.markers import OPT_IN_VARIABLE, runtime_problem  # type: ignore[import-not-found]  # noqa: E402

FOLDERS = ("tests/unit", "tests/integration", "tests/escape")
NETWORK_IMAGE = "docker.io/library/busybox:1.36"  # for tests/escape/test_network.py
HOST_ONLY = frozenset({"TH-15", "TH-22", "TH-24"})  # TESTING_STRATEGY § 7
THREAT_NAME = re.compile(r"^\|\s*(TH-\d{2})\s*\|\s*([^|]+?)\s*\|")
FAIL, NOT_RUN, PASS = "FAIL", "NOT RUN", "PASS"


def _trace() -> ModuleType:
    """``scripts/trace.py``, which owns the format of the tags. The standard library has a module
    with the same name, so it is loaded by its path."""
    spec = importlib.util.spec_from_file_location("trace_tags", ROOT / "scripts" / "trace.py")
    if spec is None or spec.loader is None:
        raise SystemExit("error: scripts/trace.py cannot be loaded")
    module = importlib.util.module_from_spec(spec)
    sys.modules["trace_tags"] = module
    spec.loader.exec_module(module)
    return module


_TAGS = _trace()


def threats(root: Path = ROOT) -> dict[str, str]:
    """Every threat of the security model, with its text."""
    text = (root / "docs" / "security" / "SECURITY_MODEL.md").read_text(encoding="utf-8")
    rows = map(THREAT_NAME.match, text.splitlines())
    return {row[1]: row[2] for row in rows if row}


def named(function: object) -> dict[str, bool]:
    """The threats a test names: true if it covers the whole threat, false for ``(part)``. A
    ``(helper)`` proves nothing and is left out."""
    source = (inspect.getcomments(function) or "") + inspect.getsource(function)  # type: ignore[arg-type]
    found: dict[str, bool] = {}
    for line in source.splitlines():
        covers = _TAGS.COVERS.search(line)
        for match in _TAGS.TAGGED_ID.finditer(covers["rest"]) if covers else ():
            note = (match["note"] or "").lower()
            if match["id"].startswith("TH-") and "helper" not in note:
                found[match["id"]] = found.get(match["id"], False) or "part" not in note
    return found


@dataclass
class Test:
    threats: dict[str, bool]
    in_sandbox: bool
    outcome: str = NOT_RUN


@dataclass
class Suite:
    """A pytest plugin: keeps only the tests that name a threat, and records what they gave."""

    tests: dict[str, Test] = field(default_factory=dict)

    @pytest.hookimpl(trylast=True)
    def pytest_collection_modifyitems(
        self, config: pytest.Config, items: list[pytest.Item]
    ) -> None:
        kept: list[pytest.Item] = []
        dropped: list[pytest.Item] = []
        for item in items:
            found = named(item.function) if isinstance(item, pytest.Function) else {}
            if found:
                in_sandbox = item.get_closest_marker("escape") is not None
                self.tests[item.nodeid] = Test(found, in_sandbox)
            (kept if found else dropped).append(item)
        items[:] = kept
        config.hook.pytest_deselected(items=dropped)

    def pytest_runtest_logreport(self, report: pytest.TestReport) -> None:
        test = self.tests[report.nodeid]
        if report.failed:
            test.outcome = FAIL
        elif report.when == "call" and report.passed:  # not reached after a failed setup
            test.outcome = PASS


def verdict(threat: str, tests: list[Test]) -> str:
    """The result for one threat, from the tests that name it."""
    outcomes = {test.outcome for test in tests}
    if FAIL in outcomes:
        return FAIL
    whole = any(test.threats[threat] for test in tests)
    where = threat in HOST_ONLY or any(test.in_sandbox for test in tests)
    return PASS if outcomes == {PASS} and whole and where else NOT_RUN


def report(names: Mapping[str, str], tests: Mapping[str, Test]) -> tuple[list[str], bool]:
    """One line per threat, and whether all of them passed."""
    lines, passed = [], 0
    for threat, text in names.items():
        about = [test for test in tests.values() if threat in test.threats]
        result = verdict(threat, about)
        passed += result == PASS
        lines.append(f"{result:<7}  {threat}  {text}  (tests: {len(about)})")
    lines += ["", f"{passed} of {len(names)} threats passed"]
    return lines, bool(names) and passed == len(names)


def missing(environ: Mapping[str, str]) -> str | None:
    """Why the sandbox half cannot run here, with the fix, or ``None``."""
    problem = runtime_problem(environ)
    if problem is not None:
        return f"{problem} (see 'projectfence check')"
    for image, fix in ((None, "projectfence update"), (NETWORK_IMAGE, "podman pull")):
        row = check_image(environ, Sources(), image)
        if row.status is not Status.OK:
            command = fix if image is None else f"{fix} {image}"
            return f"the image is {row.detail}; run '{command}'"
    return None


def main() -> int:
    if os.geteuid() == 0:
        print("error: do not run the escape suite as root", file=sys.stderr)
        return 2
    problem = missing(os.environ)
    os.environ[OPT_IN_VARIABLE] = "1" if problem is None else "0"
    os.chdir(ROOT)
    suite = Suite()
    code = pytest.main(["-q", "-p", "no:cacheprovider", *FOLDERS], plugins=[suite])
    lines, passed = report(threats(), suite.tests)
    print("\n" + "\n".join(lines))
    if problem is not None:
        print(f"The tests in the sandbox did not run: {problem}")
    return 0 if passed and code == pytest.ExitCode.OK else 1


if __name__ == "__main__":
    sys.exit(main())
