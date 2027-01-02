# Architecture

Status: Approved by the owner 2026-11-07; § 4.1, § 5, § 6, § 7, § 9, § 13 and § 14 updated after the M0 spikes on 2026-11-12 (ADR-0010 and ADR-0011, Accepted) · Date: 2026-11-12 ·
Sources: [PRD](../PRD.md), [functional](../requirements/FUNCTIONAL_REQUIREMENTS.md) and
[non-functional](../requirements/NON_FUNCTIONAL_REQUIREMENTS.md) requirements

> Implemented: sessions (M1 – M4), and review, apply and discard (M5).
>
> The M0 spikes (T0.2–T0.7) decided the runtime and the network wiring:
> - § 5: rootless Podman (ADR-0010);
> - § 6: `--network=none` plus a Unix-socket gateway (ADR-0011).
>
> The spike evidence is summarised in ADR-0010 and ADR-0011.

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
| **sessions** | Session records, states, the per-project lock, the session list, the live status, and recovery of leftovers after a crash | FR-SES-* |
| **sandbox** | A runtime interface (§ 5) plus the implementation the spike chooses. Starts, waits for and stops the sandbox | FR-SBX-*, FR-ENV-001 |
| **gateway** | The allowlist proxy. Decides per connection and reports every decision to audit | FR-NET-* |
| **auth** | The login folder, and passing an API key into the sandbox | FR-AUTH-* |
| **changes** | Builds the change set from the workspace against the trusted baseline. Classifies each change (binary, mode, symlink, host-code file, refused path) | FR-REV-*, NFR-SEC-008 |
| **apply** | Freshness, path and symlink checks; backup, journal, apply and restore | FR-APP-* |
| **audit** | Writes session events to the log. Strips secret values | FR-AUD-* |
| **envcheck** | Checks prerequisites: generic ones, plus those the runtime implementation declares. Changes nothing | FR-ENV-* |
| **system** | Shared low-level helpers: external program calls (argument lists, timeouts, minimal environment, hardened git), path containment, private files and atomic writes, reading and scanning without following links, escaping untrusted text, XDG paths, signal handling and the resource tracker | NFR-SEC-004, NFR-SEC-005, NFR-SEC-006, NFR-SEC-008, FR-REV-007, NFR-REL-001 |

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
| ├ `policy` | The exclude and read-only patterns and the submodule paths the session started with (T5.1) | 0600 | Never |
| └ `apply/` | Backup and journal, only while an apply runs or after it was interrupted | 0700 | Never |
| Credentials file | `$XDG_DATA_HOME/projectfence/auth/.credentials.json` | 0600 in a 0700 folder | Only this file, mounted into the project's Claude config folder (D57) |
| Per-project Claude config | `$XDG_DATA_HOME/projectfence/claude/<project-id>/` (Claude Code's settings, history and onboarding state for this project only) | 0700 | Yes, as `CLAUDE_CONFIG_DIR` (FR-AUTH-006) |
| Pinned Claude Code binary | `$XDG_DATA_HOME/projectfence/claude-bin/<version>` (copied by `update`), and `claude-bin/current` (0600) naming the version in use | 0755 file in a 0700 folder | Yes, read-only (FR-SBX-010) |
| Gateway socket | `$XDG_RUNTIME_DIR/projectfence/<session-id>/gw.sock`. The folder is short, because socket paths are limited to 108 bytes | 0700 folder | Never. Only the relay container sees the folder, read-only (ADR-0011, § 6) |
| Per-project lock | `$XDG_DATA_HOME/projectfence/locks/<project-id>` | 0600 | Never |
| Policy approvals | `$XDG_DATA_HOME/projectfence/approvals/<project-id>`: the SHA-256 of the last approved policy file (FR-POL-011) | 0600 | Never |
| Audit logs | `$XDG_STATE_HOME/projectfence/logs/<session-id>.jsonl` (default `~/.local/state/...`) | 0600 | Never |
| Crash logs | `$XDG_STATE_HOME/projectfence/crash/<UTC time>-<pid>.log`: the exception types and code locations of an internal error (exit 1), never the messages (D62). The folders must be real and user-owned; never a relative path | 0600 in a 0700 folder | Never |

- `<project-id>` is the SHA-256 (hex) of the real path of the repository root (owner decision
  2026-12-07, T2.9), so no path text appears in a file name. Moving the project folder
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

- **stale:** `running` with a dead ProjectFence process. Any later command except `check` and `status`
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
   - **Regular files:** content and executable bit: mode 0755 if the owner may run the
     original, else 0644. Folders inside the workspace are 0755; the session folder and
     `workspace/` are 0700 (owner decision 2026-12-04, T2.7).
   - **Symlinks:** copied as links only if the target resolves inside the project and is not
     excluded. Otherwise they are skipped and reported.
   - **Hardlinks:** become independent files. A file with a name outside the copy set (more
     links than copied names, such as a second name of an excluded `.env`) is not copied, and
     is reported (FR-WS-011, owner decision 2026-12-04, T2.7).
   - **The project changes during the copy** (a planned file gone, a link or folder now, or a
     link target changed): the copy stops with exit 4 and the session folder is removed. An
     unreadable file stops it too, naming the file (exit 4); a write failure is exit 5 (T2.7).
   - **Other file types** (devices, FIFOs, sockets): skipped and reported.

   - **Replacements** (`replace`, FR-WS-012): last, the stand-in's content is written at the excluded
     path. They are mounted read-only and have no fingerprint, because apply never touches them.

   Each copied file's fingerprint is recorded: the SHA-256 of exactly the bytes copied, with the
   original's mode, or the target for a symlink, in `fingerprints` (JSON, 0600).
4. `workspace` creates:
   - the trusted baseline from the copied tree, in `baseline/`;
   - a separate, fresh git repository inside `workspace/` with one baseline commit, for the
     agent to use. The original `.git` is never copied (D27).

   Both: `init --template=` (no hook samples), `add --all --force` (the copied `.gitignore`
   must not leave out included files), branch `main`, first commit by
   `ProjectFence <projectfence@localhost.invalid>`. The agent repository's config names the
   agent `Claude <claude@projectfence.invalid>` for its own commits. The baseline is always used
   with the workspace's attributes neutralized and its `.git` never read (owner decisions
   2026-12-04, T2.8).
5. Read-only paths are passed to the runtime and mounted read-only (§ 5).

## 5. Sandbox runtime: rootless Podman (ADR-0010)

The runtime sits behind this interface, so another backend could be added later:

| Operation | Contract |
|---|---|
| `prerequisites()` | List the checks for envcheck, each with a fix: `podman`, subordinate ID ranges, cgroup v2 delegation of `cpu memory pids`, the image, and the pinned Claude Code binary |
| `start(spec)` | Start Claude Code with the terminal attached (FR-SBX-009). The spec holds the workspace (rw), read-only sub-paths, the per-project Claude config, the credentials file, the pinned binary, the relay container (its image, the relay script and the gateway folder; § 6), the environment (only the variables listed), the limits and the image. Any failure means no sandbox (fail closed) |
| `wait(handle)` | Return when Claude Code exits |
| `stop(handle)` | Remove the sandbox and every process in it. Safe to call twice (NFR-REL-001) |
| `find_leftovers()` | Find sandboxes created by ProjectFence whose session is stale (FR-SES-004) |

**Podman recipe** (from T0.2 FINDINGS § 2; every item verified):
- **Identity and privileges:** `--userns=keep-id --user <uid>:<gid>`, so that files the agent
  writes belong to the user; `--cap-drop=ALL --security-opt=no-new-privileges`.
- **Filesystem:**
  - `--read-only --tmpfs /tmp`, with `HOME=/tmp`;
  - the workspace at `/workspace` (rw), and each read-only path bind-mounted `:ro` over it;
  - the per-project Claude config folder (rw), as `CLAUDE_CONFIG_DIR`;
  - `.credentials.json` bind-mounted (rw) into it;
  - the pinned Claude Code binary (ro);
  - ProjectFence's own `/etc/hosts` (ro), in both containers: it names only `localhost`. Podman
    would otherwise copy the host's file, with the host's name (TH-01, M4 review).

  The gateway socket folder is **not** mounted here; only the relay container has it (§ 6).
- **Terminal:** `podman start --attach --detach-keys=`. Podman's default detach keys (Ctrl+P Ctrl+Q)
  would end the session, and hold back every Ctrl+P (M4 review).
- **Limits** (D58): `--memory=<m> --memory-swap=<m> --cpus=<c> --pids-limit=<p>`. The defaults are
  4 GiB, 2 CPUs and 1024 processes; the policy can change them.
- **Network:** `--network=none` (§ 6).
- **Environment:** only what is listed here:
  - `HOME`, `TERM`, `CLAUDE_CONFIG_DIR`, `HTTPS_PROXY` and `HTTP_PROXY`;
  - `CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC=1`, `DISABLE_AUTOUPDATER=1` and
    `CLAUDE_CODE_DISABLE_OFFICIAL_MARKETPLACE_AUTOINSTALL=1` (FR-SBX-012);
  - `ANTHROPIC_API_KEY`, only with `--api-key-env`.
- **The image** comes from the policy's `sandbox.image`. The default is a local image that
  `update` builds from `ubuntu:24.04`, with git and Python 3 (D56, FR-SBX-014).
- **The current folder** of every `podman` call is the session folder, never the project. An
  OOM-killed container makes conmon write an `oom` file into the current folder (FR-SBX-013,
  TH-25).
- **Claude Code's own sandbox** stays off. bwrap is not in the image, and it would be blocked
  anyway (D52).

## 6. Network gateway: Unix-socket bridge (ADR-0006, ADR-0011)

- **The sandbox has `--network=none`:** only `lo`, no DNS, no route. Every attempt fails except
  through the gateway. This covers direct IP connections, DNS, the host's LAN address, its
  services and link-local addresses (FR-NET-004; verified in T0.5).
- **The gateway runs on the host**, in the ProjectFence process. It listens on a Unix socket in a
  0700 folder under `$XDG_RUNTIME_DIR` (§ 4.1). If the path does not fit in 108 bytes, the session
  does not start.
- **A relay container bridges the pod to the socket** (T3.3, ADR-0011):
  - the relay container owns the network namespace (`--network=none`, `--userns=keep-id`). It
    starts first;
  - the agent's container is created in the relay's namespaces (`--network=container:<relay>`,
    `--userns=container:<relay>`), so the two share only `lo`. It is not started until the
    attach: `podman run --network=container:<x>` would start `<x>` (T4.5 probe). A container in
    another's network namespace gets the host's `/sys` (interface names, MAC addresses; T3.3
    spike), so the agent gets an empty read-only `/sys` (`--tmpfs=/sys:ro,size=0`); the cgroup
    files stay at `/sys/fs/cgroup` (T4.5 decisions 7 and 8);
  - the relay container runs ProjectFence's own default image (it has Python), never
    `sandbox.image`, so the relay works in any image the user picks. It is hardened like the
    sandbox (§ 5) and has its own process namespace: the agent cannot see or stop it;
  - only the relay container gets the socket's folder (ro) and the relay script
    (`gateway/relay.py`, ro). It maps `127.0.0.1:18080` to the socket and prints
    `relay: ready`; the agent's container is created and started only after that line;
  - `HTTPS_PROXY` and `HTTP_PROXY` in the agent's container point at `http://127.0.0.1:18080`.
- **It is a forward proxy that decides by host name:**
  - **allowed:** `api.anthropic.com` and `platform.claude.com` (FR-NET-002), plus the policy
    allowlist (FR-NET-003);
  - **refused:** IP-literal destinations; every port but 443; and names that resolve to any
    address that is not public: loopback, private, link-local, unspecified, multicast, CGNAT,
    reserved, and IPv6 forms that embed one of those (IPv4-mapped, NAT64, IPv4-compatible,
    6to4). A name is refused if any of its addresses is (FR-NET-004; owner decisions
    2026-12-07, T3.1);
  - **resolved once:** the proxy connects only to the addresses that were checked, in resolver
    order, so DNS cannot change the answer between the check and the connect;
  - every decision goes to audit (FR-NET-005); repeated blocks of the same host are shown once,
    with a count;
  - a block does not end the session (FR-NET-006), unless the policy sets `network.on_block: "end"`
    (FR-NET-009). The gateway then reports the first forbidden attempt, and `run` kills the agent's container,
    not the attached client, so the client takes the terminal out of raw mode;
  - a Claude Code that is killed or crashes cannot switch off its own terminal modes (mouse reports,
    its separate screen). After every session that did not end with code 0, `cli` switches them off,
    puts the saved terminal settings back and drops pending input, before it prints the end lines;
  - **only `CONNECT`** (plain HTTP gets 403). Limits (owner decisions 2026-12-07, T3.2): the
    request head within 10 s (408) and at most 8 KiB (431); DNS 5 s; connect 10 s per address;
    a tunnel closes after 10 minutes with no bytes either way; at most 64 tunnels (503). If the
    audit write for an allowed tunnel fails, the tunnel is refused.
- `XDG_RUNTIME_DIR` must be an absolute, private (0700) folder of the user; otherwise the session
  does not start (exit 5). There is no fallback to `/tmp` (owner decision 2026-12-07).
- If the gateway cannot start, the session does not start (FR-NET-008).
- The gateway sees host names and byte counts only. It does not decrypt TLS.

## 7. Change set (workspace → host)

The workspace is untrusted (D32, NFR-SEC-008). The change set is built like this:

1. Scan the workspace without following links. Skip the agent's `.git`. Refuse any special file
   (device, FIFO, socket) and any other git repository inside the workspace. This comes before
   git runs: `git add` fails on a repository without a commit.
2. Compare the workspace against the **trusted baseline** in `baseline/`. ProjectFence runs git
   with:
   - its own git directory;
   - no system or global configuration;
   - hooks, fsmonitor, pagers, external diff and text conversion all disabled;
   - attributes from the workspace neutralized with `GIT_ATTR_SOURCE` set to the empty tree
     (verified on git 2.43, T0.6);
   - a temporary index file outside the workspace.

   Steps (T5.1; the spike used `add -A`, which one nested repository can break):
   - `read-tree HEAD`, then `update-index` with an explicit list: deleted paths first, then every
     file of the scan that git does not ignore;
   - every item of the scan must end up staged, ignored or refused, so nothing is dropped
     silently;
   - `write-tree` stores the result in the baseline's object store. The tree ID names the reviewed
     content: the summary, the diff and what apply writes all come from it, never again from the
     workspace.
3. Classify each change:
   - added, changed, deleted or renamed;
   - mode change;
   - binary, with its size;
   - symlink, with its target;
   - a host-code file (the session spec has the list);
   - a refused path: read-only, excluded, or the policy file;
   - a symlink pointing outside the project.
4. Produce a summary, a readable diff, and the exact new content that apply writes.

**While the session runs,** `status` (CLI_SPEC § 3.10) does not build a change set. `workspace/live.py` lists the
baseline with git (`ls-tree`, which never touches the workspace), walks the workspace by descriptor without following
links, and hashes the files itself. Items that change or vanish during the walk are expected. What it shows is never
used by review or apply.

New files that the workspace's `.gitignore` ignores are left out and named. Paths are checked
against the session's policy and the current one (session spec § 7). Renames are found for display
only; for apply, a rename is a deletion and an addition.

Review (FR-REV-*) only reads this result. It never changes the workspace.

## 8. Apply (change set → original)

All checks run before any write. A failed check means: refuse, name each file and the reason,
leave everything unchanged, and keep the workspace (FR-APP-010).

1. Path checks:
   - no read-only path (including submodule content, D38), no excluded path, no policy file
     (FR-APP-002);
   - every path stays inside the project root, and no parent folder is a symlink in the original,
     wherever it leads (FR-APP-009);
   - no symlink target outside the project, also when resolved through links that only the
     original has (FR-APP-012).
2. Freshness: each touched original file still matches its fingerprint, and each added path is
   still absent (FR-APP-003).
3. Every change fits the original (FR-APP-004). Freshness proves it for files that exist. A new
   path may replace a file or folder only if this change set removes everything there. There is
   no `git apply`: it converts content by the project's `.gitattributes`, so it can write
   something else than what was reviewed (ADR-0005, amended 2026-12-19).
4. Other original files that changed since the session started produce a warning only
   (FR-APP-005): the number and the first 20 names.
5. The user sees the summary and approves (FR-APP-001, D39). The new content comes from the same
   stored tree as the summary (§ 7), so what was approved is what is applied.
6. Steps 1 to 3 run again, right before writing, because the original may have changed while the
   prompt waited.
7. Back up every touched original file into `apply/`, and write the journal (FR-APP-006). A backup
   must have its fingerprint. The journal holds, for each path, what was there and what will be
   there, so a restore can tell "not written yet", "written" and "edited since" apart. Both are
   on disk before the state becomes `applying`, and that comes before the first write (T5.4).
8. Write the new content to the working tree, byte for byte: a temporary file in the same folder,
   then a rename, through folder descriptors that
   follow no link. Right before it changes, each path is looked at once more. Existing files keep their permissions, apart from a reviewed change to the
   executable bit. No commit, no staging (FR-APP-008).
9. If a write fails, restore from the backup and report it. On success, remove the journal, the
   backup and the workspace, and log the outcome (FR-APP-011). An automatic restore touches only
   what this apply had written; if someone edited such a file meanwhile, it stops and leaves it
   to `--restore`, which asks. The project lock is held from before step 1 to the end.

A crash between steps 7 and 9 leaves the journal behind. The next command warns about it, and
`apply <id> --restore` restores the backup (FR-APP-007, NFR-REL-003).

## 9. External programs

Implemented in T1.5: `system/run.py` and `system/git.py`.

- **`system.run()` is the only place that starts a program** (NFR-SEC-004).
  `tests/unit/test_no_shell.py` fails the build if any other module imports `subprocess` or
  `pty`, uses `os.system`, `os.popen`, `os.exec*`, `os.spawn*`, `posix_spawn*` or `fork`, or
  `asyncio.create_subprocess_*`, or passes `shell=` other than `False`.
  - It takes argument lists only. The program is a bare name found on `PATH`, or an absolute
    path; a relative path is refused.
  - A timeout is required on every call, except the interactive sandbox (T4.1).
  - Output is captured as bytes. stdin is empty unless input is given.
  - The environment starts from `PATH`, `LANG` and `LC_ALL` only. Everything else is passed
    explicitly; the caller's environment is never inherited.
  - The program runs in its own process group. The group is killed on a timeout or an
    interruption, and swept when the program ends (NFR-REL-005). A program that detaches into a
    new session escapes the sweep, which is why git's background gc is off.
  - A missing program, a non-zero exit (with `check`) or a crash (killed by a signal) is a
    `ProjectFenceError`. The program's output never goes into the message.
- **Git is always run hardened** (`system.git.git()`):
  - `GIT_CONFIG_NOSYSTEM`, `GIT_CONFIG_GLOBAL=/dev/null`, and `HOME` pointing nowhere;
  - hooks pointed at `/dev/null`, fsmonitor off, no pager;
  - `diff`, `log` and `show` always get `--no-ext-diff --no-textconv`. A setting cannot be unset
    with `-c`: `diff.external=` makes git try to run an empty command (found in T1.5);
  - automatic gc and maintenance off (`gc.auto=0`, `maintenance.auto=false`, NFR-REL-005);
  - no network (`protocol.allow=never`), and no signing (`commit.gpgSign`, `tag.gpgSign` off),
    so a repository's `gpg.program` never runs;
  - literal pathspecs (`GIT_LITERAL_PATHSPECS=1`), so `*`, `?` or `[` in a name never match
    other files.
- **Repository attributes.** For a workspace, `neutralize_attributes=True` sets
  `GIT_ATTR_SOURCE` to the empty tree. It is refused for `git apply`, which crashes on git 2.43
  when the variable is set (T0.6). ProjectFence does not use `git apply` (§ 8).
- **Git never runs inside a workspace without ProjectFence's own `--git-dir`.** The workspace's
  `.git` is never used (ADR-0004).
- **File names** reach git after `--` (`with_paths`) or NUL-separated (`nul_separated`), never
  inside a string.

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
| Cleanup | The main action finished, but removing something failed (exit 8). What is left is named |
| Interrupted | SIGINT, SIGTERM or SIGHUP during setup or apply |
| Internal | A bug. Exception types and code locations go to a private crash log (§ 4.1). Messages go nowhere, because they can hold workspace text or secrets |

**Cleanup failures** are always reported, never hidden. They are logged, and the session is
left in a state the next run can repair.

## 11. Lifecycle and cleanup

- When a resource is created, it is registered with a resource tracker: workspace folder,
  sandbox, gateway, lock, backup. On the way out, the tracker tears them down in reverse order.
- SIGINT, SIGTERM and SIGHUP start the same teardown (FR-SES-003). Only the first signal
  counts, and only while the command itself runs. During error handling, teardown and the
  report, a signal is only recorded, so a second Ctrl+C can never cut a teardown short. The first
  signal sets the exit code (128 + n), even if it arrives during teardown (T1.7). Inside a running session,
  the terminal's Ctrl+C goes to Claude Code (FR-SBX-009). A signal sent to ProjectFence itself
  ends the session.
- The workspace is **not** part of the session teardown. It stays until apply or discard (N1).
  The only exception is a session whose sandbox never started: its workspace holds no agent
  work, so it is removed. Once the sandbox has started, the workspace is always kept.
- After a SIGKILL, `sessions` recovery on the next command (except `check` and `status`) replaces the teardown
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
| [ADR-0010](../adr/0010-sandbox-runtime-rootless-podman.md) | Rootless Podman (§ 5) | Accepted |
| [ADR-0011](../adr/0011-gateway-wiring-and-claude-settings.md) | Unix-socket gateway, the built-in allowlist, Claude Code settings, default limits (§ 5, § 6) | Accepted |

## 14. Known limits

- Containers and namespaces share the host kernel. A kernel exploit inside the sandbox is out of
  scope (PRD § 6).
- The agent can read its own login inside the sandbox: only the credentials file is shared across
  projects (D57). Each project's Claude config, including its history, stays with that project.
  A credential proxy (F-16) could change this for API keys only (ADR-0013).
- The sandbox has only the tools in its image (D56). A project whose tools are missing needs a
  suitable `sandbox.image`.
- The agent sees no git history (D27).
- Tests that need excluded files cannot run (D21).
