"""The trace script (T1.9), on small fake repositories and on this one."""

import importlib.util
import sys
from pathlib import Path
from types import ModuleType

import pytest

REPO = Path(__file__).resolve().parents[2]


def _load() -> ModuleType:
    spec = importlib.util.spec_from_file_location("trace_script", REPO / "scripts" / "trace.py")
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules["trace_script"] = module  # dataclasses look the module up by name
    spec.loader.exec_module(module)
    return module


trace = _load()

REQUIREMENTS = """\
| ID | Level | Requirement |
|---|---|---|
| FR-AAA-001 | MUST | covered |
| FR-AAA-002 | MUST NOT | not covered |
| FR-AAA-003 | SHOULD | optional, never a gap |
| NFR-BBB-001 | MUST | covered only by a helper |
| NFR-BBB-002 | MUST | covered in part and fully |
"""
THREATS = """\
| ID | Threat |
|---|---|
| TH-01 | covered |
| TH-02 | not covered |
"""
TAG = "# " + "Covers:"  # split, so the real trace never reads these fake tags
TESTS = f"""\
def test_one() -> None:
    {TAG} FR-AAA-001, TH-01 (both reported, first code), CLI_SPEC § 2
    {TAG} NFR-BBB-001 (helper), NFR-BBB-002 (part)
    {TAG} FR-ZZZ-009, NFR-BBB-002
    pass
"""


def _repo(tmp_path: Path, tests: str = TESTS) -> Path:
    (tmp_path / "docs" / "requirements").mkdir(parents=True)
    (tmp_path / "docs" / "security").mkdir()
    (tmp_path / "tests" / "unit").mkdir(parents=True)
    (tmp_path / "docs" / "requirements" / "REQ.md").write_text(REQUIREMENTS)
    (tmp_path / "docs" / "security" / "SECURITY_MODEL.md").write_text(THREATS)
    (tmp_path / "tests" / "unit" / "test_x.py").write_text(tests)
    (tmp_path / "docs" / "engineering").mkdir()
    _exceptions(tmp_path)
    return tmp_path


def _exceptions(repo: Path, *rows: str, checklist: str = "") -> None:
    table = "| Exception | Reason | Release checklist step |\n|---|---|---|\n" + "\n".join(rows)
    (repo / "docs" / "engineering" / "TESTING_STRATEGY.md").write_text(f"text\n\n{table}\n")
    (repo / "docs" / "engineering" / "RELEASE_CHECKLIST.md").write_text(checklist)


# Covers everything mandatory in REQUIREMENTS and THREATS.
COMPLETE = f"{TAG} FR-AAA-001, FR-AAA-002, NFR-BBB-001, NFR-BBB-002, TH-01, TH-02\n"


def test_it_finds_the_gaps(tmp_path: Path) -> None:
    # Covers: NFR-MNT-001
    found = trace.read(_repo(tmp_path))
    assert found.mandatory == ["FR-AAA-001", "FR-AAA-002", "NFR-BBB-001", "NFR-BBB-002"]
    assert found.gaps(found.mandatory) == ["FR-AAA-002"]
    assert found.gaps(found.threats) == ["TH-02"]
    assert found.only_partial(found.mandatory) == ["NFR-BBB-001"]
    assert found.unknown == {"FR-ZZZ-009": {"tests/unit/test_x.py"}}
    assert (found.tags, found.files) == (6, 1)


def test_the_report_lists_each_kind_of_gap(tmp_path: Path) -> None:
    # Covers: NFR-MNT-001
    text = trace.render(trace.read(_repo(tmp_path)))
    assert "4 MUST requirements, 2 threats, 6 tags in 1 test files" in text
    assert "MUST requirements no test names: 1\n  FR-AAA-002\n" in text
    assert "Threats no test names: 1\n  TH-02\n" in text
    assert "Named only in part or by a helper test: 1\n  NFR-BBB-001\n" in text
    assert "Tags naming IDs the docs do not define: 1\n  FR-ZZZ-009: tests/unit/test_x.py" in text


def test_report_mode_exits_0_even_with_gaps(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    # Covers: NFR-MNT-001
    assert trace.main([str(_repo(tmp_path))]) == 0
    assert "FR-AAA-002" in capsys.readouterr().out


def test_strict_mode_passes_without_a_gap(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    # Covers: NFR-MNT-001
    assert trace.main(["--strict", str(_repo(tmp_path, COMPLETE))]) == 0
    assert "Result: PASS" in capsys.readouterr().out


@pytest.mark.parametrize(
    ("old", "new"),
    [
        ("FR-AAA-002, ", ""),
        (", TH-02", ""),
        ("NFR-BBB-001", "NFR-BBB-001 (helper)"),
        ("TH-01", "TH-01 (part)"),
        ("TH-02", "TH-02, FR-ZZZ-009"),
        ("TH-02", "TH-02, FR-AAA-01"),
        ("TH-02", "TH-02, FR-AAA-0011"),
    ],
    ids=["requirement", "threat", "helper", "part", "unknown", "too-short", "too-long"],
)
def test_strict_mode_fails_on_each_kind_of_gap(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], old: str, new: str
) -> None:
    # Covers: NFR-MNT-001
    assert old in COMPLETE
    repo = _repo(tmp_path, COMPLETE.replace(old, new))
    assert trace.main(["--strict", str(repo)]) == 1
    assert "Result: FAIL, 1 to fix" in capsys.readouterr().out
    assert trace.main([str(repo)]) == 0


@pytest.mark.parametrize("tag", ["", "FR-AAA-002 (part), "])
def test_a_valid_exception_allows_a_gap(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], tag: str
) -> None:
    # Covers: NFR-MNT-001
    repo = _repo(tmp_path, COMPLETE.replace("FR-AAA-002, ", tag))
    _exceptions(
        repo, "| FR-AAA-002 | by hand | § 1, step |", checklist="- [x] Proof (FR-AAA-002).\n"
    )
    assert trace.main(["--strict", str(repo)]) == 0
    assert "  FR-AAA-002: § 1, step\n" in capsys.readouterr().out


@pytest.mark.parametrize(
    ("row", "checklist", "problem"),
    [
        ("| FR-AAA-002 |  | step |", "- [ ] FR-AAA-002", "FR-AAA-002: no reason"),
        ("| FR-AAA-002 | why |  |", "- [ ] FR-AAA-002", "FR-AAA-002: no release checklist step"),
        ("| FR-AAA-002 | why |", "- [ ] FR-AAA-002", "FR-AAA-002: the row has 2 cells"),
        ("| FR-AAA-002 | why | step |", "FR-AAA-002", "FR-AAA-002: no checkbox line"),
        ("| FR-AAA-002 | why | step |", "- [ ] FR-AAA-0022", "FR-AAA-002: no checkbox line"),
    ],
)
def test_an_incomplete_exception_is_an_error_and_hides_nothing(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], row: str, checklist: str, problem: str
) -> None:
    # Covers: NFR-MNT-001
    repo = _repo(tmp_path, COMPLETE.replace("FR-AAA-002, ", ""))
    _exceptions(repo, row, checklist=checklist)
    assert trace.main(["--strict", str(repo)]) == 1
    out = capsys.readouterr().out
    assert f"  {problem}" in out
    assert "Result: FAIL, 2 to fix" in out  # the exception and the gap itself


@pytest.mark.parametrize(
    ("item", "problem"),
    [
        ("FR-ZZZ-009", "the docs do not define this ID"),
        ("FR-AAA-001", "no longer needed: a test covers it"),
        ("FR-AAA-003", "not needed: the requirement is SHOULD"),
    ],
)
def test_an_exception_that_is_not_needed_is_an_error(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], item: str, problem: str
) -> None:
    # Covers: NFR-MNT-001
    repo = _repo(tmp_path, COMPLETE)
    _exceptions(repo, f"| {item} | why | step |", checklist=f"- [ ] {item}")
    assert trace.main(["--strict", str(repo)]) == 1
    out = capsys.readouterr().out
    assert f"  {item}: {problem}" in out and "Result: FAIL, 1 to fix" in out


def test_an_exception_listed_twice_is_an_error(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    # Covers: NFR-MNT-001
    repo = _repo(tmp_path, COMPLETE.replace("FR-AAA-002, ", ""))
    row = "| FR-AAA-002 | why | step |"
    _exceptions(repo, row, row, checklist="- [ ] FR-AAA-002")
    assert trace.main(["--strict", str(repo)]) == 1
    assert "  FR-AAA-002: listed twice" in capsys.readouterr().out


def test_make_trace_is_strict_and_ci_runs_it() -> None:
    # Covers: NFR-MNT-001
    assert "\ntrace:\n\t$(PY) scripts/trace.py --strict\n" in (REPO / "Makefile").read_text()
    ci = (REPO / ".github" / "workflows" / "ci.yml").read_text().splitlines()
    assert "        run: make trace" in ci


def test_missing_docs_exit_2(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    # Covers: NFR-MNT-001
    assert trace.main([str(tmp_path)]) == 2
    assert capsys.readouterr().err.startswith("error:")


def test_docs_without_requirements_exit_2(tmp_path: Path) -> None:
    # Covers: NFR-MNT-001
    repo = _repo(tmp_path)
    (repo / "docs" / "requirements" / "REQ.md").write_text("no table here\n")
    assert trace.main([str(repo)]) == 2


def test_this_repository_has_no_unknown_tags_and_known_coverage() -> None:
    # Covers: NFR-MNT-001
    found = trace.read(REPO)
    assert found.unknown == {}, "a test names an ID the docs do not define"
    assert len(found.mandatory) >= 100 and len(found.threats) >= 25
    assert "NFR-SEC-004" in found.full  # the no-shell build check (T1.5)
    assert "FR-WS-005" in found.full  # the copier (T2.7); only a helper until then
    assert "FR-REV-007" in found.full  # review (T5.2); only the escaping helper until then
    assert "FR-VER-003" in found.full  # the whole escape suite (T6.2)
    assert "NFR-COMP-002" in found.partial  # the rest is a step of the release checklist
