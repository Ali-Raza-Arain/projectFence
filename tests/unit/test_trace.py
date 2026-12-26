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
    return tmp_path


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
