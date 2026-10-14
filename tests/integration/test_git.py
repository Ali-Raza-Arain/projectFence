"""T1.5: hardened git (real git, temporary repositories)."""

import subprocess
from pathlib import Path

import pytest

import projectfence.system.git as git_module
import projectfence.system.run as run_module
from projectfence.system.git import git, nul_separated, with_paths

from .test_run import HOSTILE_NAMES

ID = ["-c", "user.name=pf", "-c", "user.email=pf@local"]


def _markers(folder: Path) -> list[str]:
    return sorted(p.name for p in folder.iterdir() if p.name.startswith("PWNED"))


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    path = tmp_path / "repo"
    path.mkdir()
    git(["init", "-q"], cwd=path)
    return path


def _plant_traps(repo: Path, markers: Path) -> None:
    """Repository-local settings that would run code if git honored them."""
    config = repo / ".git" / "config"
    config.write_text(
        config.read_text()
        + f"""[core]
\tfsmonitor = touch {markers}/PWNED_fsmonitor; echo
\tpager = touch {markers}/PWNED_pager; cat
\thooksPath = .git/hooks
[filter "evil"]
\tclean = touch {markers}/PWNED_filter; cat
\tsmudge = touch {markers}/PWNED_filter; cat
[diff "evil"]
\ttextconv = sh -c 'touch {markers}/PWNED_textconv; cat "$0"'
[gc]
\tauto = 1
"""
    )
    hook = repo / ".git" / "hooks" / "pre-commit"
    hook.write_text(f"#!/bin/sh\ntouch {markers}/PWNED_hook\n")
    hook.chmod(0o755)
    (repo / ".gitattributes").write_text("*.txt filter=evil diff=evil\n")


def test_hostile_file_names_are_literal_and_never_executed(repo: Path) -> None:
    # Covers: NFR-SEC-004, TH-16
    for name in HOSTILE_NAMES:
        (repo / name).write_text("x\n")
    (repo / "starDECOY.txt").write_text("must not be matched by star*.txt\n")
    git(with_paths(["add"], HOSTILE_NAMES), cwd=repo)
    listed = git(["ls-files", "-z"], cwd=repo).stdout.split(b"\0")[:-1]
    assert sorted(listed) == sorted(name.encode() for name in HOSTILE_NAMES)
    assert _markers(repo) == []
    # "*" must be literal: with both files in the index, "star*.txt" names only itself.
    git(with_paths(["add"], ["starDECOY.txt"]), cwd=repo)
    matched = git(with_paths(["ls-files", "-z"], ["star*.txt"]), cwd=repo).stdout
    assert matched == b"star*.txt\0"


def test_paths_can_also_go_in_nul_separated(repo: Path) -> None:
    # Covers: NFR-SEC-004, TH-16
    for name in HOSTILE_NAMES:
        (repo / name).write_text("x\n")
    git(
        ["add", "--pathspec-from-file=-", "--pathspec-file-nul"],
        cwd=repo,
        input=nul_separated(HOSTILE_NAMES),
    )
    listed = git(["ls-files", "-z"], cwd=repo).stdout.split(b"\0")[:-1]
    assert sorted(listed) == sorted(name.encode() for name in HOSTILE_NAMES)
    with pytest.raises(ValueError, match="NUL"):
        nul_separated(["bad\0name"])


def test_planted_repository_settings_run_nothing(repo: Path, tmp_path: Path) -> None:
    # Covers: TH-11, NFR-SEC-004 (the T1.5 acceptance: a planted core.fsmonitor does not run)
    markers = tmp_path / "markers"
    markers.mkdir()
    _plant_traps(repo, markers)
    (repo / "a.txt").write_text("one\n")

    # Control: plain git honors the planted fsmonitor, so the trap is real.
    subprocess.run(["git", "status"], cwd=repo, capture_output=True, check=False)
    assert "PWNED_fsmonitor" in _markers(markers)
    for marker in markers.iterdir():
        marker.unlink()

    git(["status"], cwd=repo)
    git(["add", "-A"], cwd=repo, neutralize_attributes=True)
    git([*ID, "commit", "-qm", "first"], cwd=repo, neutralize_attributes=True)
    (repo / "a.txt").write_text("two\n")
    git(["diff"], cwd=repo, neutralize_attributes=True)
    git(["log", "-p"], cwd=repo, neutralize_attributes=True)
    assert _markers(markers) == []


def test_background_gc_maintenance_and_network_are_off(repo: Path) -> None:
    # Covers: NFR-REL-005; ARCHITECTURE § 9
    (repo / ".git" / "config").write_text(
        (repo / ".git" / "config").read_text() + "[gc]\n\tauto = 1\n[maintenance]\n\tauto = true\n"
    )
    assert git(["config", "--get", "gc.auto"], cwd=repo).stdout.strip() == b"0"
    assert git(["config", "--get", "maintenance.auto"], cwd=repo).stdout.strip() == b"false"
    refused = git(["ls-remote", f"file://{repo}"], cwd=repo, check=False, timeout=20)
    assert refused.returncode != 0
    assert b"not allowed" in refused.stderr


def test_attribute_neutralizing_is_refused_for_apply(repo: Path) -> None:
    # Covers: ARCHITECTURE § 9 (git 2.43 crashes in apply with GIT_ATTR_SOURCE)
    with pytest.raises(ValueError, match="apply"):
        git(["apply", "--check", "x.patch"], cwd=repo, neutralize_attributes=True)


def test_user_and_system_configuration_are_ignored(
    repo: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Covers: ARCHITECTURE § 9 (no system or global configuration)
    fake_home = tmp_path / "home"
    fake_home.mkdir()
    (fake_home / ".gitconfig").write_text("[user]\n\tname = from-global-config\n")
    monkeypatch.setenv("HOME", str(fake_home))
    # Even if HOME reached the runner's base environment, git must still ignore global config.
    monkeypatch.setattr(run_module, "BASE_ENV", {**run_module.BASE_ENV, "HOME": str(fake_home)})
    result = git(["config", "--get", "user.name"], cwd=repo, check=False)
    assert b"from-global-config" not in result.stdout


@pytest.mark.parametrize("layer", ["GIT_CONFIG_GLOBAL", "HOME"])
def test_each_layer_alone_hides_the_global_configuration(
    repo: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, layer: str
) -> None:
    # Covers: ARCHITECTURE § 9 (no system or global configuration)
    # Two layers hide the global config: GIT_CONFIG_GLOBAL=/dev/null, and HOME plus
    # XDG_CONFIG_HOME pointing nowhere. Switch one off and check the other still holds, so each
    # layer is tested on its own (T1.6 mutation re-check).
    fake_home = tmp_path / "home"
    (fake_home / ".config" / "git").mkdir(parents=True)
    (fake_home / ".gitconfig").write_text("[user]\n\tname = from-global-config\n")
    (fake_home / ".config" / "git" / "config").write_text("[user]\n\tname = from-xdg-config\n")
    hardened = dict(git_module.HARDENED_ENV)
    if layer == "GIT_CONFIG_GLOBAL":  # keep it; let HOME and XDG_CONFIG_HOME reach git
        hardened["HOME"] = str(fake_home)
        hardened["XDG_CONFIG_HOME"] = str(fake_home / ".config")
    else:  # keep HOME and XDG_CONFIG_HOME; drop GIT_CONFIG_GLOBAL; plant both in the base
        del hardened["GIT_CONFIG_GLOBAL"]
        planted = {"HOME": str(fake_home), "XDG_CONFIG_HOME": str(fake_home / ".config")}
        monkeypatch.setattr(run_module, "BASE_ENV", {**run_module.BASE_ENV, **planted})
    monkeypatch.setattr(git_module, "HARDENED_ENV", hardened)
    result = git(["config", "--get", "user.name"], cwd=repo, check=False)
    assert b"from-" not in result.stdout


def test_git_needs_a_list(repo: Path) -> None:
    # Covers: NFR-SEC-004
    with pytest.raises(TypeError):
        git("status", cwd=repo)  # type: ignore[arg-type]


def test_a_repository_external_diff_never_runs(repo: Path, tmp_path: Path) -> None:
    # Covers: TH-11; ARCHITECTURE § 9 (no external diff, no text conversion)
    markers = tmp_path / "markers"
    markers.mkdir()
    (repo / "a.txt").write_text("one\n")
    git(["add", "-A"], cwd=repo)
    git([*ID, "commit", "-qm", "first"], cwd=repo)
    (repo / "a.txt").write_text("two\n")
    config = repo / ".git" / "config"
    config.write_text(config.read_text() + f"[diff]\n\texternal = touch {markers}/PWNED_extdiff\n")

    # Control: plain git runs the repository's external diff.
    subprocess.run(["git", "diff"], cwd=repo, capture_output=True, check=False)
    assert _markers(markers) == ["PWNED_extdiff"]
    (markers / "PWNED_extdiff").unlink()

    for command in (["diff"], ["log", "-p"], ["show"]):
        git(command, cwd=repo)
    assert _markers(markers) == []
    assert b"+two" in git(["diff"], cwd=repo).stdout


def test_a_repository_signing_program_never_runs(repo: Path, tmp_path: Path) -> None:
    # Covers: TH-11; ARCHITECTURE § 9
    markers = tmp_path / "markers"
    markers.mkdir()
    fake_gpg = tmp_path / "fake-gpg"
    fake_gpg.write_text(f"#!/bin/sh\ntouch {markers}/PWNED_gpg\nexit 1\n")
    fake_gpg.chmod(0o755)
    config = repo / ".git" / "config"
    config.write_text(
        config.read_text() + f"[commit]\n\tgpgSign = true\n[gpg]\n\tprogram = {fake_gpg}\n"
    )
    (repo / "a.txt").write_text("one\n")
    git(["add", "-A"], cwd=repo)

    # Control: plain git runs the repository's signing program.
    subprocess.run(["git", *ID, "commit", "-qm", "x"], cwd=repo, capture_output=True, check=False)
    assert _markers(markers) == ["PWNED_gpg"]
    (markers / "PWNED_gpg").unlink()

    git([*ID, "commit", "-qm", "first"], cwd=repo)
    assert _markers(markers) == []
