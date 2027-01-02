# ProjectFence: Product Requirements Document

Status: Approved by the owner 2026-11-07 · Date: 2026-11-07 ·
Source: the idea brief (approved 2026-11-07)

> **Implementation is in progress;** [FEATURES](FEATURES.md) says what exists. This document is the target for the MVP.
> References such as `K4`, `D17` and `N1` point to the idea brief.

## 1. Summary

ProjectFence is a local command-line tool for Linux. It runs Claude Code on a protected copy of a
project:

- Files that match the exclude list are never copied into the sandbox. Common secret files are
  excluded by default.
- The agent runs without root, cannot see the host's home folder or credentials, and can reach
  only the Anthropic API and the domains the developer lists.
- When the session ends, the developer reviews every change as one patch.
- The patch reaches the real project only after approval, and only if the files it touches have
  not changed in the meantime.

**Promises** (D6):
1. The original project changes only through an approved apply.
2. Secrets never enter the sandbox: excluded files, git history, host credentials and the host
   environment.

What this does not cover is listed in the security model, § 4.

## 2. Problem

- Developers give Claude Code broad access to their machine and their project.
- A mistake, or an instruction planted in a file the agent reads, can:
  - damage the project or uncommitted work;
  - read secrets (`.env` files, private keys, `~/.ssh`, cloud credentials);
  - send code or data to unknown servers;
  - change files outside the project.
- Telling the agent "don't" in a prompt does not protect anything. The operating system has to
  enforce the limits.
- Several tools already isolate coding agents from the host (§ 13). This PRD does not claim that
  ProjectFence's combination is unique. The MVP's first test is whether the owner uses it every
  day on their own projects (D5).

## 3. Users and personas

| ID | Persona | In MVP |
|---|---|---|
| P1 | **Solo Linux developer.** Uses Claude Code daily on Ubuntu 24.04, on private repositories that hold `.env` files, credentials and uncommitted work. Wants Claude to work freely inside the project, without risking the project, the secrets or the machine | Yes |
| P2 | **Open-source maintainer.** Accepts AI-written changes and needs every change reviewed before it lands | Later |
| P3 | **Small team.** Wants one shared policy for every developer | Later |

## 4. User stories (P1)

| ID | Story |
|---|---|
| US-01 | As a developer, I start a Claude Code session on my project with one command. Claude works on a copy, so my original project cannot be damaged |
| US-02 | As a developer, I list secret files in a policy, and they are never copied into the sandbox. Common secret files are excluded by default |
| US-03 | As a developer, I mark files as read-only. Claude can read them, but no change to them can reach my project |
| US-04 | As a developer, I know Claude can reach only the Anthropic API and the domains I list. Every blocked attempt is logged |
| US-05 | As a developer, I log in to Claude inside the sandbox with my subscription or an API key. My host's `~/.claude` is never exposed |
| US-06 | As a developer, after a session I review every change: added, changed, deleted and binary files, and the commits Claude made |
| US-07 | As a developer, I apply the changes only after I approve them. The tool refuses if a file the patch touches changed in my project during the session |
| US-08 | As a developer, I discard a session I don't want, and its workspace is deleted |
| US-09 | As a developer, if a session crashes or I press Ctrl+C, the sandbox is gone and Claude's work is still there for me to review |
| US-10 | As a developer, before my first session I can check whether my machine can run the sandbox, and I get told how to fix it if not |
| US-11 | As a developer, I am warned at the start when my project has uncommitted changes, submodules, symlinks pointing outside, or Git LFS |
| US-12 | As a developer, I can read a log of each session: its events, network allows and blocks, policy findings and a patch summary |
| US-13 | As a developer deciding whether to trust ProjectFence, I can run its escape tests and see every boundary hold |
| US-14 | As a developer, I can list my kept sessions, so I can find the one to review, apply or discard (D28) |
| US-15 | As a developer, I can check my policy file for mistakes without starting a session (D28) |
| US-16 | As a developer, when I review changes, I see right away if Claude changed a file that can later run code on my machine, such as `.claude/` settings or CI workflows (D28) |

## 5. Goals

- **G1:** Claude Code can do any coding task inside the sandbox, without unrestricted access to
  the machine or the original project.
- **G2:** Excluded files and host credentials are unreachable from the sandbox.
- **G3:** The only outbound traffic goes to the Anthropic API and to domains the user lists.
- **G4:** Changes reach the original project only after review and approval. They are refused if
  a file they touch changed during the session.
- **G5:** Every boundary has an escape test that proves it holds, and the threat model says plainly
  what is not protected.

## 6. Non-goals (MVP)

- A general-purpose sandbox or container platform.
- A GUI, an IDE extension, cloud execution or a hosted service.
- Agents other than Claude Code.
- Parallel agents or team management.
- Platforms other than Ubuntu 24.04. Untested means unsupported.
- A custom container runtime, filesystem sandbox or kernel security mechanism. ProjectFence uses
  existing OS primitives.
- Protection against kernel exploits beyond what the chosen runtime gives. Containers share the
  host kernel.
- Blocking individual commands or file writes while the agent works.
- Controlling what the agent sends to the Anthropic API. Sending code to the model is how the agent
  works.
- Giving the agent the project's git history. Old commits may hold secrets, so the original `.git`
  is never copied (D27).

## 7. Scope

| Area | MVP | Later |
|---|---|---|
| Workspace | Copy tracked and non-ignored files, leaving out excluded paths. Keep the workspace in the user's XDG data folder with its own git baseline (K1, D19, D20) | Several sessions on one project at once |
| Policy | Exclude and read-only paths, an include list for gitignored files, and a network allowlist. Exclude beats read-only; every other path is writable. Paths are resolved, and links cannot reach outside the workspace. The policy can be checked without starting a session (K2, K3, D18, D26, D28) | Profiles reused across projects |
| Read-only | The agent can see read-only files. A patch that changes them is refused (K4) | — |
| Sandbox | Rootless Podman (ADR-0010). No host home, `~/.ssh`, `~/.claude`, Docker socket or SSH agent. Capabilities dropped. Memory, CPU and process limits. The image is the user's choice, with a default built by `update` (K5, K6, D56) | MicroVM backend |
| Login | Subscription login or API key. Credentials kept in a separate ProjectFence file; each project has its own Claude config (K7, D57) | Credential proxy for API keys |
| Network | Denied by default. The Anthropic API is allowed, plus the domains the user lists. No direct-IP bypass. Allows and blocks are logged (K8) | Packet-level TLS host checks. Option to end the session on a block |
| Session | Sandbox and processes removed on exit, error or Ctrl+C. The workspace is kept until the user applies or discards it. Kept sessions can be listed (K9, D28) | Live status view |
| Review and apply | Show the full change set, with changes to files that can later run code on the host highlighted. Apply only on approval. Refuse stale patches. Back up touched files before applying and restore them if the apply fails. Discard on request (K10–K12, D17, D28) | — |
| Warnings | Uncommitted changes, submodules, symlinks pointing outside, Git LFS (K13) | — |
| Audit | A local log: session events, network allows and blocks, policy findings, patch summary (K14) | Every file read and every command |
| Diagnostics | Environment check with fixes (K16) | — |
| Verification | Escape test suite (K15) | — |
| Agents | Claude Code only | Codex, Gemini CLI, OpenCode, others |
| Platform | Ubuntu 24.04 | Other distributions, Ubuntu 22.04 |
| Excluded files in tests | The limit is documented (D21) | Dummy replacements such as `.env` built from `.env.example` |

Command names and flags are designed in the CLI spec (D4). This document names actions, not
commands.

## 8. Key user flows

### F-A. First-time setup
1. Install ProjectFence.
2. Run the environment check. Each problem comes with a fix.
3. Create a policy file in the project. It starts with safe defaults: common secret patterns
   excluded, network limited to the Anthropic API.
4. Optionally add read-only paths, extra exclusions, gitignored files to include, and allowed
   domains.
5. Check the policy for mistakes without starting a session.

### F-B. A session
1. The developer starts a session in the project.
2. ProjectFence checks the policy and warns about uncommitted changes, submodules, symlinks
   pointing outside, or Git LFS.
3. It copies the allowed files into a new workspace and records a git baseline.
4. It starts Claude Code in the sandbox. On first use, the developer logs in inside the sandbox;
   the login is kept in ProjectFence's own folder.
5. The developer works with Claude. Network outside the allowlist is blocked and logged.
6. The session ends (exit, Ctrl+C or crash). The sandbox and its processes are removed. The
   workspace stays.

### F-C. Review and apply
1. The developer opens the session's change set and reads it.
2. The developer starts the apply. ProjectFence checks that:
   - no file the change set touches changed in the original since the session started;
   - nothing is in the way of a new file;
   - no read-only path is changed.
3. ProjectFence shows the summary, and the developer approves.
4. ProjectFence repeats the freshness check right before writing, backs up the touched files and
   writes the changes.
5. The developer reviews the result in their own git.
6. The session's workspace is removed (D25).

### F-D. Refused apply
1. A check in F-C step 2 or 4 fails.
2. ProjectFence refuses. It names the files and the reason. The original project is not touched
   and the workspace is kept.
3. The developer either discards the session or starts a new one.

### F-E. Discard
1. The developer asks to discard a session.
2. ProjectFence asks for confirmation (N1), then deletes the workspace.

## 9. MVP definition

The MVP is complete when:
- every KEEP item K1–K19 in the brief is built, documented and tested; and
- the success criteria in § 10 are met.

Milestones and versions are in the roadmap.

## 10. Success criteria

| ID | Criterion | How it is shown |
|---|---|---|
| SC-1 | Every escape test is blocked | The escape suite passes on Ubuntu 24.04 (the list is in the security model and the testing strategy) |
| SC-2 | A stale patch is refused | A test changes a touched file in the original during a session, and apply is refused with the original unchanged |
| SC-3 | Retired 2026-12-23 (D65): 0.1.0 does not wait for two weeks of real use. The ID is not reused | – |

## 11. Constraints and assumptions

**Constraints**
- Linux only. Ubuntu 24.04 first (D10).
- Never needs root or sudo (N3).
- No telemetry, usage data or update checks (N4).
- Part-time development. NetBench CI has priority (D16).
- License Apache-2.0. The repository stays private until the MVP works (D15).

**Assumptions** (each one is checked by the spike or an ADR)
- **A1:** ~~The language is chosen by ADR.~~ Closed: Python (D31), recorded in an ADR.
- **A2:** ~~A rootless runtime works on Ubuntu 24.04.~~ Closed: rootless Podman works (T0.2, ADR-0010).
- **A3:** ~~Claude Code runs inside the sandbox with a separate login.~~ Closed: it does (T0.4, T0.7).
- **A4:** ~~Claude Code works through an allowlisting proxy.~~ Closed: it does, with `api.anthropic.com` and `platform.claude.com` (T0.4, T0.7).
- **A5:** `git` is installed on the host.
- **A6:** The policy file is YAML. Both sources propose it; the policy spec confirms it.

## 12. UX principles

- **Safe by default.** Common secrets are excluded, the network is denied, and the original
  project is never touched without approval.
- **Nothing silent.** Every refusal says why and what to do next. Every block is logged.
- **The developer decides.** Unreviewed work is never applied or deleted without asking.
- **Simple.** Few commands and short, readable output. Simplicity is a quality target (D6).
- **Honest.** The tool and its docs say what is not protected: the shared kernel, and the code
  sent to the Anthropic API.

## 13. Competitive landscape

First checked on the web 2026-11-07; checked again 2026-12-23 (T6.6) and 2027-01-02 (T7.7) for the releases. Details change
quickly. Most sources are the projects' own pages; secondary sources are marked.

| Tool | What it does | Overlap |
|---|---|---|
| [Mudroom](https://github.com/Kernel-Hunter/mudroom) | MIT, first published in October 2026, 0.7.4 on 2026-12-28. Runs Claude Code and other agents on a copy of the project without `.env` files and keys, behind a domain allowlist; changes come back after a review, per file or hunk, with undo. A Mac app, and a CLI for Linux with Docker or Podman (from its README, not tried) | Very high: the same core idea |
| [Claude Code built-in sandbox](https://code.claude.com/docs/en/sandboxing) | Uses bubblewrap and socat on Linux. Writes limited to the working folder; reads cover most of the machine except common credential folders; deny and allow rules for paths; a proxy with a domain allowlist | High |
| [Anthropic sandbox-runtime](https://anthropic.com/research/claude-code-sandboxing) | The same sandbox as an open-source package; it can wrap the whole Claude Code process (secondary source for the wrapping) | High |
| [h5i](https://raw.githubusercontent.com/h5i-dev/h5i/main/README.md) | Agents in sandboxed git worktrees; records prompts, commands and reviews behind each change. A rootless Podman tier with an egress allowlist is described only by secondary sources. On 2027-01-02 the linked README described a different project, a Rust framework | High |
| [Eclipse Enclave](https://enclave.eclipse.dev/) | MIT. Agents in Docker or Podman containers, one git worktree per parallel agent, a gateway sidecar with DNS and SNI egress rules, request logs and secret placeholders. 1.0 announced 2026-11-19 (news sources) | High |
| [NVIDIA OpenShell](https://github.com/NVIDIA/OpenShell) | Apache-2.0. Released (0.1.0 and later): kernel-level sandboxes, a gateway, YAML policies, credential management; runs Claude Code. Donated to the CNCF in November 2026 | Medium |
| [Docker Sandboxes](https://www.docker.com/products/docker-sandboxes/) | MicroVM per agent. Linux was "upcoming" in January 2026; the install page now names Ubuntu 24.04 or later, with KVM | Medium |
| [GitHub Copilot local sandbox](https://github.blog/changelog/2026-10-07-local-sandboxing-for-github-copilot-now-generally-available/) | Generally available since 2026-10-07. bubblewrap and slirp4netns on Linux. Copilot only | Low |
| [hoophq Fence](https://hoop.dev/labs/fence), [NockLock](https://pkg.go.dev/github.com/nocktechnologies/nocklock@v0.1.0) | Fence (MIT) blocks dangerous commands through Claude Code hooks; hoop.dev's gateway hides secrets behind placeholders. NockLock limits secrets, files and domains (not found again on 2026-12-23) | Medium. The name "fence" is used by more than one tool |

Also seen on 2026-12-23: container wrappers for Claude Code such as
[trailofbits/claude-code-devcontainer](https://github.com/trailofbits/claude-code-devcontainer) and
[SandboxedClaudeCode](https://github.com/CaptainMcCrank/SandboxedClaudeCode). On that day no tool
was found that copies a project without its secret files and applies the agent's work only after
approval. **That is no longer true: Mudroom does both** (found on 2027-01-02), and it also never overwrites the
developer's own newer edits.

**Possible edge (not proven yet):**
- The git history stays out of the sandbox too, and an excluded path can hold a stand-in.
- Read-only paths are enforced when a patch is applied.
- The escape tests are published.

## 14. Release criteria

The repository goes public with the first release only when:
- SC-1 and SC-2 are met;
- the README and docs describe only what exists;
- the security model, including what is not protected, is published;
- the name is free on PyPI and has no conflicting project on GitHub (D24, D53, D66);
- the release checklist has passed on a clean Ubuntu 24.04 machine.

## 15. Open questions

| # | Question | How it gets answered |
|---|---|---|
No open questions remain.


Closed:
- OQ6 → D51: a provisional start-time target, confirmed by the spike.
- OQ7 → D52: Claude Code's own sandbox is turned off inside ours.
- OQ8 → D53: the name stays ProjectFence; a trademark check before going public
  (dropped 2026-12-30, D66).
- OQ9 → ADR-0002: a Python package installed with pipx.
- OQ10 → D25: the workspace is removed after a successful apply.
