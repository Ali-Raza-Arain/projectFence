"""``make escape`` (scripts/escape.py, T6.2): a result per threat that never claims too much."""

import importlib.util
import os
import re
import sys
from pathlib import Path
from types import ModuleType

import pytest

REPO = Path(__file__).resolve().parents[2]


def _load() -> ModuleType:
    spec = importlib.util.spec_from_file_location("escape_script", REPO / "scripts" / "escape.py")
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules["escape_script"] = module
    spec.loader.exec_module(module)
    return module


escape = _load()
PASS, FAIL, NOT_RUN = escape.PASS, escape.FAIL, escape.NOT_RUN


def _tests(*rows: tuple[bool, bool, str]) -> list[object]:
    return [
        escape.Test({"TH-01": whole, "TH-15": whole}, inside, out) for whole, inside, out in rows
    ]


@pytest.mark.parametrize(
    ("threat", "rows", "wanted"),
    [
        ("TH-01", [(True, True, PASS), (True, False, PASS)], PASS),
        ("TH-01", [(False, True, PASS), (True, False, PASS)], PASS),
        ("TH-01", [], NOT_RUN),
        ("TH-01", [(True, False, PASS)], NOT_RUN),  # nothing ran in the sandbox
        ("TH-01", [(False, True, PASS)], NOT_RUN),  # only a part of the threat
        ("TH-01", [(True, True, PASS), (True, False, NOT_RUN)], NOT_RUN),
        ("TH-01", [(True, True, PASS), (False, False, FAIL)], FAIL),
        ("TH-01", [(True, True, NOT_RUN), (True, False, FAIL)], FAIL),
        ("TH-15", [(True, False, PASS)], PASS),  # host-side only, by design
    ],
)
def test_the_result_for_a_threat(
    threat: str, rows: list[tuple[bool, bool, str]], wanted: str
) -> None:
    # Covers: FR-VER-002
    assert escape.verdict(threat, _tests(*rows)) == wanted


# "TAGS" becomes "Covers" in the inner run, so ``make trace`` does not count these.
INNER = """
import pytest

# TAGS: TH-01
@pytest.mark.escape
@pytest.mark.parametrize("n", [1, 2])
def test_above(n):
    pass

@pytest.mark.escape
def test_fails():
    # TAGS: FR-AAA-001, TH-02
    assert False

@pytest.fixture
def broken():
    yield
    raise OSError

@pytest.mark.escape
def test_teardown_fails(broken):
    # TAGS: TH-03
    pass

@pytest.mark.escape
@pytest.mark.skip
def test_skipped():
    # TAGS: TH-04, TH-05 (part)
    pass

@pytest.mark.escape
def test_helper():
    # TAGS: TH-06 (helper)
    pass

def test_other():
    # TAGS: FR-AAA-001
    assert False
"""


def test_a_run_gives_a_line_per_threat(pytester: pytest.Pytester) -> None:
    # Covers: FR-VER-002
    pytester.makeini("[pytest]\nmarkers = escape: x")
    pytester.makepyfile(INNER.replace("TAGS", "Covers"))
    suite = escape.Suite()
    pytester.inline_run("-p", "no:cacheprovider", plugins=[suite])
    names = {f"TH-0{n}": f"threat {n}" for n in range(1, 7)}
    lines, passed = escape.report(names, suite.tests)
    assert [line.split("  ")[0].strip() for line in lines[:6]] == [
        *(PASS, FAIL, FAIL, NOT_RUN, NOT_RUN, NOT_RUN)
    ]
    assert lines[0] == "PASS     TH-01  threat 1  (tests: 2)"
    assert lines[-1] == "1 of 6 threats passed" and passed is False
    assert escape.report({"TH-01": "x"}, suite.tests)[1] is True
    assert escape.report({}, suite.tests)[1] is False


def test_every_threat_has_an_attack_in_the_suite() -> None:
    # Covers: FR-VER-001, FR-VER-003
    names = escape.threats()
    assert len(names) >= 25
    whole: dict[str, set[str]] = {}
    for folder in escape.FOLDERS:
        found = whole.setdefault(folder, set())
        for path in (REPO / folder).glob("test_*.py"):
            for covers in re.findall(r"# Covers:(.*)", path.read_text()):
                tags = escape._TAGS.TAGGED_ID.finditer(covers)
                found |= {match["id"] for match in tags if match["note"] is None}
    in_sandbox = whole["tests/escape"] & set(names)
    assert set(names) - in_sandbox == escape.HOST_ONLY  # exactly these, and no more
    assert whole["tests/unit"] | whole["tests/integration"] >= escape.HOST_ONLY


def test_it_refuses_root(monkeypatch: pytest.MonkeyPatch) -> None:
    # Covers: NFR-SEC-001
    monkeypatch.setattr(os, "geteuid", lambda: 0)
    monkeypatch.setattr(pytest, "main", lambda *_, **__: pytest.fail("the suite started"))
    assert escape.main() == 2


def test_without_the_runtime_nothing_is_a_pass(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    # Covers: FR-VER-002
    monkeypatch.setenv(escape.OPT_IN_VARIABLE, "1")
    monkeypatch.chdir(REPO)
    monkeypatch.setattr(escape, "missing", lambda environ: "podman: not found")
    seen = []

    def main(args: list[str], plugins: list[object]) -> int:
        seen.append(os.environ[escape.OPT_IN_VARIABLE])
        return 0

    monkeypatch.setattr(pytest, "main", main)
    assert escape.main() == 1 and seen == ["0"]
    out = capsys.readouterr().out
    assert "0 of 25 threats passed" in out and "did not run: podman: not found" in out


@pytest.mark.parametrize(("code", "wanted"), [(0, 0), (1, 1), (2, 1)])
def test_a_run_that_pytest_calls_failed_is_not_a_pass(
    monkeypatch: pytest.MonkeyPatch, code: int, wanted: int
) -> None:
    # Covers: FR-VER-002. For example a test file that cannot be loaded: its tests are unknown.
    monkeypatch.setenv(escape.OPT_IN_VARIABLE, "0")
    monkeypatch.chdir(REPO)
    monkeypatch.setattr(escape, "missing", lambda environ: None)
    monkeypatch.setattr(escape, "report", lambda names, tests: ([], True))
    monkeypatch.setattr(pytest, "main", lambda *_, **__: code)
    assert escape.main() == wanted


def test_no_program_that_gives_root_is_ever_started() -> None:
    # Covers: NFR-SEC-001. ``sudo`` appears only in the text of a fix the user runs.
    starts = re.compile(r"""\[\s*["'](sudo|su|pkexec|doas|run0)["']""")
    for path in (REPO / "src").rglob("*.py"):
        assert starts.search(path.read_text()) is None, path
