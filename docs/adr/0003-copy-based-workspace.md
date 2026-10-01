# ADR-0003: A copy-based workspace with its own baseline

- **Status:** Accepted (2026-11-07)
- **Date:** 2026-11-07
- **Deciders:** owner
- **Related:** K1, D17, D19, D20, D27, FR-WS-*, architecture § 4.3

## Context
Promise 1: the original project never changes without approval. Promise 2: secrets never enter
the sandbox (D6). The agent needs a full, writable project to work in.

## Options considered
1. **Mount the original project into the sandbox, read-write.**
   - Con: breaks promise 1 directly.
2. **Mount the original read-only, with a writable overlay on top.**
   - Pro: no copying.
   - Con: excluded files and `.git` would still be visible underneath unless masked one by one.
     Overlay mounts inside rootless sandboxes depend on the runtime.
3. **A git worktree of the original.**
   - Pro: fast.
   - Con: the worktree shares the original's `.git`: its history, which may hold old secrets
     (D27), plus its config and hooks. Excluded files must be removed afterwards, and the agent
     can write to the original's object store.
4. **A copy of only the allowed files, into a separate workspace, with a fresh baseline.**
   - Pro: excluded files and `.git` never exist in the workspace, and the original is never
     mounted.
   - Con: copy time on large repositories; no history for the agent.

## Decision
Use option 4.
- Copy tracked and non-ignored files, minus excluded paths, into a workspace in the XDG data
  folder (D19, D20).
- Never copy the original `.git` (D27).
- Record a fingerprint of every copied file (D17).
- Create a fresh baseline for the change set.

## Consequences
- Excluded files and git history cannot leak through the workspace, because they are never
  there. A secret in a file that no exclude pattern matches is still copied (SECURITY_MODEL § 4).
- Copy time matters: the spike measures it (NFR-PERF-002).
- The agent cannot use `git log` or `git blame` on real history (documented limit, NFR-DOC-002).
- Revisit if copy time makes daily use painful. A cache or a hardlink-free reflink copy could be
  a new ADR.
