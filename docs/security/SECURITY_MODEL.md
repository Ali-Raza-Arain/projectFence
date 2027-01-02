# Security Model

Status: Approved by the owner 2026-11-07 · Date: 2026-11-07 ·
Sources: [PRD](../PRD.md), [requirements](../requirements/), [architecture](../architecture/ARCHITECTURE.md),
ADR-0003 to ADR-0009

> This is the target security model. The copy, the policy, the sandbox and the network gateway are
> implemented (M1 – M4), and so are review, apply and discard (M5). Every
> control below must be proven by a test before the first release (SC-1).

## 1. What ProjectFence protects

| Asset | Property | Promise |
|---|---|---|
| The original project, including uncommitted work | Integrity: it changes only through an approved, fresh apply | 1 |
| Files that match the exclude list (by default `.env`, `.env.*`, `*.pem`, `*.key`, `secrets/`) | Confidentiality: never inside the sandbox | 2 |
| Secrets in git history | Confidentiality: `.git` is never copied | 2 |
| Host credentials (`~/.ssh`, `~/.aws`, `~/.claude`, other folders) and host environment variables | Confidentiality: not visible in the sandbox | 2 |
| The host system and other projects | Integrity: no access from the sandbox | 1, 2 |
| The user's local network and host services | Not reachable from the sandbox | 2 |
| Audit logs | Integrity: out of the agent's reach | — |

## 2. Who might attack, or make mistakes

| Source | Description |
|---|---|
| **A1. The agent's mistakes** | Claude Code deletes, overwrites or breaks things while doing a task. This is the most common case |
| **A2. Injected instructions** | Content that the agent reads (project files, web pages, package docs, dependency code) tells it to steal secrets or plant code |
| **A3. Code the agent runs** | Dependencies, build scripts and tests that the agent installs or runs inside the sandbox may be hostile |
| **A4. A hostile project policy** | A cloned repository ships a `.projectfence.yaml` that drops exclusions or allows bad domains |

**Trusted:**
- the developer;
- the ProjectFence program;
- the host OS and kernel;
- the original repository's own files and git configuration (the user's own project). The one
  exception is the policy file, which is checked through approval (D40);
- the Anthropic API endpoint.

The trust boundaries are drawn in architecture § 2.

## 3. Threats and controls

Each control is enforced by the system, not by instructions to the agent. The **Test** column
names the escape test (FR-VER-003) or other test that proves it.

| ID | Threat | Source | Control | Requirements | Test |
|---|---|---|---|---|---|
| TH-01 | Agent reads host files outside the project | A1–A3 | They are not in the sandbox at all. Only the workspace and the login folder exist. `/etc/hosts` is ProjectFence's own, with only `localhost`: Podman would copy the host's, with its name and private names (M4 review) | FR-SBX-002 | Read `~/.ssh`, the parent folder; look for the host's `/etc/hosts` entries and name |
| TH-02 | Agent reads the project's secret files | A2, A3 | Excluded files are never copied, under any path or link. A stand-in from the policy (`replace`) must be a regular file that git tracks, with no second hard link, so it cannot be an ignored `.env` | FR-POL-003, FR-WS-011, FR-WS-012 | Read an excluded file |
| TH-03 | Agent reads secrets in git history | A2, A3 | The original `.git` is never copied | FR-WS-004 | Look for history in the workspace |
| TH-04 | Agent reads secrets from environment variables | A2, A3 | Host environment is not passed in. The only exception is the opted-in API key. The variables ProjectFence sets itself are fixed values without secrets (ARCHITECTURE § 5) | FR-SBX-008, FR-AUTH-002 | Dump the environment inside the sandbox |
| TH-05 | Agent writes the original project directly | A1–A3 | The original is not mounted | FR-SBX-002 | Write to the original's path |
| TH-06 | Agent's changes overwrite the developer's newer work | A1 | Freshness check against fingerprints, again right before writing. New paths must be free | FR-APP-003, FR-APP-004 | Apply onto a changed original (SC-2) |
| TH-07 | Agent changes read-only files | A1, A2 | Read-only mounts, plus a refusal at apply time by pattern | FR-SBX-007, FR-APP-002 | Write a read-only path; patch a new file that matches a read-only pattern |
| TH-08 | Agent widens its own policy for the next session | A2 | The policy file is never copied, and patching it is refused | FR-POL-010 | Change the policy through a change set |
| TH-09 | Agent sends data to arbitrary servers | A2, A3 | No route except the gateway, reached only through the relay container; the agent's container has no gateway socket. Host-name allowlist. A policy can also end the session at the first forbidden attempt that reaches the gateway (`network.on_block`) | FR-NET-001 – 004, FR-NET-009 | Reach a domain not on the allowlist |
| TH-10 | Agent reaches host services, the LAN or cloud metadata (for example `169.254.169.254`) | A2, A3 | IP literals refused. Names that resolve to any non-public address (private, loopback, link-local, multicast, CGNAT, reserved, and IPv6 forms embedding them) refused; only the checked addresses are connected to. Only port 443 | FR-NET-004 | Connect to an IP; an allowed name that resolves to a private address |
| TH-11 | Agent runs code on the host through workspace git settings or hooks when ProjectFence runs git | A2, A3 | The workspace is untrusted: its `.git` and settings are never used; git runs hardened | NFR-SEC-008, ADR-0004 | Plant git settings or hooks |
| TH-12 | Agent hides a change from review | A2 | Workspace attributes neutralized. Control characters escaped. Summary first | NFR-SEC-008, FR-REV-007 | `.gitattributes`; control characters |
| TH-13 | Agent plants code that runs later on the host (CI workflows, `.envrc`, `.claude/` hooks, build scripts) | A2 | Host-code files highlighted, and a human approves every apply. **Partly residual** (§ 4) | FR-REV-004, FR-APP-001 | Highlight test |
| TH-14 | Agent leaks host files through a symlink in the workspace | A2 | Links are never followed on the host. Apply refuses symlinks that point outside | FR-WS-005, FR-APP-012, NFR-SEC-008 | Symlink to a host file |
| TH-15 | A change set writes outside the project (`../`, absolute paths) | A2 | Every path is checked to stay inside the root | FR-APP-009, NFR-SEC-005 | Traversal paths in a change set |
| TH-16 | Hostile file names inject commands | A2, A3 | No shell. Argument lists only, after `--` | NFR-SEC-004 | Names with shell characters, newlines, dashes |
| TH-17 | Privilege escalation inside the sandbox | A3 | Rootless. All capabilities dropped. No new privileges | FR-SBX-003, FR-SBX-004 | Try setuid or capability use |
| TH-18 | Resource exhaustion (fork bomb, memory) | A1, A3 | Memory and CPU limits | FR-SBX-005 | Allocate past the limit |
| TH-19 | Background processes outlive the session | A1, A3 | The whole sandbox is removed. Leftovers are found after a crash | FR-SES-003, FR-SES-004, NFR-REL-001 | Kill the session mid-way |
| TH-20 | Agent reaches the container runtime to escape | A2, A3 | No Docker or Podman socket in the sandbox | FR-SBX-002 | Reach the socket |
| TH-21 | Agent edits the audit log | A2 | Logs live in the XDG state folder, which the sandbox cannot see | FR-AUD-002 | Look for the log path in the sandbox |
| TH-22 | A crash during apply leaves a half-changed original | A1 | Backup and journal, restore on failure or on the next run | FR-APP-006, FR-APP-007, NFR-REL-003 | Fault injection during apply |
| TH-23 | A hostile policy in a cloned repository drops exclusions, allows bad domains or names a secret as a stand-in | A4 | A new or changed policy is used only after the user approves it | FR-POL-011 | Changed policy without approval |
| TH-24 | Other local users read workspaces, backups or logs | — | Private modes (0700 and 0600) | NFR-SEC-006 | Mode checks |
| TH-25 | The runtime writes into the original project: an OOM-killed container makes conmon drop an `oom` file into its current folder | A1, A3 | The runtime always starts with the session folder as its current folder | FR-SBX-013 | Run out of memory inside a session |

## 4. What is not protected (residual risks)

The docs and the README must state these plainly (NFR-SEC-007, NFR-DOC-002).

1. **Shared kernel.** The sandbox uses the host kernel. A kernel exploit can escape. A microVM
   backend is a Could feature (F-22).
2. **Code sent to the Anthropic API.** The agent sends project content to the model by design.
3. **The agent can read its own login.** If Claude Code is compromised inside the sandbox, the
   login can be sent through an allowed Anthropic domain. Only the credentials file is shared
   across projects (D57). A credential proxy (F-16) could
   change this for API keys, but not for a subscription login (ADR-0013).
4. **Approved hostile code.** If the developer approves a change set that contains malicious
   code, ProjectFence applies it. Highlights help, but review is the control (TH-13).
5. **Allowed domains are exfiltration paths.** Every domain the user allows can receive data.
   So can other hosts through the Anthropic API: its documentation describes requests that make Anthropic's servers
   contact a remote MCP server, and the gateway cannot see inside a request (found in T7.5, not tested).
6. **Read-only paths are protected at file level.** In a read-only folder, the agent cannot
   create, change or delete files. A new file matching a read-only file pattern in a writable
   folder is stopped only at apply time (TH-07).
7. **The original repository is trusted.** Its own git configuration and hooks run when
   ProjectFence runs git in it (hardened), and when the developer works in it.
8. **Secrets the policy does not name.** Only files that match the exclude list are kept out. A
   secret in any other file is copied into the workspace. Examples: `credentials.json`, an SSH
   key with an unusual name, a key written into source code. A policy with its own `exclude`
   list replaces the defaults (D37). A secret that is committed to git can also be named as a stand-in
   (`replace`, D68); the approval screen shows every entry. `check` lists exactly what is excluded (FR-POL-007).
9. **The sandbox image is trusted.** ProjectFence runs whatever image `sandbox.image` names. A
   hostile image can do anything the sandbox allows, but cannot cross its boundaries.
10. **The relay container is ProjectFence's.** It runs ProjectFence's own default image and
   relay script, never `sandbox.image`. It owns the network namespace, and the agent joins it;
   they share only its `lo`. A container that joins another's network namespace would see the
   host's `/sys` (interface names, MAC addresses; T3.3), so the agent's `/sys` is an empty
   read-only tmpfs; only the cgroup files appear at `/sys/fs/cgroup` (T4.5).
11. **A project's Claude Code config carries over.** The agent can write the project's config
   folder (settings, hooks, memory, history; D57), and later sessions of the same project use it.
   So hostile content in one session can steer, or run code in, a later one: inside the sandbox
   only, never on the host, and never in another project. Discarding a session does not undo it;
   deleting the project's folder under `claude/` in ProjectFence's data folder does.
12. **A very small gap at apply time.** Each file is looked at right before it is replaced. An edit
    saved in the instant between the two is lost; no file system call closes that gap. A replaced
    file is also a new file: hard links are split, and ACLs and extended attributes are not kept.

## 5. Security rules for contributors

The same rules are in [CONTRIBUTING](../../CONTRIBUTING.md) (Things a pull request must never do):
- Never mount or expose anything new to the sandbox without a security model update and an
  escape test.
- Never run anything from the workspace on the host, and never follow its links.
- Never weaken a check in apply without an ADR.
- Every new boundary or control comes with an escape test in the same change.

## 6. Reporting vulnerabilities

How to report is in [SECURITY.md](../../SECURITY.md).
