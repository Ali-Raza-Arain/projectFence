# Architecture

Status: Approved by the owner 2026-11-07 · Date: 2026-11-07 ·
Sources: [PRD](../PRD.md), [functional](../requirements/FUNCTIONAL_REQUIREMENTS.md) and
[non-functional](../requirements/NON_FUNCTIONAL_REQUIREMENTS.md) requirements

> Nothing here is implemented yet. This describes the target design.
>
> Two parts depend on the runtime spike (K6): how the sandbox is built (§ 5) and how network
> control is wired (§ 6). Those sections give the contract that every option must meet, and
> list the options. The spike picks one, and an ADR records it.

## 1. Design principles

1. **The original project is read, never written, except by an approved apply.**
   Every other component treats it as read-only (N1).
2. **The sandbox sees only what it needs**: the workspace and the login folder. Everything else is
   absent, not merely denied (N2, FR-SBX-002).
3. **The workspace is untrusted.** Anything that comes back from it (files, names, links, git
   data) is input from an adversary. ProjectFence never runs or trusts anything in it (D32,
   NFR-SEC-008).
4. **Fail closed.** If a boundary cannot be set up, the session does not start (NFR-SEC-003).
5. **Own everything you clean up.** ProjectFence records each resource when it creates it, and
   removes only those (NFR-REL-004).
6. **No shell.** External programs are called with argument lists, through one module
   (NFR-SEC-004).
7. **Keep it small.** Use existing OS tools (git, the chosen runtime) instead of reimplementing
   them (PRD § 6).

## 2. Trust boundaries

```
 TRUSTED (host, user's rights)                         UNTRUSTED
┌──────────────────────────────────────────────┐   ┌──────────────────────────────┐
│ Developer + terminal                         │   │ SANDBOX                      │
│                                              │   │  Claude Code + any process   │
│ ProjectFence process                         │   │  it starts                   │
│                                              │   │                              │
│ Original project (read; written only by      │   │  sees: /workspace (rw,       │
│   approved apply)                            │   │        read-only sub-paths)  │
│                                              │   │        login folder          │
│ ProjectFence data (XDG data):                │   │                              │
│   trusted baseline, fingerprints,            │◄──┤  writes: workspace files     │
│   session records, backups                   │   │  (returned as untrusted      │
│                                              │   │   input, § 7)                │
│ Audit logs (XDG state)                       │   │                              │
│                                              │   │  network: only the gateway   │
│ Network gateway (allowlist) ─────────────────┼──►│  endpoint                    │
└──────────────────────┬───────────────────────┘   └──────────────────────────────┘
                       │ allowed domains only
                       ▼
                 Internet (Anthropic API + user-listed domains)
```

What crosses each boundary:

| From → To | What | Control |
|---|---|---|
| Original → workspace | Allowed files only | Policy matcher and copier (§ 4.3) |
| Host → sandbox | Workspace, login folder, chosen environment variables, terminal | Runtime mounts and environment (§ 5) |
| Sandbox → internet | Network connections | Gateway allowlist (§ 6) |
| Workspace → host | Changed files | Change set builder treats them as untrusted (§ 7) |
| Change set → original | An approved patch | Apply checks, backup and journal (§ 8) |

## 3. Components

| Component | Responsibility | Requirements |
|---|---|---|
| **cli** | Parses commands, prints output, asks for confirmation. Maps errors to exit codes (§ 10). The only component that prints to the terminal | NFR-USE-001 – 003 |
| **policy** | Loads and validates the policy file; supplies the defaults. Matches paths: exclude beats read-only, and include only adds gitignored files | FR-POL-* |
| **project** | Inspects the original repository: its root, the tracked, untracked and ignored files, and the warnings (uncommitted changes, submodules, outside symlinks, LFS) | FR-WS-001, FR-WS-009, FR-WS-010 |
| **workspace** | Creates the workspace and copies the allowed files. Records fingerprints. Creates the trusted baseline and the agent's own git repository | FR-WS-002 – 008, FR-WS-011 |
| **sessions** | Session records, states, the per-project lock, the session list, and recovery of leftovers after a crash | FR-SES-* |
| **sandbox** | A runtime interface (§ 5) plus the implementation the spike chooses. Starts, waits for and stops the sandbox | FR-SBX-*, FR-ENV-001 |
| **gateway** | The allowlist proxy. Decides per connection and reports every decision to audit | FR-NET-* |
| **auth** | The login folder, and passing an API key into the sandbox | FR-AUTH-* |
| **changes** | Builds the change set from the workspace against the trusted baseline. Classifies each change (binary, mode, symlink, host-code file, refused path) | FR-REV-*, NFR-SEC-008 |
| **apply** | Freshness, path and symlink checks; backup, journal, apply and restore | FR-APP-* |
| **audit** | Writes session events to the log. Strips secret values | FR-AUD-* |
| **envcheck** | Checks prerequisites: generic ones, plus those the runtime implementation declares. Changes nothing | FR-ENV-* |
| **system** | Shared low-level helpers: external program calls (argument lists, timeouts, minimal environment, hardened git), XDG paths, private file creation, signal handling and the resource tracker | NFR-SEC-004, NFR-SEC-006, NFR-REL-001 |

Dependencies point downward only:
- `cli` → feature components (`policy`, `project`, `workspace`, `sessions`, `sandbox`, `gateway`,
  `auth`, `changes`, `apply`, `envcheck`).
- Feature components → `audit` and `system`.
- `system` depends on nothing in the project.
- No feature component imports `cli`.

## 4. Data and storage

### 4.1 Locations

| What | Where | Mode | Seen by the sandbox |
|---|---|---|---|
| Policy file | Project root. Its name and format are in the policy spec | user's | Never (FR-POL-010) |
| Session data | `$XDG_DATA_HOME/projectfence/sessions/<session-id>/` (default `~/.local/share/...`) | 0700 | Only `workspace/` |
| ├ `workspace/` | The copy, plus the agent's own `.git` | 0700 | Yes, read-write except read-only paths |
| ├ `baseline/` | Trusted baseline: a git directory that only ProjectFence uses | 0700 | Never |
| ├ `session.json` | ID, project root, timestamps, state, ProjectFence PID, runtime handle | 0600 | Never |
| ├ `fingerprints` | SHA-256 of each copied original file, plus its mode and type (and target, for a symlink) | 0600 | Never |
| └ `apply/` | Backup and journal, only while an apply runs or after it was interrupted | 0700 | Never |
| Login folder | `$XDG_DATA_HOME/projectfence/auth/` | 0700 | Yes (FR-AUTH-001) |
| Per-project lock | `$XDG_DATA_HOME/projectfence/locks/<project-id>` | 0600 | Never |
| Policy approvals | `$XDG_DATA_HOME/projectfence/approvals/<project-id>`: the SHA-256 of the last approved policy file (FR-POL-011) | 0600 | Never |
| Audit logs | `$XDG_STATE_HOME/projectfence/logs/<session-id>.jsonl` (default `~/.local/state/...`) | 0600 | Never |

- `<project-id>` is derived from the real path of the repository root. Moving the project folder
  makes its old sessions show as belonging to a missing project. They can still be discarded.
- Nothing is ever written inside the original project, except the policy file when the user asks
  for it (FR-POL-001), and an approved apply.

### 4.2 Session states

```
 creating ──► ready ──► running ──► ended ──┬─► applying ──► applied (workspace removed)
    │                     │                 │       │
    │ setup fails         │ crash/kill      │       └─(failure: backup restored)─► ended
    ▼                     ▼                 │
 failed (cleaned)     stale ─(next command)► ended
                                            └─► discarded (workspace removed)
```

- **stale:** `running` with a dead ProjectFence process. Any later command except `check`
  removes the leftover sandbox and moves the session to `ended` (FR-SES-004).
- **applying + journal present:** an interrupted apply. Every command warns, and
  `apply <id> --restore` restores the backup (FR-APP-007).
- The per-project lock is held from `creating` until the sandbox is gone (FR-SES-007).

### 4.3 Copy (original → workspace)

1. `project` lists files with git: tracked files, plus untracked files that are not ignored. Git
   is run hardened (§ 9).
2. `policy` removes excluded paths and the policy file. It adds ignored files that match the
   include list, unless they are excluded.
3. `workspace` copies each file without following links:
   - **Regular files:** content and executable bit.
   - **Symlinks:** copied as links only if the target resolves inside the project and is not
     excluded. Otherwise they are skipped and reported.
   - **Hardlinks:** become independent files.
   - **Other file types** (devices, FIFOs, sockets): skipped and reported.

   Each copied file's fingerprint is recorded.
4. `workspace` creates:
   - the trusted baseline from the copied tree, in `baseline/`;
   - a separate, fresh git repository inside `workspace/` with one baseline commit, for the
     agent to use. The original `.git` is never copied (D27).
5. Read-only paths are passed to the runtime and mounted read-only (§ 5).

## 5. Sandbox runtime (contract; implementation chosen by the spike)

Every implementation must provide this interface:

| Operation | Contract |
|---|---|
| `prerequisites()` | List the checks for envcheck: binaries, user namespaces, the AppArmor restriction on Ubuntu 24.04, cgroup delegation for limits. Each comes with a fix |
| `start(spec)` | Start Claude Code with the terminal attached (FR-SBX-009). The spec holds: the workspace (rw), read-only sub-paths, the login folder, the environment (only the variables listed), the memory and CPU limits, and the gateway endpoint. Capabilities are dropped and privilege escalation is blocked (FR-SBX-004). Any failure means no sandbox (fail closed) |
| `wait(handle)` | Return when Claude Code exits |
| `stop(handle)` | Remove the sandbox and every process in it. Safe to call twice (NFR-REL-001) |
| `find_leftovers()` | Find sandboxes created by ProjectFence whose session is stale (FR-SES-004) |

Inside the sandbox:
- `HOME` is a throwaway folder.
- The login folder is mounted where Claude Code keeps its login.
- The workspace is the working folder.
- No host path exists other than these and the runtime's own read-only files.

**Options the spike compares** (K6, D13):

| Option | Strengths | Concerns to test |
|---|---|---|
| Rootless Podman, with an image that contains Claude Code | Both sources propose it. Mature isolation and limits. Claude Code version is pinned in the image | Not installed on the owner's machine yet. AppArmor on 24.04. Image build and update flow (FR-SBX-010) |
| bubblewrap, with the host's Claude Code mounted read-only | Already installed (`/usr/bin/bwrap`). Light. No image | AppArmor blocks unprivileged user namespaces on 24.04 by default. Limits need cgroups via systemd. Exposing the Claude Code binary without exposing the rest of home |
| Claude Code's built-in sandbox, inside our boundary | Anthropic maintains it | Not used: it is turned off inside our sandbox (D52). It does not separate the original from a copy by itself |

The spike also decides:
- that Claude Code's own sandbox can be turned off cleanly inside ours (D52);
- the default memory and CPU limits;
- the Anthropic domains Claude Code needs;
- whether the provisional start-time target holds (NFR-PERF-001, D51).

## 6. Network gateway (contract; wiring chosen by the spike)

- **The sandbox has no network route** except one gateway endpoint: a proxy port or a Unix socket
  bridged into the sandbox. It has no DNS resolver of its own. Every other attempt fails,
  including connections to IP addresses, the host and the local network (FR-NET-004).
- **The gateway runs outside the sandbox**, as part of the ProjectFence process. Clients inside
  reach it through the standard proxy environment variables. It is a forward proxy that decides
  by **host name**:
  - allowed: the Anthropic domains (FR-NET-002) and the policy allowlist (FR-NET-003);
  - refused: IP-literal destinations, and names that resolve to loopback, private or link-local
    addresses (FR-NET-004);
  - every decision goes to audit (FR-NET-005);
  - a block does not end the session (FR-NET-006).
- If the gateway cannot start, the session does not start (FR-NET-008).
- The gateway sees host names and byte counts only. It does not decrypt TLS.

## 7. Change set (workspace → host)

The workspace is untrusted (D32, NFR-SEC-008). The change set is built like this:

1. Scan the workspace without following links. Skip the agent's `.git`. Refuse any special file
   (device, FIFO, socket).
2. Compare the workspace against the **trusted baseline** in `baseline/`. ProjectFence runs git
   with:
   - its own git directory;
   - no system or global configuration;
   - hooks, fsmonitor, pagers, external diff and text conversion all disabled;
   - attributes from the workspace neutralized. One way: set `GIT_ATTR_SOURCE` to an empty
     tree; the host has git 2.43, and the spike confirms this works. If it can't be made safe,
     the comparison is done without git.
3. Classify each change:
   - added, changed, deleted or renamed;
   - mode change;
   - binary, with its size;
   - symlink, with its target;
   - a host-code file (the session spec has the list);
   - a refused path: read-only, excluded, or the policy file;
   - a symlink pointing outside the project.
4. Produce a summary, a readable diff, and the binary patch that apply uses.

Review (FR-REV-*) only reads this result. It never changes the workspace.

## 8. Apply (change set → original)

All checks run before any write. A failed check means: refuse, name each file and the reason,
leave everything unchanged, and keep the workspace (FR-APP-010).

1. Path checks:
   - no read-only path (including submodule content, D38), no excluded path, no policy file
     (FR-APP-002);
   - every path resolves inside the project root (FR-APP-009);
   - no symlink target outside the project (FR-APP-012).
2. Freshness: each touched original file still matches its fingerprint, and each added path is
   still absent (FR-APP-003).
3. The patch applies cleanly to the original: a dry-run check with hardened git (FR-APP-004).
4. Other original files that changed since the session started produce a warning only
   (FR-APP-005).
5. The user sees the summary and approves (FR-APP-001, D39).
6. Steps 2 and 3 run again, right before writing, because the original may have changed while the
   prompt waited.
7. Back up every touched original file into `apply/`, and write the journal (FR-APP-006).
8. Apply the patch to the working tree. No commit, no staging (FR-APP-008).
9. If a write fails, restore from the backup and report it. On success, remove the journal, the
   backup and the workspace, and log the outcome (FR-APP-011).

A crash between steps 7 and 9 leaves the journal behind. The next command warns about it, and
`apply <id> --restore` restores the backup (FR-APP-007, NFR-REL-003).

## 9. External programs

- One module in `system` runs every external program (git, the runtime binaries):
  - argument lists only, never a shell (NFR-SEC-004);
  - a timeout on every call, except the interactive sandbox;
  - output captured;
  - a minimal environment.
- **Git is always run hardened:**
  - `GIT_CONFIG_NOSYSTEM`, and no global configuration;
  - hooks pointed at an empty path;
  - fsmonitor off;
  - no pager;
  - no external diff and no text conversion.
- File names reach git through argument lists after `--`, or through NUL-separated input. They are
  never interpolated into a string.

## 10. Errors and exit codes

Each error belongs to one category. It carries a message and a next step for the user
(NFR-USE-001). The CLI spec assigns the exit codes.

| Category | Examples |
|---|---|
| Usage | Unknown command or flag |
| Policy | Invalid policy, unknown key, bad pattern |
| Project | Not a git repository; an unsupported item the user must resolve |
| Environment | A missing prerequisite (envcheck) |
| Refused | Apply refused: stale, forbidden path, outside symlink. Session refused: project locked |
| Sandbox | The runtime failed to start or stopped unexpectedly |
| Interrupted | SIGINT, SIGTERM or SIGHUP during setup or apply |
| Internal | A bug. The traceback goes to the log, not the terminal |

**Cleanup failures** are always reported, never hidden. They are logged, and the session is
left in a state the next run can repair.

## 11. Lifecycle and cleanup

- When a resource is created, it is registered with a resource tracker: workspace folder,
  sandbox, gateway, lock, backup. On the way out, the tracker tears them down in reverse order.
- SIGINT, SIGTERM and SIGHUP start the same teardown (FR-SES-003). Inside a running session,
  the terminal's Ctrl+C goes to Claude Code (FR-SBX-009). A signal sent to ProjectFence itself
  ends the session.
- The workspace is **not** part of the session teardown. It stays until apply or discard (N1).
  The only exception is a session whose sandbox never started: its workspace holds no agent
  work, so it is removed. Once the sandbox has started, the workspace is always kept.
- After a SIGKILL, `sessions` recovery on the next command (except `check`) replaces the teardown
  (§ 4.2).

## 12. Repository layout (target)

```
projectfence/                     repository root
├── src/projectfence/             Python package (standard src layout; see the language ADR)
│   ├── __main__.py
│   ├── cli/
│   ├── policy/
│   ├── project/
│   ├── workspace/
│   ├── sessions/
│   ├── sandbox/                  runtime interface + chosen implementation
│   ├── gateway/
│   ├── auth/
│   ├── changes/
│   ├── apply/
│   ├── audit/
│   ├── envcheck/
│   └── system/
├── tests/
│   ├── fixtures/                 repository builders, hostile-workspace builders, captured output
│   ├── unit/                     no root, no network, no runtime (NFR-MNT-002)
│   ├── integration/              real git and files; fake runtime and gateway
│   ├── sandbox/                  need the chosen runtime
│   └── escape/                   the escape suite (FR-VER-*); needs the runtime
├── docs/
└── (README, LICENSE, CHANGELOG, packaging files)
```

## 13. Decisions behind this architecture

| ADR | Decision | Status |
|---|---|---|
| [ADR-0002](../adr/0002-python-implementation-language.md) | Python | Accepted |
| [ADR-0003](../adr/0003-copy-based-workspace.md) | A copy-based workspace with its own baseline | Accepted |
| [ADR-0004](../adr/0004-untrusted-workspace-trusted-baseline.md) | Untrusted workspace, trusted baseline (§ 7) | Accepted |
| [ADR-0005](../adr/0005-approved-fresh-patch-promotion.md) | Approved, fresh patch promotion (§ 8) | Accepted |
| [ADR-0006](../adr/0006-network-allowlist-gateway.md) | One allowlist gateway outside the sandbox (§ 6) | Accepted |
| [ADR-0007](../adr/0007-policy-file-format.md) | `.projectfence.yaml` (YAML) | Accepted |
| [ADR-0009](../adr/0009-secrets-and-login-handling.md) | Secrets and login handling | Accepted |
| ADR-0010 | Sandbox runtime: Podman, bubblewrap or Claude Code's sandbox (§ 5) | Planned after the spike |
| ADR-0011 | Gateway wiring, default limits, turning off Claude Code's own sandbox (§ 5, § 6, D52) | Planned after the spike |

## 14. Known limits

- Containers and namespaces share the host kernel. A kernel exploit inside the sandbox is out of
  scope (PRD § 6).
- The agent can read its own login inside the sandbox. The login folder is shared by every
  session, so one session's agent could leave files there that a later session sees. The spike
  checks whether Claude Code works with a narrower mount. The credential proxy (F-16) is the
  later fix.
- The agent sees no git history (D27).
- Tests that need excluded files cannot run (D21).
