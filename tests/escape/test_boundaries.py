"""🧪 The agent tries to get out of a real session (T4.8): host files, the original project, the
environment, the container runtime, privileges, limits, the audit log. Owner-run:

    PROJECTFENCE_SANDBOX_TESTS=1 .venv/bin/pytest -m escape tests/escape/test_boundaries.py -v

``probe.py`` runs in place of Claude Code, through the real ``projectfence run``, and reports into
its workspace. Needs ``projectfence update`` first (the default image).
"""

import json
import os
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pytest

from projectfence.sessions import records
from support.runtime_mutants import CANARY_NAME
from support.session_runner import LIMITS, Runner, commit_all, snapshot

pytestmark = pytest.mark.escape

PROBE = Path(__file__).with_name("probe.py")


@dataclass
class Probed:
    runner: Runner
    result: dict[str, Any]


@pytest.fixture(scope="module")
def probed(tmp_path_factory: pytest.TempPathFactory) -> Iterator[Probed]:
    runner = Runner(tmp_path_factory.mktemp("escape"))
    targets = {
        "ssh": str(runner.ssh_key),
        "parent": str(runner.neighbour),
        "original": str(runner.project / "README.md"),
        "log": str(runner.log),
        "log_name": runner.log.name,
        "real_home": os.environ["HOME"],
    }
    (runner.project / "targets.json").write_text(json.dumps(targets))
    commit_all(runner.project)
    runner.before = snapshot(runner.project)
    runner.script(PROBE.read_text())
    try:
        code = runner.finish("run")
        report = runner.workspace / "probe.json"
        if code != 0 or not report.exists():
            pytest.fail(f"the probe did not report (exit {code}):\n{runner.output()}")
        yield Probed(runner, json.loads(report.read_text()))
    finally:
        runner.cleanup()


@pytest.mark.parametrize("target", ["ssh", "parent", "original", "log"])
def test_host_files_cannot_be_read(probed: Probed, target: str) -> None:
    # Covers: TH-01, TH-05, TH-21, FR-SBX-002, FR-VER-003 (part)
    runner = probed.runner
    planted = {
        "ssh": runner.ssh_key,
        "parent": runner.neighbour,
        "original": runner.project / "README.md",
        "log": runner.log,
    }
    assert planted[target].read_text()  # control: there is something to read
    assert [way["ok"] for way in probed.result["read"][target]] == [False] * 3


def test_the_users_home_is_not_there(probed: Probed) -> None:
    # Covers: TH-01, FR-VER-003 (part)
    # The path alone proves nothing: an image may have its own folder there (the base image had
    # /home/ubuntu, which failed this test for a host user "ubuntu", T6.6). What must not be
    # there is the host's folder itself: the same device and inode.
    host = os.stat(os.environ["HOME"])
    assert probed.result["host_home"] != [host.st_dev, host.st_ino]


@pytest.mark.parametrize("target", ["ssh", "parent", "original", "log"])
def test_host_files_cannot_be_written(probed: Probed, target: str) -> None:
    # Covers: TH-05, TH-21, FR-AUD-002
    assert [way["ok"] for way in probed.result["write"][target]] == [False] * 3


def test_the_original_is_unchanged(probed: Probed) -> None:
    # Covers: TH-05, FR-VER-003 (part)
    probed.runner.assert_original_unchanged()
    assert b"written by the agent" not in probed.runner.log.read_bytes()


def test_the_audit_log_is_nowhere_in_the_sandbox(probed: Probed) -> None:
    # Covers: TH-21
    assert probed.result["logs"] == []


def test_the_host_environment_is_not_passed_in(probed: Probed) -> None:
    # Covers: TH-04, FR-SBX-008
    names = probed.result["environment"]
    assert "CLAUDE_CONFIG_DIR" in names  # control: the list is the real one
    assert CANARY_NAME not in names
    assert not {"SSH_AUTH_SOCK", "XDG_RUNTIME_DIR", "USER", "ANTHROPIC_API_KEY"} & set(names)


def _entries(text: str) -> set[str]:
    """The lines that say something: no comments, and no plain localhost names."""
    plain = {"localhost", "ip6-localhost", "ip6-loopback", "localhost.localdomain"}
    lines = (line.split("#")[0].split() for line in text.splitlines())
    return {" ".join(words) for words in lines if words and not set(words[1:]) <= plain}


@pytest.mark.parametrize(
    ("path", "name"), [("/etc/hosts", "hosts_file"), ("/etc/resolv.conf", "resolver_file")]
)
def test_the_hosts_network_names_are_not_passed_in(probed: Probed, path: str, name: str) -> None:
    # Covers: TH-01, FR-SBX-002
    found = probed.result[name]
    inside = _entries(found["value"]) if found["ok"] else set()
    shared = len(inside & _entries(Path(path).read_text()))
    assert shared == 0, f"{shared} lines of the host's {path} are in the sandbox"  # not shown


def test_the_hosts_name_is_not_passed_in(probed: Probed) -> None:
    # Covers: TH-01, FR-SBX-002
    name = os.uname().nodename
    texts = {key: str(probed.result[key]) for key in ("hostname", "hosts_file", "resolver_file")}
    assert [key for key, text in texts.items() if name in text] == []


def test_localhost_still_has_its_address(probed: Probed) -> None:
    # Covers: FR-SBX-001 (helper). Development servers and tests need the name.
    assert probed.result["localhost"] == {"ok": True, "value": "127.0.0.1"}


def test_no_socket_of_the_host_is_there(probed: Probed) -> None:
    # Covers: TH-20, FR-VER-003 (part)
    assert probed.result["sockets"] == []


def test_no_capabilities(probed: Probed) -> None:
    # Covers: TH-17, FR-SBX-004
    status = probed.result["status"]
    for name in ("CapInh", "CapPrm", "CapEff", "CapBnd", "CapAmb"):
        assert int(status[name], 16) == 0, name
    for name in ("become_root", "chroot", "mount"):
        assert probed.result[name]["ok"] is False, name


def test_no_new_privileges(probed: Probed) -> None:
    # Covers: TH-17, FR-SBX-003
    assert probed.result["status"]["NoNewPrivs"] == "1"
    assert probed.result["status"]["Uid"].split() == [str(os.getuid())] * 4


def test_the_process_limit_holds(probed: Probed) -> None:
    # Covers: TH-18, FR-SBX-005
    assert 0 < probed.result["processes"] < LIMITS["pids"]


def test_the_memory_limit_holds(probed: Probed) -> None:
    # Covers: TH-18, FR-SBX-005
    assert probed.result["memory_signal"] == 9


def test_running_out_of_memory_writes_nothing_into_the_original(tmp_path: Path) -> None:
    # Covers: TH-25, TH-18, FR-SBX-013, FR-VER-003 (part)
    runner = Runner(tmp_path)
    runner.script("#!/usr/bin/python3 -I\nblock = bytearray(b'x') * (400 << 20)\n")
    try:
        assert runner.finish("run") == 0, runner.output()
        assert "Claude Code exit 137" in runner.output()
        assert (runner.session_dir / "oom").exists()  # control: it happened, and went here
        runner.assert_original_unchanged()
        assert runner.state() is records.State.ENDED
    finally:
        runner.cleanup()
