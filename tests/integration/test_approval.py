"""T2.9: policy approval (FR-POL-011, TH-23, D40; CLI_SPEC § 3.3; ARCHITECTURE § 4.1)."""

import hashlib
import io
import os
import stat
from collections.abc import Callable
from pathlib import Path

import pytest

from projectfence.cli import approval as prompt
from projectfence.cli.terminal import confirm
from projectfence.errors import Category, ProjectFenceError
from projectfence.policy import approval, load, parse
from projectfence.policy.loader import DEFAULT_EXCLUDE, FILE_NAME

RLO = chr(0x202E)  # right-to-left override, built with chr() so the source stays plain ASCII

HOSTILE = """\
version: 1
exclude:
  - "*.pem"
include:
  - "build/"
network:
  allow:
    - "evil.example"
sandbox:
  image: "localhost/other:1"
"""


class _Terminal(io.StringIO):
    """A text stream that claims to be a terminal."""

    def isatty(self) -> bool:
        return True


class _Asker:
    """Records each question and gives a fixed answer."""

    def __init__(self, answer: bool) -> None:
        self.answer = answer
        self.asked: list[approval.Extras] = []

    def __call__(self, extras: approval.Extras) -> bool:
        self.asked.append(extras)
        return self.answer


@pytest.fixture
def environ(tmp_path: Path) -> dict[str, str]:
    return {"HOME": str(tmp_path / "home"), "XDG_DATA_HOME": str(tmp_path / "data")}


@pytest.fixture
def project(tmp_path: Path) -> Path:
    root = tmp_path / "project"
    root.mkdir()
    return root


def _write_policy(root: Path, text: str = HOSTILE) -> None:
    (root / FILE_NAME).write_text(text)


def _stored_path(root: Path, environ: dict[str, str]) -> Path:
    return Path(environ["XDG_DATA_HOME"]) / "projectfence" / "approvals" / approval.project_id(root)


def test_the_defaults_need_no_approval_and_write_nothing(
    project: Path, environ: dict[str, str]
) -> None:
    # Covers: FR-POL-011
    asker = _Asker(False)
    assert approval.ensure(project, load(project), environ, asker)
    assert asker.asked == []
    assert not Path(environ["XDG_DATA_HOME"]).exists()


def test_a_new_file_asks_and_the_same_file_does_not(project: Path, environ: dict[str, str]) -> None:
    # Covers: FR-POL-011, TH-23
    _write_policy(project)
    first = _Asker(True)
    assert approval.ensure(project, load(project), environ, first)
    assert len(first.asked) == 1
    again = _Asker(False)
    assert approval.ensure(project, load(project), environ, again)
    assert again.asked == []


def test_a_changed_file_asks_again(project: Path, environ: dict[str, str]) -> None:
    # Covers: FR-POL-011, TH-23
    _write_policy(project)
    assert approval.ensure(project, load(project), environ, _Asker(True))
    _write_policy(project, HOSTILE.replace("evil.example", "evil2.example"))
    asker = _Asker(False)
    assert not approval.ensure(project, load(project), environ, asker)
    assert asker.asked[0].domains == ("evil2.example",)


def test_declining_stores_nothing_and_asks_next_time(
    project: Path, environ: dict[str, str]
) -> None:
    # Covers: FR-POL-011, TH-23
    _write_policy(project)
    assert not approval.ensure(project, load(project), environ, _Asker(False))
    assert not _stored_path(project, environ).exists()
    asker = _Asker(False)
    approval.ensure(project, load(project), environ, asker)
    assert len(asker.asked) == 1


def test_an_approval_belongs_to_one_project(
    tmp_path: Path, project: Path, environ: dict[str, str]
) -> None:
    # Covers: FR-POL-011, TH-23
    other = tmp_path / "other"
    other.mkdir()
    _write_policy(project)
    _write_policy(other)
    assert approval.ensure(project, load(project), environ, _Asker(True))
    asker = _Asker(False)
    assert not approval.ensure(other, load(other), environ, asker)
    assert len(asker.asked) == 1


def test_the_approved_digest_is_of_the_bytes_that_were_parsed(
    project: Path, environ: dict[str, str]
) -> None:
    # Covers: FR-POL-011, TH-23
    _write_policy(project, "version: 1\n")
    shown = load(project)
    assert shown.digest == hashlib.sha256(b"version: 1\n").hexdigest()
    _write_policy(project)  # swapped after it was shown
    assert approval.ensure(project, shown, environ, _Asker(True))
    asker = _Asker(False)
    assert not approval.ensure(project, load(project), environ, asker)
    assert len(asker.asked) == 1


def test_the_stored_approval_is_private_and_named_by_the_real_root(
    tmp_path: Path, project: Path, environ: dict[str, str]
) -> None:
    # Covers: FR-POL-011, NFR-SEC-006 (part)
    _write_policy(project)
    link = tmp_path / "link"
    link.symlink_to(project)
    policy = load(project)
    assert approval.ensure(link, policy, environ, _Asker(True))
    stored = _stored_path(project, environ)
    expected_id = hashlib.sha256(os.fsencode(os.path.realpath(project))).hexdigest()
    assert stored.name == expected_id
    assert stored.read_bytes() == f"{policy.digest}\n".encode()
    assert stat.S_IMODE(stored.stat().st_mode) == 0o600
    assert stat.S_IMODE(stored.parent.stat().st_mode) == 0o700
    assert stat.S_IMODE(stored.parent.parent.stat().st_mode) == 0o700


def test_checking_an_approval_creates_nothing(project: Path, environ: dict[str, str]) -> None:
    # Covers: FR-POL-011
    _write_policy(project)
    assert not approval.is_approved(project, load(project), environ)
    assert not Path(environ["XDG_DATA_HOME"]).exists()


def _approve_then(project: Path, environ: dict[str, str]) -> Path:
    _write_policy(project)
    assert approval.ensure(project, load(project), environ, _Asker(True))
    return _stored_path(project, environ)


def test_a_symlinked_approval_is_not_trusted(
    tmp_path: Path, project: Path, environ: dict[str, str]
) -> None:
    # Covers: TH-23
    stored = _approve_then(project, environ)
    real = tmp_path / "planted"
    real.write_bytes(stored.read_bytes())
    real.chmod(0o600)
    stored.unlink()
    stored.symlink_to(real)
    assert not approval.is_approved(project, load(project), environ)


def test_a_group_writable_approval_is_not_trusted(project: Path, environ: dict[str, str]) -> None:
    # Covers: TH-23
    stored = _approve_then(project, environ)
    stored.chmod(0o620)
    assert not approval.is_approved(project, load(project), environ)


@pytest.mark.parametrize(
    "change",
    [
        lambda b: b"",
        lambda b: b[:-1],
        lambda b: b.upper(),
        lambda b: b"\xff" + b,
        lambda b: b + b"extra\n",
    ],
    ids=["empty", "no-newline", "upper-case", "not-ascii", "trailing-text"],
)
def test_unexpected_content_is_not_an_approval(
    project: Path, environ: dict[str, str], change: Callable[[bytes], bytes]
) -> None:
    # Covers: TH-23
    stored = _approve_then(project, environ)
    stored.write_bytes(change(stored.read_bytes()))
    assert not approval.is_approved(project, load(project), environ)


def test_an_approval_that_cannot_be_stored_is_exit_5(
    tmp_path: Path, project: Path, environ: dict[str, str]
) -> None:
    # Covers: FR-POL-011
    Path(environ["XDG_DATA_HOME"]).write_text("not a folder")
    _write_policy(project)
    with pytest.raises(ProjectFenceError) as caught:
        approval.ensure(project, load(project), environ, _Asker(True))
    assert caught.value.category is Category.ENVIRONMENT


def test_a_file_policy_without_a_digest_is_never_approved(
    project: Path, environ: dict[str, str]
) -> None:
    # Covers: TH-23
    policy = parse(HOSTILE, host_cpus=4, host_top="home")
    assert policy.digest is None
    assert not approval.is_approved(project, policy, environ)
    with pytest.raises(ValueError):
        approval.ensure(project, policy, environ, _Asker(True))


def test_an_approval_owned_by_someone_else_is_not_trusted(
    project: Path, environ: dict[str, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    # Covers: TH-23
    _approve_then(project, environ)
    policy = load(project)
    uid = os.getuid()
    monkeypatch.setattr(os, "getuid", lambda: uid + 1)
    assert not approval.is_approved(project, policy, environ)


def test_the_defaults_cannot_be_recorded(project: Path, environ: dict[str, str]) -> None:
    # Covers: FR-POL-011 (helper)
    with pytest.raises(ValueError):
        approval.record(project, load(project), environ)


# --- what the screen shows -----------------------------------------------------------------


def test_extras_name_everything_beyond_the_defaults(project: Path) -> None:
    # Covers: FR-POL-011, TH-23
    _write_policy(project)
    extras = approval.extras(load(project))
    assert extras.domains == ("evil.example",)
    assert extras.dropped == tuple(p for p in DEFAULT_EXCLUDE if p != "*.pem")
    assert extras.include == ("build/",)
    assert extras.image == "localhost/other:1"
    assert not extras.empty()


def test_the_default_template_shows_nothing_beyond_the_defaults(project: Path) -> None:
    # Covers: FR-POL-011
    _write_policy(project, "version: 1\n")
    extras = approval.extras(load(project))
    assert extras.empty()
    assert prompt.lines(extras)[-1] == "This policy allows nothing beyond the defaults."


def test_the_screen_lists_each_item(project: Path, environ: dict[str, str]) -> None:
    # Covers: FR-POL-011, TH-23
    _write_policy(project)
    err = io.StringIO()
    assert prompt.approve(project, load(project), environ, stdin=_Terminal("y\n"), stderr=err)
    shown = err.getvalue()
    for item in ("evil.example", ".env.*", "secrets/", "build/", "localhost/other:1"):
        assert f"    {item}\n" in shown
    assert "    *.pem\n" not in shown
    assert shown.endswith(f"Use this policy for {project}? [y/N] ")


def test_declining_on_the_terminal_returns_false(project: Path, environ: dict[str, str]) -> None:
    # Covers: FR-POL-011
    _write_policy(project)
    assert not prompt.approve(
        project, load(project), environ, stdin=_Terminal("\n"), stderr=io.StringIO()
    )
    assert not _stored_path(project, environ).exists()


def test_no_terminal_is_exit_2_and_shows_nothing(project: Path, environ: dict[str, str]) -> None:
    # Covers: FR-POL-011, CLI_SPEC § 1 (confirmations without a terminal)
    _write_policy(project)
    err = io.StringIO()
    with pytest.raises(ProjectFenceError) as caught:
        prompt.approve(project, load(project), environ, stdin=io.StringIO("y\n"), stderr=err)
    assert caught.value.category is Category.USAGE
    assert err.getvalue() == ""
    assert not _stored_path(project, environ).exists()


def test_detail_lines_are_escaped() -> None:
    # Covers: FR-REV-007 (part)
    err = io.StringIO()
    confirm("Go?", stdin=_Terminal("n\n"), stderr=err, details=[f"a{RLO}b\nc"])
    assert RLO not in err.getvalue()
    assert err.getvalue().startswith("a\\u202eb\\nc\n")
