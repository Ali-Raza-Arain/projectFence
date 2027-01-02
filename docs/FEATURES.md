# Feature List and Priorities

Status: Approved by the owner 2026-11-07 · Date: 2026-11-07 · Source: [PRD](PRD.md)

**Priority (MoSCoW)**

| Priority | Meaning |
|---|---|
| Must | Required for the MVP. There is no release without it |
| Should | Important. Planned right after the MVP |
| Could | Valuable once the core is reliable |
| Won't (0.x) | Out of scope for every 0.x release, with a reason |

**Status:** `Planned` · `Partial` · `Implemented` · `Won't`. Update the status in the same change
that lands the feature.

**Milestone:** see [ROADMAP.md](ROADMAP.md). Should features target 0.2.0 (D45), except F-16:
the spike in 0.2.0 showed that it works for API keys, and it is built when a user asks for it (D74).

Two KEEP items are not features: the runtime spike (K6) and the build order (K17). They are
tracked in the roadmap and the task list.

## 1. Must (MVP)

| ID | Feature | Milestone | Status | Requirements | Acceptance summary |
|---|---|---|---|---|---|
| F-01 | Environment check | M2, M4 | Implemented (T2.10, T4.5, T4.7) | FR-ENV-001 – 006 | Reports every runtime prerequisite with a fix. Changes nothing. The same checks gate session start |
| F-02 | Policy file with safe defaults, and a policy check | M2 | Implemented (`init` T2.4, `check` T2.10) | FR-POL-001 – 007 | Creates a policy with default secret exclusions and only the Anthropic API allowed. Never overwrites. Invalid policies are explained. Can be checked without a session |
| F-03 | Path rules and policy approval | M2 | Implemented (patterns T2.2, policy approval T2.9) | FR-POL-008 – 011 | Exclude beats read-only. Every other path is writable. Patterns cannot reach outside the project. The policy file is never copied or patched. A new or changed policy is used only after the user approves it |
| F-04 | Safe copy and baseline | M2 | Implemented (project root, file lists, copy plan, copier, fingerprints, baseline and agent repository, T2.4 – T2.8) | FR-WS-001 – 008, FR-WS-011 | Tracked and non-ignored files are copied into the XDG data folder. No excluded files, no `.git`, no links outside. One baseline commit. Fingerprints recorded |
| F-05 | Start-of-session warnings | M2 | Implemented (detected T2.5, printed by `run` T4.5) | FR-WS-009, FR-WS-010 | Warns about uncommitted changes, submodules, symlinks pointing outside, and Git LFS, and says how each is handled |
| F-06 | Isolated sandbox | M4 | Implemented (T4.1, T4.2, T4.5, T4.8) | FR-SBX-001 – 014 | Claude Code runs rootless. It sees only the workspace and its login folder. Capabilities are dropped, limits are set, read-only paths are enforced, and no host environment leaks in. The image comes from the policy, or is the default built by `update` |
| F-07 | Claude login | M4 | Implemented (T4.3, T4.5) | FR-AUTH-001 – 006 | Subscription login or API key. Credentials are kept in one private file; each project has its own Claude config. The host's `~/.claude` is never touched |
| F-08 | Network allowlist | M3 | Implemented (T3.1 – T3.5, in `run` T4.5) | FR-NET-001 – 008 | Only the Anthropic API and listed domains are reachable. No direct-IP, host or local-network access. Every attempt is logged. Fails closed |
| F-09 | Session lifecycle | M4 | Implemented (T4.4 – T4.6, T4.8) | FR-SES-001 – 008 | One command starts a session. The sandbox is always removed at the end, and leftovers are removed by the next command. The workspace is kept. Sessions can be listed |
| F-10 | Change review | M5 | Implemented (T5.1, T5.2) | FR-REV-001 – 007 | Shows every change since the baseline. Highlights host-code files. Warns about changes that apply will refuse. Read-only |
| F-11 | Apply with checks | M5 | Implemented (T5.3, T5.4) | FR-APP-001 – 012 | Applies only on approval, and only to a fresh, allowed change set. Backs up the touched files first and restores them on failure. Never commits. Removes the workspace afterwards |
| F-12 | Discard | M5 | Implemented (T5.5) | FR-DIS-001 – 003 | Asks first, then deletes only that session's workspace. Logged |
| F-13 | Session audit log | M1, M6 | Implemented | FR-AUD-001 – 005 | One local log per session in the XDG state folder. Contains no secrets. Kept after apply or discard |
| F-14 | Escape test suite | M3–M6 | Implemented | FR-VER-001 – 003 | Users can run it without root. Every listed escape attempt is blocked |

Cross-cutting requirements (NFR-SEC, NFR-REL, NFR-USE, NFR-COMP, NFR-MNT, NFR-DOC) apply to every
feature.

## 2. Should (right after the MVP)

| ID | Feature | Status | Why it is next | Source |
|---|---|---|---|---|
| F-15 | Dummy replacements for excluded files (for example a `.env` built from `.env.example`) | Partial (T7.1, T7.2; the user docs come with T7.6) | Without it, tests that need `.env` cannot run in the sandbox (D21) | D21 |
| F-16 | Credential proxy: an API key is used without being visible inside the sandbox | Planned (on request, ADR-0013) | Closes the "agent can read its own login" gap for API keys, not for subscription logins (NFR-SEC-007) | S1 |
| F-17 | Live status view: changed files and blocked attempts while the session runs | Partial (T7.4; the user docs come with T7.6) | Makes the boundaries visible as they work | S2 |
| F-18 | Policy option to end the session on a blocked network attempt | Partial (T7.3; the user docs come with T7.6) | Stricter mode for unattended sessions | S2 |

## 3. Could (later)

| ID | Feature | Status | Source |
|---|---|---|---|
| F-19 | Log every file read and every command | Planned | S1 |
| F-20 | Policy profiles reused across projects | Planned | S1 |
| F-21 | Other agents: Codex, Gemini CLI, OpenCode | Planned | S1 |
| F-22 | MicroVM backend for code that is actively hostile | Planned | S1 |
| F-23 | Other distributions, and Ubuntu 22.04 | Planned | Brief § 7 |
| F-24 | Checking TLS host names at the packet level, beyond the domain proxy | Planned | S2 |
| F-25 | Several sessions on one project at the same time | Planned | Brief § 7 |
| F-26 | GUI, dashboard or IDE extension | Planned | S1, S2 |

## 4. Won't (0.x)

| Feature | Reason |
|---|---|
| General-purpose sandbox or container platform | Strong ones already exist (PRD § 13). ProjectFence protects one project for one agent |
| Cloud execution or a hosted service | Local only (D1) |
| Telemetry, usage data or update checks | Never (N4) |
| Anything that needs root or sudo | Never (N3) |
| A custom container runtime or kernel security mechanism | Use existing OS primitives (PRD § 6) |
| Blocking individual commands or file writes while the agent works | Other tools do this (for example hoophq Fence). ProjectFence controls what the agent can see and what reaches the project |
| Controlling what the agent sends to the Anthropic API | Sending code to the model is how the agent works |
| The project's git history inside the sandbox | Old commits may hold secrets (D27) |
| Team management and shared team policies | The first user is a solo developer (D7). Reconsider after 1.0 |
