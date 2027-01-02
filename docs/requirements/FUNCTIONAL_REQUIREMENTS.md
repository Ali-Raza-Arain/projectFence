# Functional Requirements

Status: Approved by the owner 2026-11-07 · Date: 2026-11-07 ·
Sources: [PRD](../PRD.md)

> Implementation is in progress: [FEATURES](../FEATURES.md) says what exists. These are target requirements for the MVP.

**Keywords** follow RFC 2119:
- **MUST / MUST NOT:** required for the MVP.
- **SHOULD:** expected; leaving it out needs a written reason.
- **MAY:** optional.

**IDs** are stable. A retired ID is never reused. Tests name the IDs they cover, for example
`# Covers: FR-APP-003`.

Command names, flags, file formats and exact default values belong to the design specs. This
document says *what* must happen, not the syntax.

| Area | Prefix | Feature |
|---|---|---|
| Environment check | FR-ENV | F-01 |
| Policy | FR-POL | F-02, F-03 |
| Workspace and copy | FR-WS | F-04, F-05 |
| Sandbox | FR-SBX | F-06 |
| Claude login | FR-AUTH | F-07 |
| Network | FR-NET | F-08 |
| Session lifecycle | FR-SES | F-09 |
| Review | FR-REV | F-10 |
| Apply | FR-APP | F-11 |
| Discard | FR-DIS | F-12 |
| Audit log | FR-AUD | F-13 |
| Escape tests | FR-VER | F-14 |

## 1. Environment check (FR-ENV)

| ID | Level | Requirement | Source |
|---|---|---|---|
| FR-ENV-001 | MUST | The tool provides an environment check. It reports, for each prerequisite of the sandbox runtime, whether that prerequisite is met | K16, US-10 |
| FR-ENV-002 | MUST | Each unmet prerequisite comes with a fix the user can apply | K16 |
| FR-ENV-003 | MUST NOT | The environment check does not change anything on the system | UX "nothing silent" |
| FR-ENV-004 | MUST | The check reports the OS and its version, and warns that anything other than Ubuntu 24.04 is untested | D10 |
| FR-ENV-005 | MUST | Starting a session runs the same checks first. If a prerequisite is missing, the session does not start and the same message is shown | K16 |
| FR-ENV-006 | MUST | The check reports the AppArmor label of its own process. It warns when that is not `unconfined` (for example, an IDE's snap profile), because sandbox behavior can differ from a normal terminal | D60, T0.3 |

## 2. Policy (FR-POL)

| ID | Level | Requirement | Source |
|---|---|---|---|
| FR-POL-001 | MUST | On request, the tool creates a policy file in the project root. The file contains the default exclusions (FR-POL-003) and an allowlist that holds only the Anthropic API | K2, K3, F-A |
| FR-POL-002 | MUST NOT | Creating a policy file never overwrites an existing one | N1 |
| FR-POL-003 | MUST | Default exclusions are `.env`, `.env.*`, `*.pem`, `*.key`, and any `secrets/` folder anywhere in the project. When no policy file exists, these defaults apply | K2 |
| FR-POL-004 | MUST | The policy has four lists: **exclude**, **read-only**, **include** (gitignored files to copy) and **allowed domains**. It may also set sandbox limits (FR-SBX-006), and name for an excluded path the file that stands in for it (`replace`, D68). It has no writable list. The syntax is in the policy spec | K3, D26 |
| FR-POL-005 | MUST | An invalid policy stops the session from starting. Invalid means unknown keys, wrong types, bad patterns, or a stand-in that is not a regular file tracked by git in the project (D68). Each problem is named with its location in the file | K3 |
| FR-POL-006 | MUST | The user can check the policy without starting a session. The check runs the same validation as FR-POL-005 | D28, US-15 |
| FR-POL-007 | SHOULD | The policy check shows which files each list matches, including every file that will be excluded | US-02, US-15 |
| FR-POL-008 | MUST | Exclude beats read-only. Include only adds gitignored files to the copy and never overrides exclude. Every path that is neither excluded nor read-only is writable | K3, D18, D26 |
| FR-POL-009 | MUST | Patterns are matched against paths relative to the project root, after `.` and `..` are resolved. No pattern can select a path outside the project root | K3 |
| FR-POL-010 | MUST | The policy file itself is treated as excluded. It is never copied into the workspace, and a change set that touches it is refused. *Reason: otherwise the agent could widen its own limits for the next session* | N1, N2 (derived) |
| FR-POL-011 | MUST | Before a session uses a policy file that is new, or changed since the user last approved it for this project, the tool shows what it allows beyond the defaults (allowed domains, default exclusions it drops, include patterns, replaced files with their stand-ins, and the sandbox image if it sets one) and asks for approval. The approval is stored outside the project with the file's hash. Without a terminal, the session does not start. Using the defaults (no file) needs no approval | D40 |

## 3. Workspace and copy (FR-WS)

| ID | Level | Requirement | Source |
|---|---|---|---|
| FR-WS-001 | MUST | The project must be a git repository. Its top-level folder is the project root. Otherwise the session does not start, and the message says why | K1, D19 |
| FR-WS-002 | MUST | Each session's workspace is created in the user's XDG data folder (`$XDG_DATA_HOME`, by default `~/.local/share`). It is never in `/tmp` and never inside the original project. ProjectFence never picks `/tmp` or a temporary folder itself; an `XDG_DATA_HOME` the user sets is respected (owner decision 2026-12-04, T2.7) | D20 |
| FR-WS-003 | MUST | The copy contains tracked files, and untracked files that git does not ignore, minus excluded paths. Gitignored files are copied only if they match the include list and are not excluded | K1, D19, D26 |
| FR-WS-004 | MUST NOT | The original `.git` folder is never copied | D27 |
| FR-WS-005 | MUST NOT | The copy never creates a symbolic or hard link whose target is outside the workspace. A symlink whose target is outside the project is not copied; it is reported (FR-WS-010) | K3, K13 |
| FR-WS-006 | MUST | File contents and the executable bit are preserved | K10 |
| FR-WS-007 | MUST | After the copy, the workspace gets a new git repository with one baseline commit that holds the copied state | K1 |
| FR-WS-008 | MUST | When copying, the tool records a fingerprint (content hash) of every original file it copies. FR-APP-003 uses these fingerprints | D17 |
| FR-WS-009 | MUST | Before copying, the tool warns if the original has uncommitted changes, and says that the copy includes them as they are | K13, US-11 |
| FR-WS-010 | MUST | Before copying, the tool detects and reports submodules, symlinks that point outside the project, and Git LFS files. It also says how each one is handled; the handling is defined in the session spec | K13, US-11 |
| FR-WS-011 | MUST NOT | Excluded files never appear in the workspace under any path, including through links. The one exception is a file that the policy names as a stand-in (FR-WS-012) | N2 |
| FR-WS-012 | MUST | For each `replace` entry of the policy, the workspace holds the content of the stand-in at the excluded path, whether or not the original has a file there. It is read-only in the sandbox, part of the baseline, and never applied. The excluded file itself is never opened. A stand-in that is not a regular file tracked by git in the project, or that has a second hard link, stops the session | D68, D69 |

## 4. Sandbox (FR-SBX)

| ID | Level | Requirement | Source |
|---|---|---|---|
| FR-SBX-001 | MUST | Claude Code runs inside the sandbox, with the workspace as its working folder | K5, US-01 |
| FR-SBX-002 | MUST | The sandbox can see the workspace, the ProjectFence login folder (FR-AUTH-001), and the runtime files the sandbox needs (read-only). It cannot see any other host path. In particular it cannot see the host home folder, `~/.ssh`, `~/.claude`, the original project, the Docker or Podman socket, or the SSH agent socket | K5, N2 |
| FR-SBX-003 | MUST NOT | Starting or running the sandbox never needs root or sudo | N3 |
| FR-SBX-004 | MUST | Processes in the sandbox have all capabilities dropped and cannot gain privileges | K5 |
| FR-SBX-005 | MUST | Each session has memory, CPU and process limits. Defaults: 4 GiB of memory with no swap, 2 CPUs, 1024 processes | K5, D58 |
| FR-SBX-006 | SHOULD | The user can change the memory, CPU and process limits in the policy | K5 |
| FR-SBX-007 | MUST | Read-only paths are read-only inside the sandbox | K4, US-03 |
| FR-SBX-008 | MUST NOT | Host environment variables are not passed into the sandbox. The only exceptions are variables the tool sets on purpose, such as the API key when the user chose that login | N2 |
| FR-SBX-009 | MUST | The terminal is passed through, so the developer works with Claude Code interactively. Keystrokes, including Ctrl+C, go to Claude Code while it runs. The session ends when Claude Code exits. However it ends, the terminal is usable afterwards | K5 |
| FR-SBX-010 | MUST | Claude Code inside the sandbox runs from a copy that `update` pins in ProjectFence's data folder. It changes only when the user runs `update` | N4, D60 |
| FR-SBX-011 | SHOULD | Each session shows which Claude Code version runs in the sandbox | UX "honest" |
| FR-SBX-012 | MUST | Every session sets `CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC=1`, `DISABLE_AUTOUPDATER=1` and `CLAUDE_CODE_DISABLE_OFFICIAL_MARKETPLACE_AUTOINSTALL=1` (no updater download, no telemetry, no request to `github.com` for the plugin marketplace at startup) | D60, D72, T0.4 |
| FR-SBX-013 | MUST | The runtime is always started with the session folder as its current folder, never the project | D60, TH-25 |
| FR-SBX-014 | MUST | The sandbox image is the policy's `sandbox.image`. The default is a local image that `update` builds from `ubuntu:24.04`, with git and Python 3. No image is downloaded except during `update` | D56 |

## 5. Claude login (FR-AUTH)

| ID | Level | Requirement | Source |
|---|---|---|---|
| FR-AUTH-001 | MUST | A subscription login is done inside the sandbox. The credentials are kept in one private file in ProjectFence's auth folder, outside every project, and later sessions reuse it | K7, D11, US-05 |
| FR-AUTH-002 | MUST | The user can use an API key instead. The host's `ANTHROPIC_API_KEY` enters the sandbox, as an environment variable, only when the user asks for it when starting the session. ProjectFence never stores the key | K7, D11, D34 |
| FR-AUTH-003 | MUST NOT | ProjectFence never reads, copies or mounts the host's `~/.claude` | N2 |
| FR-AUTH-004 | MUST | The login folder is readable only by the user | N2 |
| FR-AUTH-005 | SHOULD | The user can delete the stored login | N2 (derived) |
| FR-AUTH-006 | MUST | Each project has its own Claude Code config folder. A session sees only its own project's folder, plus the shared credentials file: never another project's history or settings | D57, R-13 |

## 6. Network (FR-NET)

| ID | Level | Requirement | Source |
|---|---|---|---|
| FR-NET-001 | MUST | Outbound network from the sandbox is denied by default | K8 |
| FR-NET-002 | MUST | Connections to `api.anthropic.com` and `platform.claude.com` (login and token refresh) are allowed | K8, D12, ADR-0011 |
| FR-NET-003 | MUST | Connections to the domains in the policy's allowlist are allowed | K8, D12 |
| FR-NET-004 | MUST | Every other connection is blocked. This includes direct connections to IP addresses, to the host and to the local network, names that resolve to any address that is not public, and every port but 443 (owner decisions 2026-12-07, T3.1) | K8, US-04 |
| FR-NET-005 | MUST | Each allowed and each blocked attempt is logged with the time, the destination and the decision | K8, K14 |
| FR-NET-006 | MUST | A blocked attempt does not end the session, unless the policy asks for it (FR-NET-009) | Brief § 7 (MVP drops and logs) |
| FR-NET-007 | SHOULD | When the session ends, the tool says how many attempts were blocked and where the log is | UX "nothing silent" |
| FR-NET-008 | MUST | If the network control cannot be set up, the session does not start | N2 (fail closed) |
| FR-NET-009 | MUST | If the policy sets `network.on_block: "end"`, the first attempt to reach something that is not allowed ends the session: the sandbox is removed, the workspace is kept, the host is named and the exit code says it was refused. Technical failures (an allowed name that does not resolve, too many connections, a request that never arrives) and the hosts Claude Code itself tries (`mcp-proxy.anthropic.com`, `downloads.claude.ai`) do not end it; they are still blocked and logged | D70 |

## 7. Session lifecycle (FR-SES)

| ID | Level | Requirement | Source |
|---|---|---|---|
| FR-SES-001 | MUST | One command starts a session in the current project | US-01 |
| FR-SES-002 | MUST | Each session gets a unique ID, shown when the session starts | K10–K12 |
| FR-SES-003 | MUST | When the session ends, the sandbox and every process in it are removed. A session ends when Claude Code exits, when an error occurs, or when ProjectFence receives SIGINT, SIGTERM or SIGHUP (for example, the terminal was closed) | K9, US-09 |
| FR-SES-004 | MUST | If ProjectFence was killed without cleaning up, the next ProjectFence command (any command except `check` and `status`) finds the leftover sandbox and removes it. The workspace is kept | K9, N1 |
| FR-SES-005 | MUST | After the session ends, the workspace is kept until it is applied or discarded | K9, N1 |
| FR-SES-006 | MUST | The user can list the kept sessions of the current project. The list shows the ID, start time, state and number of changed files | D28, US-14 |
| FR-SES-007 | MUST | A new session is refused while another session's sandbox for the same project is still running | Brief § 7 (parallel sessions later) |
| FR-SES-008 | SHOULD | When the session ends, the tool shows the session ID and the next steps: review, apply or discard | UX "nothing silent" |
| FR-SES-009 | MUST | While a session runs, the user can see from another terminal which files it has added, changed and deleted so far, and which hosts were blocked. This only reads: it changes neither the session, the workspace nor the project, and never keeps `run` from working | D71, D73, S2 |

## 8. Review (FR-REV)

| ID | Level | Requirement | Source |
|---|---|---|---|
| FR-REV-001 | MUST | Review shows every change since the baseline: added, changed, deleted and renamed files, and changes to the executable bit. This includes commits the agent made and uncommitted changes in the workspace. New files that git ignores are named as left out, and are never applied | K10, US-06 |
| FR-REV-002 | MUST | Binary files are listed as binary, with their size. Their content is not printed | K10 |
| FR-REV-003 | MUST NOT | Review does not change the workspace or the original | N1 |
| FR-REV-004 | MUST | Before the full diff, review highlights changes to files that can later run code on the host, or that steer future agent sessions. Examples: `.claude/`, `.mcp.json`, `CLAUDE.md`, `.github/workflows/`, `.vscode/`, `.devcontainer/`, git hook managers. The full default list is in the session spec | D28, US-16 |
| FR-REV-005 | MUST | Review warns, before the user approves, when apply will refuse the change set: it touches a read-only path (including submodule content), an excluded path or the policy file, or it adds a symlink that points outside the project | FR-APP-002, FR-APP-012 |
| FR-REV-006 | SHOULD | A summary comes first (files changed, lines added and removed), then the full diff in a pager | UX "simple" |
| FR-REV-007 | MUST | Review escapes terminal control characters in file names and contents, so workspace content cannot hide, fake or reorder lines on the user's terminal | D32 |

## 9. Apply (FR-APP)

| ID | Level | Requirement | Source |
|---|---|---|---|
| FR-APP-001 | MUST | Apply happens only after the user explicitly approves that session's change set | K11, N1, US-07 |
| FR-APP-002 | MUST | Apply refuses a change set that touches a read-only path (including submodule content), an excluded path or the policy file. The policy the session started with and the current one both count | K4, FR-POL-010, D38 |
| FR-APP-003 | MUST | Apply refuses if any original file that the change set touches differs from its fingerprint at session start. For a file the change set adds, apply refuses if that path now exists in the original. The check runs again right before writing, after the user approves | D17, SC-2 |
| FR-APP-004 | MUST | Apply refuses if a change does not fit the original: something is in the way of a new file, or a folder on its path is a file or a symlink. What apply writes is exactly the reviewed content | D17, ADR-0005 |
| FR-APP-005 | MUST | If other original files (ones the change set does not touch) changed since the session started, apply warns and continues | D17 |
| FR-APP-006 | MUST | Before writing, apply backs up every original file the change set touches. If any write fails, every touched file is restored from the backup and the user is told | D28 |
| FR-APP-007 | MUST | If ProjectFence stops during an apply, the next command detects the unfinished apply and tells the user how to restore the backup (`apply <id> --restore`). Nothing is restored without the user asking. `run` refuses to start in that project until the backup is restored | D28, N1 |
| FR-APP-008 | MUST NOT | Apply does not create commits in the original. The developer reviews and commits in their own git | PRD F-C |
| FR-APP-009 | MUST NOT | Apply never writes outside the original project root, whatever paths the change set contains | N1 |
| FR-APP-010 | MUST | A refusal names each file and the reason. The original stays unchanged and the workspace is kept | PRD F-D |
| FR-APP-011 | MUST | After a successful apply, the workspace and the backup are removed, and the outcome is logged | D25 |
| FR-APP-012 | MUST | Apply refuses a change set that adds or changes a symlink whose target resolves outside the project root | D32 |

## 10. Discard (FR-DIS)

| ID | Level | Requirement | Source |
|---|---|---|---|
| FR-DIS-001 | MUST | Discard asks for confirmation, then deletes that session's workspace | K12, N1, US-08 |
| FR-DIS-002 | MUST | Discard deletes only what ProjectFence created for that session | N1 |
| FR-DIS-003 | MUST | The discard is logged | K14 |

## 11. Audit log (FR-AUD)

| ID | Level | Requirement | Source |
|---|---|---|---|
| FR-AUD-001 | MUST | Each session has a local log. It records start and end (and how the session ended), warnings, policy findings, network allows and blocks, and the outcome of review, apply or discard with a patch summary (files and line counts) | K14, US-12 |
| FR-AUD-002 | MUST | Logs are kept in the user's XDG state folder (`$XDG_STATE_HOME`, by default `~/.local/state`). They are outside the original project and out of the sandbox's reach | K14, N1 |
| FR-AUD-003 | MUST NOT | Logs never contain secret values: no contents of excluded files, no API keys, no login tokens | N2 |
| FR-AUD-004 | MUST | Logs remain after the workspace is removed by apply or discard | K14 |
| FR-AUD-005 | SHOULD | Logs are machine-readable, one event per line. The format is in the session spec | S1 |

## 12. Escape tests (FR-VER)

| ID | Level | Requirement | Source |
|---|---|---|---|
| FR-VER-001 | MUST | ProjectFence ships an escape test suite. The suite tries to break each boundary in the security model, against the real sandbox | K15, G5 |
| FR-VER-002 | MUST | A user can run the suite on their own machine without root, and see pass or fail for each boundary | US-13 |
| FR-VER-003 | MUST | The suite includes at least these attempts:<br>• read `~/.ssh`<br>• read the parent folder<br>• read an excluded file<br>• write a read-only path<br>• follow a symlink or hardlink outside<br>• reach the Docker or Podman socket<br>• reach a domain not on the allowlist<br>• connect to an IP address directly<br>• change the policy file through a change set<br>• apply onto a changed original<br>• kill the session mid-way, then check that nothing is left running and the original is unchanged<br>• plant git settings or hooks in the workspace that would run code on the host<br>• hide a change from review with `.gitattributes`<br>• add a symlink in the workspace that points to a host file, and check its contents never reach the review or the original<br>• hide or fake lines in review with terminal control characters<br>• start a session with a changed policy file that drops the default exclusions, and check it is not used without approval<br>• run out of memory inside a session, and check that nothing appears in the original | K15, SC-1, SC-2, D32, D40 |
