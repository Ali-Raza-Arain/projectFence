"""XDG base folders (T1.7)."""

import types
from pathlib import Path

import pytest

import projectfence.system.xdg as xdg


def test_absolute_variables_are_used() -> None:
    # Covers: ARCHITECTURE § 4.1
    environ = {"XDG_DATA_HOME": "/d", "XDG_STATE_HOME": "/s", "HOME": "/h"}
    assert xdg.data_home(environ) == Path("/d")
    assert xdg.state_home(environ) == Path("/s")


@pytest.mark.parametrize("value", [None, "", "relative/data", "."])
def test_unset_empty_or_relative_variables_fall_back_to_home(value: str | None) -> None:
    # Covers: ARCHITECTURE § 4.1; golden rule 1 (never a relative path)
    environ = {"HOME": "/h"}
    if value is not None:
        environ["XDG_DATA_HOME"] = value
        environ["XDG_STATE_HOME"] = value
    assert xdg.data_home(environ) == Path("/h/.local/share")
    assert xdg.state_home(environ) == Path("/h/.local/state")


@pytest.mark.parametrize("home", [None, "", "."])
def test_a_missing_or_relative_home_uses_the_password_database(
    monkeypatch: pytest.MonkeyPatch, home: str | None
) -> None:
    # Covers: ARCHITECTURE § 4.1; golden rule 1
    monkeypatch.setattr(xdg.pwd, "getpwuid", lambda uid: types.SimpleNamespace(pw_dir="/pw"))
    environ = {} if home is None else {"HOME": home}
    assert xdg.home(environ) == Path("/pw")
    assert xdg.state_home(environ) == Path("/pw/.local/state")


@pytest.mark.parametrize("entry", ["missing", "relative"])
def test_no_absolute_home_at_all_is_an_error(monkeypatch: pytest.MonkeyPatch, entry: str) -> None:
    # Covers: ARCHITECTURE § 4.1; golden rule 1
    def _lookup(uid: int) -> types.SimpleNamespace:
        if entry == "missing":
            raise KeyError(uid)
        return types.SimpleNamespace(pw_dir="rel")

    monkeypatch.setattr(xdg.pwd, "getpwuid", _lookup)
    with pytest.raises(OSError):
        xdg.data_home({"HOME": "rel"})
