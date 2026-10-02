# ADR-0010: Sandbox runtime: rootless Podman

- **Status:** Accepted (2026-11-12)
- **Date:** 2026-11-12
- **Deciders:** owner
- **Related:** K6, D13, D52, D54, D56, D57, N3, FR-SBX-*, R-02, R-03; spikes T0.2, T0.3, T0.4,
  T0.7

## Context

ProjectFence needs a sandbox that, without root on Ubuntu 24.04:
- shows Claude Code only the workspace;
- enforces read-only paths;
- drops privileges;
- limits memory, CPU and processes;
- leaves nothing running.

Ubuntu 24.04 restricts unprivileged user namespaces through AppArmor
(`kernel.apparmor_restrict_unprivileged_userns=1`).

## Options considered

1. **Rootless Podman.**
   - T0.2: 25 of 25 boundary checks hold, both in the agent's shell and unconfined. Memory, CPU
     and pids limits are built in. Start takes about 0.22 s.
   - Ubuntu ships AppArmor profiles for `podman` and `crun`, so no root setup is needed.
   - T0.4 and T0.7: Claude Code works inside it, including login, terminal, resize and Ctrl+C.
2. **bubblewrap.**
   - Light (about 0.014 s).
   - T0.3: in an unconfined terminal it fails with `RTM_NEWADDR: Operation not permitted`. The fix
     needs root (an AppArmor profile, or the sysctl), which breaks N3.
   - It has no limits of its own (it needs a systemd scope).
   - It exposes host paths through PID 1's command line, unless `--args <fd>` is used.
3. **Claude Code's built-in sandbox.** It is bubblewrap underneath, so it is blocked the same way
   (D52). It also does not separate the original from a copy.

## Decision

Use **rootless Podman** with crun, cgroup v2 and an image (D56). The flags are those of
T0.2 FINDINGS § 2:
- `--userns=keep-id`;
- `--cap-drop=ALL`, `no-new-privileges`;
- read-only root and a tmpfs `/tmp`;
- memory, swap, CPU and pids limits;
- `--network=none` (ADR-0011).

The runtime is always started with the **session folder as the current folder**, never the
project: an OOM-killed container makes conmon write an `oom` file into the current folder.

Claude Code runs from a pinned copy of its binary, mounted read-only. It has its own per-project
config folder, into which only the credentials file is shared (D57). Its own sandbox stays off
(D52).

## Consequences

- Prerequisites for `check`: Podman, subordinate ID ranges, cgroup v2 delegation of `cpu memory
  pids`, and the image.
- The image is a user choice through the policy, with a default built locally by `update` (D56).
  Any image download happens only on that command.
- Tests that need the runtime are `sandbox` and `escape` tests, run on the owner's machine.
- **Revisit** if Podman's rootless defaults change, or if a later release ships an AppArmor
  profile for bubblewrap. bubblewrap could then become a lighter backend.
