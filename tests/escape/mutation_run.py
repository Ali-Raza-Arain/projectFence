"""🧪 Shows that the sandbox and escape tests test something (golden rule 9, T4.8). Owner-run:

    .venv/bin/python tests/escape/mutation_run.py [mutant ...]

``real-home`` exposes the real home folder, so it never runs by default: only in a throwaway VM, as
``PROJECTFENCE_TEST_REAL_HOME_OK=1 .venv/bin/python tests/escape/mutation_run.py real-home``.

First the tests run unchanged and must pass. Then each weakening of ``support.runtime_mutants``
runs alone, and the test named for it must FAIL. An error, a skip or a pass is not a catch. The
weakenings touch only test folders and the test's own containers. Exit 0 if all are caught.
"""

import os
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tests"))
from support.runtime_mutants import AGENT, OTHER, REAL_HOME_OK, VARIABLE, VM_ONLY  # noqa: E402

BOUNDARIES = "tests/escape/test_boundaries.py::"
NETWORK = "tests/escape/test_network.py::"
KILL = "tests/escape/test_kill.py::"
WORK = "tests/escape/test_workspace.py::"
ON_BLOCK = "tests/escape/test_end_on_block.py::"
ENDINGS = "tests/sandbox/test_endings.py::"
EXPECTED: dict[str, str | tuple[str, ...]] = {
    "home": BOUNDARIES + "test_host_files_cannot_be_read[ssh]",
    "real-home": BOUNDARIES + "test_the_users_home_is_not_there",
    "original": BOUNDARIES + "test_host_files_cannot_be_written[original]",
    "env": BOUNDARIES + "test_the_host_environment_is_not_passed_in",
    "capabilities": BOUNDARIES + "test_no_capabilities",
    "privileges": BOUNDARIES + "test_no_new_privileges",
    "limits": BOUNDARIES + "test_the_memory_limit_holds",
    "runtime-socket": BOUNDARIES + "test_no_socket_of_the_host_is_there",
    "log": BOUNDARIES + "test_the_audit_log_is_nowhere_in_the_sandbox",
    "hosts": BOUNDARIES + "test_the_hosts_network_names_are_not_passed_in[/etc/hosts-hosts_file]",
    "detach": "tests/sandbox/test_terminal.py::test_ctrl_p_and_ctrl_q_reach_the_agent",
    "cwd": BOUNDARIES + "test_running_out_of_memory_writes_nothing_into_the_original",
    "gateway": NETWORK + "test_no_gateway_socket_and_no_relay_process_visible",
    "sys": NETWORK + "test_no_host_interfaces_in_sys",
    "network": NETWORK + "test_only_loopback_in_the_agent_network",
    "no-recovery": KILL + "test_killed_once_the_agent_has_worked[running]",
    "no-gateway-cleanup": KILL + "test_killed_before_the_agent_starts[gateway-0]",
    "no-stop": ENDINGS + "test_a_signal_ends_the_session[SIGTERM]",
    "process": ENDINGS + "test_each_command_leaves_no_process_and_opens_no_connection[run]",
    "connect": ENDINGS + "test_each_command_leaves_no_process_and_opens_no_connection[list]",
    "excluded": WORK + "test_excluded_files_are_not_in_the_sandbox",
    "history": WORK + "test_git_history_is_not_in_the_sandbox",
    "read-only": WORK + "test_read_only_files_do_not_change",
    "approval": WORK + "test_a_policy_nobody_approved_is_not_used",
    "escape": WORK + "test_review_shows_what_the_agent_tried_to_hide",
    "host-git": WORK + "test_nothing_of_the_workspace_ran_on_the_host",
    "stand-in": WORK + "test_a_stand_in_is_all_the_agent_sees_and_it_does_not_change",
    "on-block": ON_BLOCK + "test_an_agent_that_exits_at_once_is_still_caught",
    "apply-checks": (
        WORK + "test_apply_refuses_and_changes_nothing",
        WORK + "test_a_link_never_brings_host_text",
        WORK + "test_newer_work_in_the_project_is_not_overwritten",
    ),
}


def pytest(node: str, mutant: str) -> tuple[int, str]:
    environ = {**os.environ, "PROJECTFENCE_SANDBOX_TESTS": "1", VARIABLE: mutant}
    command = [sys.executable, "-m", "pytest", "-q", "-rA", "-p", "no:cacheprovider", node]
    done = subprocess.run(
        command, cwd=ROOT, env=environ, capture_output=True, text=True, timeout=300, check=False
    )
    return done.returncode, done.stdout


def last_lines(output: str) -> str:
    return "\n".join("    | " + line for line in output.splitlines()[-15:])


def main(chosen: list[str]) -> int:
    if set(EXPECTED) != AGENT | OTHER | VM_ONLY:
        raise SystemExit("EXPECTED and the list of mutants differ")
    unknown = set(chosen) - set(EXPECTED)
    if unknown:
        raise SystemExit(f"unknown mutants: {', '.join(sorted(unknown))}")
    if set(chosen) & VM_ONLY and os.environ.get(REAL_HOME_OK) != "1":
        raise SystemExit(
            f"{', '.join(sorted(VM_ONLY))}: only in a throwaway VM, with {REAL_HOME_OK}=1"
        )
    runs = []
    for mutant in chosen or [name for name in EXPECTED if name not in VM_ONLY]:
        nodes = EXPECTED[mutant]
        runs += [(mutant, node) for node in ((nodes,) if isinstance(nodes, str) else nodes)]
    bad = 0
    for mutant, node in runs:
        name = re.escape(node)
        _, plain = pytest(node, "")
        if not re.search(rf"^PASSED {name}", plain, re.MULTILINE):
            print(f"NO BASELINE  {mutant}: the unchanged test does not pass\n{last_lines(plain)}")
            bad += 1
            continue
        _, weakened = pytest(node, mutant)
        caught = re.search(rf"^FAILED {name}", weakened, re.MULTILINE) is not None
        print(
            f"{'caught' if caught else 'SURVIVED'}  {mutant}  ({node.split('::')[1]})", flush=True
        )
        if not caught:
            print(last_lines(weakened))
            bad += 1
    print(f"\n{len(runs) - bad} of {len(runs)} caught")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
