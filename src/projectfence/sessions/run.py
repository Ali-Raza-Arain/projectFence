"""What ``run`` does (SESSION_SPEC § 3, CLI_SPEC § 3.3, T4.5).

Recovery (step 2) runs in the CLI before every command. Here, in order:
3. take the project lock (exit 7); refuse a project with an interrupted apply (exit 7);
4. load the policy, run the environment checks, ask for approval of a new or changed policy;
5. inspect the project and show its warnings;
6. create the session folder and the record (``creating``) *before* copying, so a run killed
   during a long copy is still recovered; copy; build the baseline and the agent repository;
7. start the gateway;
8. start the sandbox. ``running`` is written, and the workspace is kept for good, just before
   the agent starts;
9. wait for Claude Code;
10. remove the sandbox, then the gateway, then the lock; count the changed files; ``ended``.

Every step registers what it creates with the tracker, so any failure or signal tears it down.
A failure before the agent starts marks the session ``failed`` and removes its folder (no agent
work exists). Once the agent has started, the workspace is always kept (N1). The audit log gets
``session.failed``, or ``sandbox.ended`` once the agent may have started; the CLI adds bugs and
failed cleanups after the teardown (T6.1).

Only the CLI writes to the terminal: lines go out through ``Ui``.
"""

import contextlib
import os
import signal
from collections.abc import Callable, Iterator, Mapping, Sequence
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Protocol

from projectfence import __version__, auth
from projectfence.audit import AuditLog, log_path
from projectfence.changes import ChangeSet, change_set, write_session_policy
from projectfence.envcheck import Check, Status, machine_checks
from projectfence.errors import Category, ExitCode, Interrupted, ProjectFenceError, signal_exit_code
from projectfence.policy import Policy, load
from projectfence.policy.approval import project_id
from projectfence.project import find_root, inspect
from projectfence.sandbox import pin, podman, prerequisites
from projectfence.sessions import lock, network, records, recovery
from projectfence.sessions.records import Record, State
from projectfence.system.text import escape_untrusted
from projectfence.system.tracker import TRACKER
from projectfence.workspace.baseline import create_repositories
from projectfence.workspace.copy import (
    copy_files,
    create_session_folder,
    write_fingerprints,
)
from projectfence.workspace.plan import Action, Plan, Reason, make_plan
from projectfence.workspace.replacements import require_stand_ins


class Ui(Protocol):
    def checks_failed(self, rows: Sequence[Check]) -> None: ...

    def approve(self, root: Path, policy: Policy) -> bool: ...

    def line(self, text: str) -> None: ...

    def restore_terminal(self) -> None:
        """Claude Code did not end cleanly, so it may have left the terminal in its own modes."""


@dataclass(frozen=True)
class Ended:
    """What the end output needs."""

    session_id: str
    changed_files: int
    blocked: network.Blocked
    claude_code: int
    log: Path
    empty: bool = False  # nothing to review or apply, and nothing apply would refuse
    # The host (raw) and port of the attempt that ended the session (network.on_block), if one did.
    forbidden: tuple[str, int] | None = None


class Declined(Exception):
    """The user did not approve the policy: nothing starts, exit 0."""


def _one(text: str) -> str:
    return escape_untrusted(text)


def _failed_checks(rows: Sequence[Check]) -> list[Check]:
    return [row for row in rows if row.status is Status.FAIL]


def _domains(policy: Policy) -> str:
    if not policy.allow:
        return "Anthropic only"
    return "Anthropic + " + ", ".join(policy.allow)


def _copied_bytes(workspace: Path, plan: Plan) -> int:
    total = 0
    for decision in plan.decisions:
        if decision.copied:
            with contextlib.suppress(OSError):
                total += os.lstat(workspace / decision.item.path).st_size
    return total


def run_session(
    start: Path,
    environ: Mapping[str, str],
    ui: Ui,
    *,
    api_key_env: bool = False,
    open_sandbox: Callable[..., podman.Sandbox] = podman.start,
) -> Ended:
    """Run one session. Raises ``ProjectFenceError`` (or ``Declined``) before the agent starts;
    after that it always returns or re-raises only after the sandbox is gone and the record is
    ``ended``. Everything created is registered with ``TRACKER``; the CLI tears it down."""
    tracker = TRACKER
    # 1 and 3: the project and its lock.
    root = find_root(start)
    pid = project_id(root)
    lock.acquire(environ, pid, tracker=tracker)
    recovery.refuse_interrupted(environ, str(root))

    # 4: policy, environment, approval.
    policy = load(root)
    api_key = auth.api_key(environ) if api_key_env else None
    binary = pin.current_binary(environ)
    rows = machine_checks(environ) + prerequisites(environ, image=policy.image, binary=binary)
    if _failed_checks(rows):
        ui.checks_failed(rows)
        raise _checks_error(rows)
    if not ui.approve(root, policy):
        raise Declined
    if binary is None:  # pragma: no cover - the binary check above fails first
        raise ProjectFenceError(
            "Claude Code is not pinned", "run 'projectfence update'", Category.ENVIRONMENT
        )

    # 5: inspect (the warnings are shown with the start lines below).
    plan = make_plan(inspect(root), policy)
    require_stand_ins(plan.project, policy)

    # 6: session folder and record first, then the copy and the repositories.
    with _setting_up():
        session_id = records.new_id(environ)
        session_dir, folder = create_session_folder(environ, session_id)
        record = Record(
            session_id, str(root), records.timestamp(), State.CREATING, records.current_owner()
        )
        records.write(environ, record)
        version = pin.current(environ) or "unknown"
        _announce(ui, session_id, root, policy, version, plan)
        audit = AuditLog.open(session_id, environ)
    tracker.register("audit log", audit.close)
    tracker.session = session_id
    try:
        audit.write("session.created", project_root=str(root), projectfence_version=__version__)
        _log_policy(audit, policy, plan)
        workspace = session_dir / "workspace"
        fingerprints, copy_warnings = copy_files(plan, workspace, environ)
        write_fingerprints(session_dir, fingerprints)
        write_session_policy(session_dir, policy, plan.project.submodules)
        for warning in [*plan.warnings(), *copy_warnings]:
            audit.write("warning", kind=warning.kind.value, path=warning.path)
        for warning in copy_warnings:
            ui.line(f"warning: {_one(warning.text)}")
        audit.write("copy.done", files=len(fingerprints), bytes=_copied_bytes(workspace, plan))
        create_repositories(session_dir)

        # 7: the gateway.
        tripwire = network.Tripwire() if policy.end_on_block else None
        gateway = network.start(
            environ, session_id, policy.allow, audit.write, tripwire=tripwire, tracker=tracker
        )

        # 8: the sandbox.
        spec = podman.Spec(
            session_id=session_id,
            session_dir=session_dir,
            read_only=plan.read_only(),
            claude_config=auth.project_config(environ, pid),
            credentials=None if api_key is not None else auth.credentials_file(environ),
            claude_binary=binary,
            gateway_dir=gateway.path.parent,
            limits=policy.limits,
            image=policy.image,
            term=environ.get("TERM"),
            api_key=api_key,
        )
        record = record.moved_to(State.READY)
        records.write(environ, record)

        def mark_running() -> None:
            nonlocal record
            running = record.moved_to(State.RUNNING)
            records.write(environ, running)
            record = running  # only once it is on disk: until then, nothing has started
            folder.release()  # from here on the workspace is always kept (N1)

        audit.write(
            "sandbox.started",
            runtime="podman",
            claude_version=version,
            memory_mib=policy.limits.memory_mib,
            cpus=policy.limits.cpus,
        )
        sandbox = open_sandbox(spec, environ, tracker=tracker, before_attach=mark_running)
    except BaseException as exc:
        if record.state in (State.CREATING, State.READY):
            failure = _setup_error(exc) if isinstance(exc, OSError) else exc
            audit.try_write("session.failed", exit_code=_exit_code(failure))
            _fail(environ, record)
            if failure is not exc:
                raise failure from None
        else:  # the agent was about to start, or just had
            audit.try_write("sandbox.ended", how=_how(exc), code=-1)
            ui.restore_terminal()
        raise

    # 9 and 10: wait, then tear down in order, whatever happens.
    code = -1
    how = "exit"
    changed = -1
    unsaved: str | None = None
    forbidden: tuple[str, int] | None = None
    try:
        if tripwire is None:
            code = podman.wait(sandbox)
        else:
            code = podman.wait_or_end(sandbox, tripwire.event)
    except BaseException as exc:
        how = _how(exc)
        raise
    finally:
        try:
            podman.stop(sandbox)
            gateway.stop()
        finally:
            # Looked at only now that the agent is gone: one that exits right after a forbidden
            # attempt ends the same way as one that is killed.
            if how == "exit" and tripwire is not None:
                forbidden = tripwire.first
                how = "exit" if forbidden is None else "blocked"
            logged = audit.try_write("sandbox.ended", how=how, code=code)
            built = _safe_changes(session_dir, root)
            changed = -1 if built is None else len(built.changes)
            record = record.moved_to(State.ENDED)
            try:
                records.write(environ, _with_changes(record, changed, version))
            except OSError as exc:  # it still says "running": the next command's recovery ends it
                unsaved = _reason(exc)
            if built is not None:
                logged = audit.try_write("changes.summary", **built.counts()) and logged
            if code != 0:  # killed, crashed or interrupted: before anything else is printed
                ui.restore_terminal()
    if unsaved is not None:  # nothing is lost, so not an error (owner decision 2026-12-21)
        ui.line(
            f"warning: the end of the session could not be saved ({unsaved}); free some space,"
            " and the next command finishes it"
        )
    if not logged:
        ui.line("warning: the end of the session could not be written to the audit log")
    return Ended(
        session_id,
        changed,
        network.summarize(gateway.blocked(), gateway.blocked_other()),
        code,
        log_path(session_id, environ),
        empty=built is not None and not built.changes and not built.refusals,
        forbidden=forbidden,
    )


def _reason(exc: OSError) -> str:
    """Why it failed, without the path that the full text of an ``OSError`` names."""
    return exc.strerror or "unknown reason"


def _setup_error(exc: OSError) -> ProjectFenceError:
    """A full disk or a permission problem before the agent starts (owner decision 2026-12-21)."""
    return ProjectFenceError(
        f"the session could not be set up: {_reason(exc)}",
        "free some disk space or check the permissions, then run again",
        Category.ENVIRONMENT,
    )


@contextlib.contextmanager
def _setting_up() -> Iterator[None]:
    try:
        yield
    except OSError as exc:
        raise _setup_error(exc) from None


def _how(exc: BaseException) -> str:
    return "signal" if isinstance(exc, Interrupted | KeyboardInterrupt) else "error"


def _exit_code(exc: BaseException) -> int:
    """The code the CLI exits with for ``exc`` (``cli.main``)."""
    if isinstance(exc, ProjectFenceError | Interrupted):
        return int(exc.exit_code)
    if isinstance(exc, KeyboardInterrupt):
        return signal_exit_code(signal.SIGINT)
    return int(ExitCode.INTERNAL)


def _with_changes(record: Record, changed: int, version: str) -> Record:
    return replace(record, changed_files=changed, claude_version=version)


def _safe_changes(session_dir: Path, root: Path) -> ChangeSet | None:
    """The change set at the end, or ``None``. A signal here skips only the count: the record must
    still become ``ended``. The CLI then reports the signal (exit 128 + n)."""
    try:
        return change_set(session_dir, root)
    except (ProjectFenceError, OSError, Interrupted):
        return None


def _fail(environ: Mapping[str, str], record: Record) -> None:
    """Mark a setup that never started the agent ``failed``; the tracker removes its folder."""
    with contextlib.suppress(OSError, ValueError):  # recovery handles a leftover record
        records.write(environ, record.moved_to(State.FAILED))


def _checks_error(rows: Sequence[Check]) -> ProjectFenceError:
    first = _failed_checks(rows)[0]
    return ProjectFenceError(
        f"the session cannot start: {first.name}: {first.detail}",
        first.fix or "run 'projectfence check' for details",
        first.category,
    )


def _log_policy(audit: AuditLog, policy: Policy, plan: Plan) -> None:
    audit.write(
        "policy.loaded",
        source="defaults" if policy.digest is None else "file",
        excluded=sum(1 for d in plan.decisions if d.reason is Reason.EXCLUDED),
        read_only=sum(1 for d in plan.decisions if d.action is Action.READ_ONLY),
        included=len(policy.include),
        allowed_domains=len(policy.allow),
        replaced=len(policy.replacements),
    )


def _plural(count: int, noun: str) -> str:
    return f"{count} {noun}" + ("" if count == 1 else "s")


def _announce(
    ui: Ui, session_id: str, root: Path, policy: Policy, version: str, plan: Plan
) -> None:
    """The start lines (owner decision 2026-12-14), then the project's warnings."""
    excluded = sum(1 for d in plan.decisions if d.reason is Reason.EXCLUDED)
    read_only = sum(1 for d in plan.decisions if d.action is Action.READ_ONLY)
    replaced = len(policy.replacements)
    replaced_text = f" · replaced {_plural(replaced, 'file')}" if replaced else ""
    image = policy.image or podman.DEFAULT_IMAGE
    ui.line(
        f"session {session_id} · project {_one(str(root))} · runtime podman · image {_one(image)}"
    )
    ui.line(
        f"Claude Code {_one(version)} · excluded {_plural(excluded, 'file')}{replaced_text}"
        f" · read-only {_plural(read_only, 'path')} · allowed domains: {_one(_domains(policy))}"
    )
    if policy.end_on_block:
        ui.line("a blocked network attempt ends this session (network.on_block)")
    for warning in plan.warnings():
        ui.line(f"warning: {_one(warning.text)}")


__all__ = ["Declined", "Ended", "Ui", "run_session"]
