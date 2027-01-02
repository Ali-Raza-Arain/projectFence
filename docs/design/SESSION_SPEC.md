# Session Specification

Status: Approved by the owner 2026-11-07 · Date: 2026-11-07 ·
Sources: [functional requirements](../requirements/FUNCTIONAL_REQUIREMENTS.md),
[architecture § 4, § 7, § 8, § 11](../architecture/ARCHITECTURE.md)

> Implemented (T6.1).

This spec covers what a session is, what `run` does step by step, how special items in a project
are handled, which files review highlights, and the audit log format.

## 1. Session ID

- Six lowercase letters and digits, drawn at random (for example `k3f9qa`), and unique among
  kept sessions.
- Commands accept the full ID or a unique prefix (CLI_SPEC § 1).

## 2. Session record and states

`session.json` (mode 0600, architecture § 4.1) holds:

| Field | Meaning |
|---|---|
| `id` | The session ID |
| `project_root` | Real path of the original repository root |
| `created`, `ended` | Timestamps (UTC, RFC 3339) |
| `state` | One of the states below |
| `owner` | The ProjectFence process that owns the session: its PID and its start time (from `/proc/<pid>/stat`), so a reused PID never counts as the owner (owner decision 2026-12-14, T4.4) |
| `runtime` | The runtime name. The handle to find and stop the sandbox is the session ID (container names, T4.1) |
| `format` | The record format version (1) |
| `changed_files` | Number of changed files, recorded when the session ends |
| `claude_version` | The Claude Code version in the sandbox |

**Recovery.** Every command except `check` (which never changes anything, FR-ENV-003) and `status` (which only reads) starts by:
- removing the sandboxes of `stale` sessions;
- removing the gateway socket folder of a session whose owner is dead (owner decision 2026-12-19,
  T4.8);
- moving those sessions to `ended`;
- removing `failed` sessions whose owner is dead, with any container their teardown left (owner
  decision 2026-12-19, T4.8; a live owner is still cleaning up and is left alone), and sessions
  stuck in `creating` or `ready` whose owner is dead
  (treated as `failed`: no agent has run, so nothing of value is lost; `run` writes `running`
  before it starts the agent; owner decision 2026-12-14, T4.4);
- removing `applied` and `discarded` sessions whose owner is dead: the command finished its work, but
  the folder was not removed completely (T5.4, T5.5). A removal deletes `session.json` last, so it can
  always be finished; an empty session folder is removed too (T5.6);
- warning about any interrupted apply: `applying` with a dead owner. An apply makes its own process
  the owner, so one that still runs in another terminal is not called interrupted (T5.4).

Podman is called only for those sessions. A record that cannot be read is reported and left as
is. A sandbox that cannot be removed is reported; the session stays `stale` and the next command
tries again. Each recovered session prints, on stderr:

```
recovered session k3f9qa: ProjectFence was stopped; its sandbox was removed
  the workspace is kept: review it with 'projectfence review k3f9qa'
```

An interrupted apply is never restored automatically; `apply <id> --restore` restores it.

The record is internal. Its fields may change between versions; ProjectFence migrates old records
or reports them clearly.

| State | Meaning | Next |
|---|---|---|
| `creating` | Copy and setup are in progress | `ready`, or `failed` |
| `failed` | Setup failed before the sandbox started. The half-made workspace was removed | Record removed by the next command other than `check` |
| `ready` | Workspace done; the sandbox is not started yet | `running` |
| `running` | The sandbox is running | `ended`, or `stale` |
| `stale` | `running`, but the owning process is dead (found by the next command other than `check`) | `ended`, after leftovers are removed (FR-SES-004) |
| `ended` | The sandbox is gone; the workspace is kept | `applying`, or `discarded` |
| `applying` | An apply is in progress; the journal exists | `applied`, back to `ended` after a restore, or `discarded` if the project is gone (T5.5) |
| `applied` | Applied; the workspace is removed (D25) | Record removed; the log stays |
| `discarded` | Discarded; the workspace is removed. Written before the deletion starts, so a half-deleted workspace is never reviewed or applied | Record removed; the log stays |

## 3. What `run` does

Each step that creates something registers it for teardown (architecture § 11).

1. Resolve the project root with hardened git (FR-WS-001).
2. **Recover leftovers.**
   - For every `stale` session of any project: remove its sandbox and mark it `ended`.
   - If an interrupted apply exists, warn about it (CLI_SPEC § 3.6). If it is in this project,
     stop with exit 7: the agent would work on a half-changed copy (owner decision 2026-12-19).
     This is checked once the lock of step 3 is held, so an apply cannot start in between (T5.4).
3. Take the per-project lock. If it is already held by a running session: exit 7 (FR-SES-007).
4. Environment checks (FR-ENV-005). Load and validate the policy, or use the defaults
   (FR-POL-005). If the policy file is new or changed since its last approval, ask for approval
   (FR-POL-011).
5. Inspect the project, check the stand-ins of `replace` (POLICY_SPEC § 5.1; exit 3) and print the
   warnings (§ 4).
6. Create the session folder (0700) and the record in state `creating`. Copy the files, record
   the fingerprints and the policy in use (§ 7), then create the trusted baseline and the agent's
   git repository (architecture § 4.3).
7. Start the gateway. If it fails, stop: no sandbox (FR-NET-008).
8. Start the sandbox with the terminal attached. State `running`.
9. Wait for Claude Code to exit, for SIGINT, SIGTERM or SIGHUP sent to ProjectFence, or, with
   `network.on_block: "end"`, for the first forbidden attempt (POLICY_SPEC § 6.1).
10. Tear down the sandbox and the gateway, then release the lock. Build the change summary,
    record `changed_files`, set the state to `ended`, and print the end summary
    (CLI_SPEC § 3.3).

If step 6 or 7 fails, or step 8 fails before the sandbox has started, the session becomes
`failed`. Its half-made workspace is removed, because no agent work exists yet. Once the sandbox
has started, the workspace is always kept, whatever happens next (N1).

## 4. Special items in the project (FR-WS-009, FR-WS-010)

| Item | How it is handled | Warning text (shape) |
|---|---|---|
| Uncommitted changes in the original (staged, unstaged, or untracked files git does not ignore) | Copied as they are. The baseline includes them, so the change set holds only the agent's changes | `the project has uncommitted changes; the copy includes them as they are` |
| Submodule | (D38) Its checked-out files are copied **read-only**, without its `.git`. Changes inside it are refused at apply. Policy exclusions still apply inside it | `submodule <path> is copied read-only` |
| Submodule that is not checked out | Nothing to copy (T2.5) | `submodule <path> is not checked out; nothing of it is copied` |
| Separate git repository inside the project (not a submodule; git lists it only as `<path>/`) | Not copied (D64). An ignored one is not named, unless `include` asks for it | `<path> is a separate git repository inside the project and is not copied` |
| Symlink whose target is outside the project. An absolute target always counts, and so does a relative one that climbs above the root as written (`../proj/a`), because in the workspace the root has another name (T2.5) | Not copied (FR-WS-005) | `symlink <path> points outside the project and is not copied` |
| Symlink to an excluded file, or to the policy file | Not copied. The target is read as text, one step: a link to another skipped link just dangles in the workspace (T2.6) | `symlink <path> points to an excluded file and is not copied` |
| Symlink into `.git` (such as `cfg -> .git/config`) | Not copied: in the workspace `.git` is the agent's new repository (owner decision 2026-12-04, T2.6) | `symlink <path> points into .git and is not copied` |
| File with a hard link whose other name is not copied (excluded, ignored, or outside the project) | Not copied, so excluded content never appears under another name (FR-WS-011, owner decision 2026-12-04, T2.7) | `<path> is a hard link to a file that is not copied, and is not copied` |
| Tracked file deleted from disk | Nothing to copy; the uncommitted-changes warning covers it (owner decision 2026-12-04) | none |
| Git LFS file | Its checked-out content is copied. A change shows as binary in review | `<n> Git LFS files are copied as checked out` |
| Device, FIFO or socket (git never lists an untracked one, so only a tracked path that became one is named) | Not copied | `<path> is a special file and is not copied` |
| Empty folder | Not copied; git does not track it | none |

An excluded item gets no warning of its own, whatever it is: exclusion wins, silently, and
`check --files` lists it (owner decision 2026-12-04, T2.6). The LFS count counts only copied
files. The copy plan (`workspace/plan.py`) gives the warnings that `run` prints.

## 5. Host-code files (FR-REV-004)

These are files that can run code on the host later, or steer future agent sessions. Review and
apply highlight a change to any path that matches one of these patterns (POLICY_SPEC § 3 syntax):

```
.claude/            CLAUDE.md           CLAUDE.local.md     AGENTS.md
.mcp.json           .envrc              .npmrc
.github/workflows/  .github/actions/    .gitlab-ci.yml
.vscode/            .devcontainer/      .husky/             .githooks/
.pre-commit-config.yaml                 .gitattributes      .gitmodules
```

Each highlight says why the file matters, for example:
- `runs when you cd into the folder (direnv)`;
- `runs in CI`;
- `changes how Claude Code behaves in this project`.

The list is not complete. Review always reminds the user that build files and scripts also run
code.

## 6. Audit log (FR-AUD-*)

### 6.1 Place and format

- **File:** `$XDG_STATE_HOME/projectfence/logs/<session-id>.jsonl`, mode 0600. It is kept after
  apply or discard (FR-AUD-004).
- **Retention:** no rotation in the MVP; the user deletes old logs.
- **Format:** JSON Lines, one event per line. Each line is an object with these fields:
  - `ts`: UTC, RFC 3339, with milliseconds;
  - `session`;
  - `event`;
  - the fields for that event.
- **The log never contains secret values** (FR-AUD-003):
  - no file contents;
  - no environment values;
  - no API keys or tokens.

  File paths are logged. Only the fields listed in § 6.2 can be written, and a field named like
  a secret is refused. A text value that looks like a key, a token or a password assignment is
  written as `[redacted]`. Lines are ASCII-only JSON, so the log is safe to print (T1.8).

### 6.2 Events

| `event` | Fields |
|---|---|
| `session.created` | `project_root`, `projectfence_version` |
| `session.failed` | `exit_code`: the session ended before the agent started (T6.1, owner decision 2026-12-21) |
| `session.recovered` | none. The session was cut short, and a later command removed what was left of it (T4.4; owner decision 2026-12-19). If the log cannot be written, the recovery goes on |
| `warning` | `kind`, `path` |
| `policy.loaded` | `source` (`file` or `defaults`), and counts: `excluded`, `read_only`, `included`, `allowed_domains`, and `replaced` since 0.2.0 (owner decision 2026-12-31) |
| `copy.done` | `files`, `bytes` |
| `sandbox.started` | `runtime`, `claude_version`, `memory_mib`, `cpus` |
| `net.allow` | `host`, `port`: logged when a tunnel is allowed, before it connects |
| `net.block` | `host` (or `ip`), `port`, `reason` (`not_allowed`, `ip_literal`, `private_address`, `port`, `bad_name`, `unresolved`, `bad_request`, `too_many`; T3.2). Host text that is not a valid name is escaped and cut to 255 characters. A malformed request has `host` empty and `port` 0 |
| `net.closed` | `host`, `port`, `bytes_up`, `bytes_down`, `seconds`: when an allowed tunnel ends (T3.2, owner decision 2026-12-07). Never contents |
| `sandbox.ended` | `how` (`exit`, `signal`, `error`, and since 0.2.0 `blocked`: a forbidden attempt ended the session, named by the `net.block` before it; owner decision 2027-01-02), `code`: Claude Code's exit code, or -1 when it is not known |
| `changes.summary` | Counts: `added`, `changed`, `deleted`, `renamed`, `binary`, `host_code`, `refused`, `lines_added`, `lines_deleted`. Written when a session ends, and at every review (owner decisions 2026-12-19, T5.2) |
| `apply.refused` | `reasons`: a list of `{path, reason}` |
| `apply.done` | `files` |
| `apply.restored` | `files`, `cause` (`write_failed`, `stale`: a file changed during the apply, `interrupted`: by `--restore`; T5.4) |
| `discard.done` | none |
| `cleanup.failed` | `resource`, `error` (its type). Written by each command that could not remove something, so it can repeat (T6.1) |
| `internal.error` | `error_type`, `locations` (code locations only, at most the 20 innermost). Never the exception message, which can hold workspace text or secrets (T1.3) |

An outcome that has already happened (an end, a failed cleanup, a bug) is logged if possible: a log
that cannot be written then changes neither the cleanup nor the exit code (T6.1).

New events may be added. Existing fields keep their meaning. Readers must ignore fields they do
not know.

## 7. What a change set holds (owner decisions 2026-12-19)

| In the workspace | Review | Apply |
|---|---|---|
| A change to a copied file, or a new file that git does not ignore | Shown | Applied after approval |
| A new file that the workspace's `.gitignore` rules ignore (`node_modules/`, build output) | Named as left out. An ignored folder is one entry | Never applied. It is deleted with the workspace, so it is named again before the approval |
| A file copied through `include`, changed by the agent | Shown: it is in the baseline, so ignore rules do not hide it | Applied after approval |
| A git repository the agent created in a subfolder | Warning that names the folder | Refused: git does not reliably show what is inside |
| A device, FIFO or socket | Warning | Refused |
| A file that cannot be read, or a path that git cannot store (such as `.GIT/x`) | Warning | Refused: it would be missing from the change set (T5.1) |
| A symlink that leads outside the project, also by way of other symlinks, or that loops | Warning | Refused |

A repository or special file inside an ignored folder (a package in `node_modules/`) is left out
with that folder, so it is not a refusal.

**Policy.** The session folder keeps the policy the session started with: the exclude and read-only
patterns and the submodule paths. Review and apply check every path against it **and** against the
project's current policy. A path that either of them protects is refused, so loosening the file
later does not open an old session, and tightening it counts at once. If the current policy is
invalid, or the session's policy is missing or unreadable, apply refuses.
