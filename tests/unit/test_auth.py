"""Login storage, per-project config folders, the API key and ``logout`` (T4.3)."""

import io
import os
import stat
from collections.abc import Iterator
from pathlib import Path

import pytest

from projectfence import auth
from projectfence.cli.logout_command import DONE, NOTHING, logout
from projectfence.errors import Category, ProjectFenceError
from projectfence.policy.approval import project_id

FAKE_KEY = "sk-ant-FAKE-TEST-KEY-0000"
LOGIN = b'{"fake": "obviously-not-a-credential"}'


@pytest.fixture
def environ(tmp_path: Path) -> Iterator[dict[str, str]]:
    """A home whose ``~/.claude`` cannot be read at all: any access to it would fail."""
    home = tmp_path / "home"
    (home / ".claude").mkdir(parents=True)
    (home / ".claude" / ".credentials.json").write_text("host login")
    (home / ".claude").chmod(0)
    yield {"HOME": str(home), "XDG_DATA_HOME": str(tmp_path / "data")}
    (home / ".claude").chmod(0o700)


def data(environ: dict[str, str]) -> Path:
    return Path(environ["XDG_DATA_HOME"]) / "projectfence"


def mode(path: Path) -> int:
    return stat.S_IMODE(os.lstat(path).st_mode)


def test_credentials_file_is_private_and_empty(environ: dict[str, str]) -> None:
    # Covers: FR-AUTH-001, FR-AUTH-004, FR-AUTH-003, NFR-SEC-006 (part)
    path = auth.credentials_file(environ)
    assert path == data(environ) / "auth" / ".credentials.json"
    assert path.read_bytes() == b""
    assert mode(path) == 0o600 and mode(path.parent) == 0o700


def test_existing_login_is_kept_and_mode_repaired(environ: dict[str, str]) -> None:
    # Covers: FR-AUTH-001, FR-AUTH-004
    path = auth.credentials_file(environ)
    path.write_bytes(LOGIN)
    path.chmod(0o644)
    assert auth.credentials_file(environ) == path
    assert path.read_bytes() == LOGIN and mode(path) == 0o600


def test_a_link_in_place_of_the_credentials_is_refused(
    environ: dict[str, str], tmp_path: Path
) -> None:
    # Covers: FR-AUTH-004, TH-14 (part)
    path = auth.credentials_file(environ)
    path.unlink()
    target = tmp_path / "elsewhere"
    target.write_text("x")
    path.symlink_to(target)
    with pytest.raises(ProjectFenceError) as caught:
        auth.credentials_file(environ)
    assert caught.value.category is Category.ENVIRONMENT


def test_each_project_has_its_own_private_config(environ: dict[str, str], tmp_path: Path) -> None:
    # Covers: FR-AUTH-006, D57
    first = auth.project_config(environ, project_id(tmp_path / "one"))
    second = auth.project_config(environ, project_id(tmp_path / "two"))
    assert first != second and first.parent == second.parent == data(environ) / "claude"
    assert mode(first) == mode(second) == 0o700
    assert auth.project_config(environ, project_id(tmp_path / "one")) == first


@pytest.mark.parametrize("bad", ["", "../x", "A" * 64, "a" * 63])
def test_project_id_is_checked(environ: dict[str, str], bad: str) -> None:
    # Covers: FR-AUTH-006 (helper)
    with pytest.raises(ValueError):
        auth.project_config(environ, bad)


def test_api_key_is_read_only_when_set(environ: dict[str, str]) -> None:
    # Covers: FR-AUTH-002
    assert auth.api_key({**environ, "ANTHROPIC_API_KEY": FAKE_KEY}) == FAKE_KEY
    for value in (None, "", "   "):
        env = dict(environ) if value is None else {**environ, "ANTHROPIC_API_KEY": value}
        with pytest.raises(ProjectFenceError) as caught:
            auth.api_key(env)
        assert caught.value.exit_code == 5
    assert not data(environ).exists()  # never stored


def test_logout_deletes_every_login_and_keeps_history(
    environ: dict[str, str], tmp_path: Path
) -> None:
    # Covers: FR-AUTH-005
    auth.credentials_file(environ).write_bytes(LOGIN)
    config = auth.project_config(environ, project_id(tmp_path / "one"))
    (config / ".credentials.json").write_bytes(LOGIN)  # an agent's login in an API-key session
    other = auth.project_config(environ, project_id(tmp_path / "two"))
    (other / ".credentials.json").write_bytes(b"")  # a mount-point stub
    (config / "history.jsonl").write_text("{}")
    unrelated = data(environ) / "claude" / "not-a-project"
    unrelated.mkdir()
    (unrelated / ".credentials.json").write_text("keep")
    assert len(auth.stored_logins(environ)) == 2
    assert auth.logout(environ) == 2
    assert auth.stored_logins(environ) == []
    assert not (other / ".credentials.json").exists()
    assert (config / "history.jsonl").exists()
    assert (unrelated / ".credentials.json").exists()


def test_logout_removes_a_link_without_following_it(
    environ: dict[str, str], tmp_path: Path
) -> None:
    # Covers: FR-AUTH-005, TH-14 (part)
    target = tmp_path / "precious"
    target.write_text("keep me")
    path = auth.credentials_file(environ)
    path.unlink()
    path.symlink_to(target)
    auth.logout(environ)
    assert not os.path.lexists(path) and target.read_text() == "keep me"


def test_logout_command_without_a_login(environ: dict[str, str]) -> None:
    # Covers: FR-AUTH-005, CLI_SPEC § 3.8
    auth.credentials_file(environ)  # an empty file is not a login
    out = io.StringIO()
    assert logout(environ, out, assume_yes=False) == 0  # no question, no terminal needed
    assert out.getvalue() == NOTHING + "\n"


def test_logout_command_with_yes(environ: dict[str, str]) -> None:
    # Covers: FR-AUTH-005, CLI_SPEC § 3.8
    auth.credentials_file(environ).write_bytes(LOGIN)
    out = io.StringIO()
    assert logout(environ, out, assume_yes=True) == 0
    lines = out.getvalue().splitlines()
    assert lines[0] == DONE
    assert lines[1] == f"project settings and history stay in {data(environ) / 'claude'}/"
    assert auth.stored_logins(environ) == []


def test_logout_without_a_terminal_needs_yes(environ: dict[str, str]) -> None:
    # Covers: FR-AUTH-005, CLI_SPEC § 1 (part)
    auth.credentials_file(environ).write_bytes(LOGIN)
    with pytest.raises(ProjectFenceError) as caught:
        logout(environ, io.StringIO(), assume_yes=False)
    assert caught.value.exit_code == 2 and "--yes" in caught.value.fix
    assert auth.stored_logins(environ)  # nothing deleted
