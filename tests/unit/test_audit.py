"""The session audit log (T1.8). Every fake secret is built from pieces and is obviously fake."""

import errno
import json
import os
import re
import signal
import stat
import threading
from pathlib import Path
from typing import Any

import pytest

import projectfence.system.files as files
from projectfence.audit import EVENTS, REDACTED, SECRET_NAME, AuditLog, log_path
from projectfence.cli.crash import MAX_AUDIT_FRAMES, audit_fields

SESSION = "k3f9qa"
TS = re.compile(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d\.\d{3}Z")

SAMPLES: dict[str, dict[str, Any]] = {
    "session.created": {"project_root": "/home/user/project", "projectfence_version": "0.1.0"},
    "session.recovered": {},
    "warning": {"kind": "outside_symlink", "path": "docs/link"},
    "policy.loaded": {
        "source": "defaults",
        "excluded": 5,
        "read_only": 0,
        "included": 0,
        "allowed_domains": 1,
        "replaced": 1,
    },
    "copy.done": {"files": 120, "bytes": 48213},
    "sandbox.started": {
        "runtime": "podman",
        "claude_version": "2.1.319",
        "memory_mib": 4096,
        "cpus": 2,
    },
    "net.allow": {"host": "api.anthropic.com", "port": 443},
    "net.block": {"ip": "10.0.0.1", "port": 22, "reason": "private_address"},
    "net.closed": {
        "host": "pypi.org",
        "port": 443,
        "bytes_up": 512,
        "bytes_down": 4096,
        "seconds": 1.5,
    },
    "sandbox.ended": {"how": "signal", "code": 143},
    "changes.summary": dict.fromkeys(
        (
            *("added", "changed", "deleted", "renamed", "binary", "host_code", "refused"),
            *("lines_added", "lines_deleted"),
        ),
        1,
    ),
    "apply.refused": {"reasons": [{"path": ".projectfence.yaml", "reason": "policy_file"}]},
    "apply.done": {"files": 3},
    "apply.restored": {"files": 3, "cause": "write_failed"},
    "discard.done": {},
    "session.failed": {"exit_code": 6},
    "cleanup.failed": {"resource": "sandbox projectfence-k3f9qa", "error": "OSError"},
    "internal.error": {"error_type": "builtins.ValueError", "locations": ["cli/x.py:3 in f"]},
}


def _env(tmp_path: Path) -> dict[str, str]:
    return {"XDG_STATE_HOME": str(tmp_path / "state"), "HOME": "/nonexistent"}


def _write(tmp_path: Path, event: str, **fields: Any) -> dict[str, Any]:
    with AuditLog.open(SESSION, _env(tmp_path)) as log:
        log.write(event, **fields)
    last = log_path(SESSION, _env(tmp_path)).read_text().splitlines()[-1]
    record: dict[str, Any] = json.loads(last)
    return record


def _mode(path: Path) -> int:
    return stat.S_IMODE(path.lstat().st_mode)


# --- place, modes and format --------------------------------------------------------------------


def test_the_log_lives_in_the_state_folder_and_is_private(tmp_path: Path) -> None:
    # Covers: FR-AUD-002, NFR-SEC-006, TH-24
    old = os.umask(0)
    try:
        _write(tmp_path, "discard.done")
    finally:
        os.umask(old)
    path = tmp_path / "state" / "projectfence" / "logs" / f"{SESSION}.jsonl"
    assert log_path(SESSION, _env(tmp_path)) == path
    assert _mode(path) == 0o600
    assert _mode(path.parent) == 0o700
    assert _mode(path.parent.parent) == 0o700


@pytest.mark.parametrize("event", sorted(EVENTS))
def test_every_event_is_one_json_line_with_its_fields(tmp_path: Path, event: str) -> None:
    # Covers: FR-AUD-005, SESSION_SPEC § 6
    record = _write(tmp_path, event, **SAMPLES[event])
    assert TS.fullmatch(record.pop("ts"))
    assert record == {"session": SESSION, "event": event, **SAMPLES[event]}


def test_the_samples_cover_every_event() -> None:
    # Covers: FR-AUD-005
    assert set(SAMPLES) == set(EVENTS)


def test_a_hostile_path_stays_on_one_ascii_line(tmp_path: Path) -> None:
    # Covers: FR-AUD-005, FR-REV-007 (helper: the log is safe to print)
    hostile = "a" + chr(0x0A) + "b" + chr(0x1B) + "[2J" + chr(0x202E) + chr(0xDC9B)
    _write(tmp_path, "warning", kind="odd_name", path=hostile)
    raw = log_path(SESSION, _env(tmp_path)).read_bytes()
    assert raw.count(b"\n") == 1
    assert raw.isascii()
    assert all(byte >= 0x20 for byte in raw.rstrip(b"\n"))
    assert json.loads(raw)["path"] == hostile


def test_later_commands_append_to_the_same_log(tmp_path: Path) -> None:
    # Covers: FR-AUD-001, FR-AUD-004
    _write(tmp_path, "session.created", **SAMPLES["session.created"])
    _write(tmp_path, "discard.done")
    lines = log_path(SESSION, _env(tmp_path)).read_text().splitlines()
    assert [json.loads(line)["event"] for line in lines] == ["session.created", "discard.done"]


def test_concurrent_writers_never_mix_lines(tmp_path: Path) -> None:
    # Covers: FR-AUD-005
    with AuditLog.open(SESSION, _env(tmp_path)) as log:

        def burst() -> None:
            for port in range(200):
                log.write("net.allow", host="api.anthropic.com", port=port)

        threads = [threading.Thread(target=burst) for _ in range(4)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
    lines = log_path(SESSION, _env(tmp_path)).read_text().splitlines()
    assert len(lines) == 800
    assert all(json.loads(line)["event"] == "net.allow" for line in lines)


# --- explicit fields only -----------------------------------------------------------------------


@pytest.mark.parametrize(
    ("event", "fields"),
    [
        ("session.exploded", {}),
        ("discard.done", {"note": "x"}),
        ("warning", {"kind": "x"}),
        ("warning", {"kind": 1, "path": "p"}),
        ("copy.done", {"files": "12", "bytes": 1}),
        ("copy.done", {"files": True, "bytes": 1}),
        ("copy.done", {"files": 1.5, "bytes": 1}),
        ("copy.done", {"files": -1, "bytes": 1}),
        ("sandbox.started", {**SAMPLES["sandbox.started"], "cpus": float("nan")}),
        ("net.allow", {"host": "h", "port": 70000}),
        ("sandbox.ended", {"how": "exploded", "code": 1}),
        ("net.block", {"port": 1, "reason": "not_allowed"}),
        ("net.block", {"host": "h", "ip": "1.2.3.4", "port": 1, "reason": "not_allowed"}),
        ("apply.refused", {"reasons": [{"path": "a"}]}),
        ("apply.refused", {"reasons": [{"path": "a", "reason": "r", "extra": "x"}]}),
        ("internal.error", {"error_type": "E", "locations": "not a list"}),
    ],
)
def test_anything_outside_the_schema_is_refused(
    tmp_path: Path, event: str, fields: dict[str, Any]
) -> None:
    # Covers: FR-AUD-003, SESSION_SPEC § 6.2 (explicit fields only)
    with AuditLog.open(SESSION, _env(tmp_path)) as log, pytest.raises(ValueError):
        log.write(event, **fields)
    assert log_path(SESSION, _env(tmp_path)).read_text() == ""


@pytest.mark.parametrize("name", ["token", "api_key", "password", "env", "credentials", "auth"])
def test_a_field_named_like_a_secret_is_refused(tmp_path: Path, name: str) -> None:
    # Covers: FR-AUD-003
    value = "fake-" + "value"
    with AuditLog.open(SESSION, _env(tmp_path)) as log, pytest.raises(ValueError) as caught:
        log.write("discard.done", **{name: value})
    assert value not in str(caught.value)
    assert "secret" in str(caught.value)


def test_the_schema_has_no_field_named_like_a_secret() -> None:
    # Covers: FR-AUD-003 (guards future additions to SESSION_SPEC § 6.2)
    names = [name.rstrip("?") for fields in EVENTS.values() for name in fields]
    assert [name for name in names if SECRET_NAME.search(name)] == []


def test_an_error_never_contains_the_value(tmp_path: Path) -> None:
    # Covers: FR-AUD-003
    fake = "sk-ant-" + "FAKE" * 6
    with AuditLog.open(SESSION, _env(tmp_path)) as log, pytest.raises(ValueError) as caught:
        log.write("copy.done", files=fake, bytes=1)
    assert fake not in str(caught.value)


# --- secret values are stripped -----------------------------------------------------------------


@pytest.mark.parametrize(
    "fake",
    [
        "keys/" + "sk-ant-" + "api03-" + "FAKE" * 5,
        "-----BEGIN " + "OPENSSH PRIVATE KEY-----",
        "AKIA" + "FAKE" * 4,
        "ghp_" + "Fake" * 6,
        "xoxb-" + "1234-fake-fake",
        "eyJ" + "hbGciOiJIUzI1" + "." + "eyJzdWIiOiIx" + ".sig",
        "password=" + "hunter2-fake",
        "API_KEY: " + "fake-fake-fake",
    ],
)
def test_a_value_that_looks_like_a_secret_is_redacted(tmp_path: Path, fake: str) -> None:
    # Covers: FR-AUD-003
    record = _write(tmp_path, "warning", kind="odd_name", path=fake)
    assert record["path"] == REDACTED
    assert fake not in log_path(SESSION, _env(tmp_path)).read_text()


def test_secrets_inside_lists_are_redacted_too(tmp_path: Path) -> None:
    # Covers: FR-AUD-003
    fake = "sk-ant-" + "FAKE" * 6
    record = _write(tmp_path, "apply.refused", reasons=[{"path": fake, "reason": "excluded"}])
    assert record["reasons"] == [{"path": REDACTED, "reason": "excluded"}]
    record = _write(tmp_path, "internal.error", error_type="E", locations=[fake, "a.py:1 in f"])
    assert record["locations"] == [REDACTED, "a.py:1 in f"]


@pytest.mark.parametrize(
    "path", ["src/token_utils.py", "docs/secrets-policy.md", "auth/login.py", "keys/README"]
)
def test_ordinary_paths_with_secret_words_are_kept(tmp_path: Path, path: str) -> None:
    # Covers: FR-AUD-003 (no needless redaction of file paths, SESSION_SPEC § 6.1)
    assert _write(tmp_path, "warning", kind="k", path=path)["path"] == path


# --- the file itself ----------------------------------------------------------------------------


def _logs(tmp_path: Path) -> Path:
    folder = tmp_path / "state" / "projectfence" / "logs"
    folder.mkdir(parents=True)
    return folder


def test_an_existing_loose_log_is_tightened(tmp_path: Path) -> None:
    # Covers: NFR-SEC-006, TH-24
    path = _logs(tmp_path) / f"{SESSION}.jsonl"
    path.write_text("")
    path.chmod(0o644)
    _write(tmp_path, "discard.done")
    assert _mode(path) == 0o600


def test_a_symlink_at_the_log_name_is_refused(tmp_path: Path) -> None:
    # Covers: NFR-SEC-006
    victim = tmp_path / "victim"
    victim.write_text("keep\n")
    (_logs(tmp_path) / f"{SESSION}.jsonl").symlink_to(victim)
    with pytest.raises(OSError):
        AuditLog.open(SESSION, _env(tmp_path))
    assert victim.read_text() == "keep\n"


def test_a_fifo_at_the_log_name_is_refused_without_hanging(tmp_path: Path) -> None:
    # Covers: NFR-SEC-006
    os.mkfifo(_logs(tmp_path) / f"{SESSION}.jsonl")

    def _hung(signum: int, frame: object) -> None:
        raise AssertionError("opening the log hung")

    previous = signal.signal(signal.SIGALRM, _hung)
    signal.alarm(5)
    try:
        with pytest.raises(OSError):
            AuditLog.open(SESSION, _env(tmp_path))
    finally:
        signal.alarm(0)
        signal.signal(signal.SIGALRM, previous)


def test_a_fifo_with_a_reader_is_refused(tmp_path: Path) -> None:
    # Covers: NFR-SEC-006 (only a regular file is ever written)
    pipe = _logs(tmp_path) / f"{SESSION}.jsonl"
    os.mkfifo(pipe)
    reader = os.open(pipe, os.O_RDONLY | os.O_NONBLOCK)  # now opening for writing succeeds
    try:
        with pytest.raises(OSError) as caught:
            AuditLog.open(SESSION, _env(tmp_path))
        assert caught.value.errno == errno.EINVAL
    finally:
        os.close(reader)


def test_a_log_owned_by_someone_else_is_refused(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Covers: NFR-SEC-006
    (_logs(tmp_path) / f"{SESSION}.jsonl").write_text("")
    real_uid = os.getuid()
    real_fstat = os.fstat

    def _foreign_file(fd: int) -> os.stat_result:
        info = real_fstat(fd)
        if stat.S_ISREG(info.st_mode):
            values = list(info)
            values[stat.ST_UID] = real_uid + 4242
            return os.stat_result(values)
        return info

    monkeypatch.setattr(files.os, "fstat", _foreign_file)
    with pytest.raises(OSError) as caught:
        AuditLog.open(SESSION, _env(tmp_path))
    assert caught.value.errno == errno.EPERM


@pytest.mark.parametrize("session", ["", "K3F9QA", "k3f9q", "k3f9qa1", "../k3f", "k3f9q/"])
def test_a_bad_session_id_is_refused(tmp_path: Path, session: str) -> None:
    # Covers: SESSION_SPEC § 1, NFR-SEC-005
    with pytest.raises(ValueError):
        AuditLog.open(session, _env(tmp_path))
    with pytest.raises(ValueError):
        log_path(session, _env(tmp_path))


def test_a_closed_log_refuses_writes_and_closes_twice(tmp_path: Path) -> None:
    # Covers: FR-AUD-005
    log = AuditLog.open(SESSION, _env(tmp_path))
    log.close()
    log.close()
    with pytest.raises(ValueError):
        log.write("discard.done")


def test_endless_recursion_gives_only_the_innermost_locations() -> None:
    # Covers: FR-AUD-001 (part)
    def deeper(left: int) -> None:
        if left == 0:
            raise RuntimeError("obviously-fake message text")
        deeper(left - 1)

    def outer() -> None:
        deeper(50)

    with pytest.raises(RuntimeError) as caught:
        outer()
    fields = audit_fields(caught.value)
    where = fields["locations"]
    assert isinstance(where, list) and len(where) == MAX_AUDIT_FRAMES
    assert all(place.endswith(" in deeper") for place in where)  # the outer ones are left out
    assert "obviously-fake" not in str(fields)
