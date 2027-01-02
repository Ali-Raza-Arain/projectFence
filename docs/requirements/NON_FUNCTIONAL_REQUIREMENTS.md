# Non-Functional Requirements

Status: Approved by the owner 2026-11-07 · Date: 2026-11-07 ·
Sources: [PRD](../PRD.md)

> Implementation is in progress: [FEATURES](../FEATURES.md) says what exists. These are target requirements for the MVP.

**Keywords:** MUST / SHOULD / MAY as in RFC 2119.

**IDs:** `NFR-<QUALITY>-NNN`. They are stable and never reused.

Every requirement has a way to check it. A target marked **TBD** is set once the spike has
measured it, and is never guessed. A **provisional** target is the owner's goal for the spike to
test; the spike confirms or adjusts it.

## 1. Security (NFR-SEC)

| ID | Level | Requirement | How it is checked | Source |
|---|---|---|---|---|
| NFR-SEC-001 | MUST | No operation needs root or sudo | The full test suite and the escape suite pass as a normal user | N3 |
| NFR-SEC-002 | MUST | ProjectFence itself opens no network connections: no telemetry, no usage data, no update checks. The only outbound traffic is the agent's, through the allowlist. The one exception is updating Claude Code in the sandbox, which happens only when the user runs the update command (FR-SBX-010) | A sandbox test (🧪) records connections opened by ProjectFence outside the sandbox. Expected: none, other than what the proxy forwards for the agent | N4 |
| NFR-SEC-003 | MUST | Fail closed. If any boundary cannot be set up (file isolation, read-only paths, network control, limits), the session does not start | One test per setup step forces that step to fail and checks that no sandbox starts | N1, N2 |
| NFR-SEC-004 | MUST | Names and paths that come from the project, the workspace or the policy are never interpreted by a shell. *Reason: the agent controls the file names in the workspace* | Tests with file names that contain shell characters, spaces, newlines and leading dashes | Threat: hostile file names |
| NFR-SEC-005 | MUST | Every path from the workspace or a change set is untrusted. It is checked to stay inside its root before ProjectFence reads or writes it on the host | Tests with `../`, absolute paths and symlinks in a change set | N1 |
| NFR-SEC-006 | MUST | Files and folders that ProjectFence creates are readable only by the user: workspaces, backups, logs and the login folder | Tests check the permission bits | N2 |
| NFR-SEC-007 | MUST | The security model lists everything that is not protected (SECURITY_MODEL § 4), and the README repeats every item | Document review before release | PRD § 12 "honest" |
| NFR-SEC-008 | MUST | The workspace is untrusted input:<br>• ProjectFence never uses configuration from it: its `.git` folder, git settings, hooks, `.gitattributes` or filters.<br>• Links in it are never followed.<br>• Only regular files, folders and symlinks (read as links) are read; any other file type is refused.<br>• The change set is built from file contents against a baseline that ProjectFence keeps outside the sandbox | Escape tests in FR-VER-003 (planted git settings, `.gitattributes`, symlink to a host file) | D32 |

## 2. Reliability (NFR-REL)

| ID | Level | Requirement | How it is checked | Source |
|---|---|---|---|---|
| NFR-REL-001 | MUST | No sandbox process remains after a session ends, however it ends: Claude Code exits, an error, SIGINT, SIGTERM or SIGHUP | One test per way of ending | K9 |
| NFR-REL-002 | MUST | Killing ProjectFence with SIGKILL at any stage never changes the original project, unless the kill happens during an apply (NFR-REL-003). The next start detects and cleans the leftovers | Kill tests at each stage | N1 |
| NFR-REL-003 | MUST | An apply either fully succeeds, or leaves the original exactly as it was. This also holds after a crash, using the backup (FR-APP-006, FR-APP-007) | Fault-injection tests: a write fails, or the process is killed during an apply | D28, N1 |
| NFR-REL-004 | MUST | Cleanup removes only what ProjectFence created | Tests with unrelated files and containers next to ProjectFence's own | N1 |
| NFR-REL-005 | MUST | No external program that ProjectFence starts keeps running after the command ends. In particular, git runs with `gc.auto=0` and `maintenance.auto=false` | A test lists processes after each command | D60, T0.6 |

## 3. Performance (NFR-PERF)

| ID | Level | Requirement | How it is checked | Source |
|---|---|---|---|---|
| NFR-PERF-001 | MUST | The time from starting a session to Claude Code being ready (not counting Claude Code's own start) is under 10 s for a repository of up to 5,000 files, and under 30 s at 50,000 files | Measured on Ubuntu 24.04 with generated repositories. Spike: 1.6 s and 12.0 s, plus about 0.2 s for the container (T0.6, T0.2) | D51, D59 |
| NFR-PERF-002 | SHOULD | Building the change set takes under 5 s at 50,000 files | Same as above. Spike: 1.3 s (T0.6) | D59 |

## 4. Usability (NFR-USE)

| ID | Level | Requirement | How it is checked | Source |
|---|---|---|---|---|
| NFR-USE-001 | MUST | Every error and refusal says what happened and what the user can do next | Tests check that both parts are present | PRD § 12 "nothing silent" |
| NFR-USE-002 | MUST | A first session works with the default policy, without editing it | Integration test on a fresh sample project | PRD § 12 "safe by default", D6 |
| NFR-USE-003 | SHOULD | Normal output fits an 80-column terminal without wrapping, except file paths and diffs | Golden-output tests | PRD § 12 "simple" |

## 5. Compatibility (NFR-COMP)

| ID | Level | Requirement | How it is checked | Source |
|---|---|---|---|---|
| NFR-COMP-001 | MUST | The supported platform is Ubuntu 24.04 on x86_64. Everything else is untested and is reported as untested (FR-ENV-004) | Release checklist on a clean Ubuntu 24.04 x86_64 machine | D10 |
| NFR-COMP-002 | MUST | Each release records the Claude Code version it was tested with | Release checklist | FR-SBX-010 |

## 6. Maintainability (NFR-MNT)

| ID | Level | Requirement | How it is checked | Source |
|---|---|---|---|---|
| NFR-MNT-001 | MUST | Every MUST requirement has at least one test that names its ID, or an entry in the exception table of TESTING_STRATEGY § 5 with a release checklist step that proves it | `make trace` in CI fails on any other MUST requirement without a test | Method: traceability |
| NFR-MNT-002 | MUST | Unit tests run without root, without network and without the container runtime. Sandbox and escape tests are marked as such, and are the only tests that need the runtime (TESTING_STRATEGY § 2) | CI runs the unit tests on a plain hosted runner | NFR-SEC-001 |
| NFR-MNT-003 | SHOULD | Runtime dependencies are few. Each one is justified in the coding standards | Dependency table review | PRD § 12 "simple" |

## 7. Documentation (NFR-DOC)

| ID | Level | Requirement | How it is checked | Source |
|---|---|---|---|---|
| NFR-DOC-001 | MUST | The README and the docs describe only implemented behavior. Planned work is marked as planned | Release checklist | PRD § 14 |
| NFR-DOC-002 | MUST | Known limits are documented:<br>• tests that need the real content of excluded files cannot run; a stand-in can be named (D21, D68)<br>• no git history in the sandbox (D27)<br>• the shared kernel<br>• untested platforms | Release checklist | D21, D27, NFR-SEC-007 |
