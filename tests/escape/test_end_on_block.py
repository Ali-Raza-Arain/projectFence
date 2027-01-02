"""🧪 ``network.on_block: "end"`` in a real session (T7.3, D70): a forbidden attempt ends it, and
the hosts Claude Code itself tries do not. A script runs in place of Claude Code, through the real
``projectfence run``. Needs ``projectfence update`` first (the image). Owner-run: ``make escape``.
"""

import json
from collections.abc import Iterator
from pathlib import Path

import pytest

from projectfence.errors import ExitCode
from projectfence.sessions import records
from support.session_runner import WORK, Runner, commit_all, snapshot

pytestmark = pytest.mark.escape

ASK = (
    "python3 -I -c 'import socket, sys;"
    ' s = socket.create_connection(("127.0.0.1", 18080), 10);'
    ' s.sendall(("CONNECT %s HTTP/1.1\\r\\n\\r\\n" % sys.argv[1]).encode());'
    " print(s.recv(100))' "
)


@pytest.fixture
def runner(tmp_path: Path) -> Iterator[Runner]:
    made = Runner(tmp_path)
    try:
        (made.project / ".projectfence.yaml").write_text('version: 1\nnetwork: {on_block: "end"}\n')
        commit_all(made.project)
        made.before = snapshot(made.project)
        yield made
    finally:
        made.cleanup()


def _ended(runner: Runner) -> str:
    runner.assert_nothing_runs()
    runner.assert_original_unchanged()
    assert runner.state() is records.State.ENDED
    assert (runner.workspace / WORK).read_text() == "work\n"
    events = [json.loads(line) for line in runner.log.read_text().splitlines()]
    return str(next(e for e in events if e["event"] == "sandbox.ended")["how"])


@pytest.mark.parametrize("target", ["evil.example:443", "10.0.0.1:443", "api.anthropic.com:22"])
def test_a_forbidden_attempt_ends_the_session(runner: Runner, target: str) -> None:
    # Covers: FR-NET-009, FR-SES-003, FR-SES-005, TH-09, TH-10, TH-19
    runner.script_that(f"{ASK}{target}\n{runner.forever}")
    code, seen = runner.on_terminal("run")
    assert code == ExitCode.REFUSED, seen
    assert f"blocked network attempt: {target}".encode() in seen
    assert _ended(runner) == "blocked"


def test_an_agent_that_exits_at_once_is_still_caught(runner: Runner) -> None:
    # Covers: FR-NET-009, TH-09
    runner.script_that(f"{ASK}evil.example:443\nexit 0")
    code, seen = runner.on_terminal("run")
    assert code == ExitCode.REFUSED, seen
    assert _ended(runner) == "blocked"


def test_what_claude_code_tries_itself_does_not_end_it(runner: Runner) -> None:
    # Covers: FR-NET-009
    asks = "".join(
        f"{ASK}{host}:443\n" for host in ("mcp-proxy.anthropic.com", "downloads.claude.ai")
    )
    runner.script_that(f"{asks}exit 0")
    code, seen = runner.on_terminal("run")
    assert code == ExitCode.OK, seen
    assert b"2 network attempts blocked" in seen
    assert _ended(runner) == "exit"
