# ADR-0009: Secrets never enter; the login is separate and the API key is never stored

- **Status:** Accepted (2026-11-07)
- **Date:** 2026-11-07
- **Deciders:** owner
- **Related:** D6, D11, D27, D34, N2, FR-AUTH-*, FR-SBX-008, FR-POL-003

## Context
Promise 2 says secrets never enter the sandbox. Secrets live in:
- project files (`.env`, keys);
- git history;
- the host's home folder (`~/.ssh`, `~/.aws`, `~/.claude`);
- environment variables.

Claude Code still needs a login to work.

## Options considered
1. **Mount the host's `~/.claude`, and pass the host environment.**
   - Pro: zero setup.
   - Con: exposes the host login and every environment secret.
2. **Exclude secrets at copy time, keep the login in a separate ProjectFence folder, and pass only
   chosen variables.**
   - Pro: secrets are absent, not merely denied.
   - Con: the user logs in once inside the sandbox.

## Decision
Use option 2.
- Excluded files and the original `.git` are never copied (FR-POL-003, D27).
- No host environment variable enters the sandbox, except `ANTHROPIC_API_KEY`, and only when the
  user passes `--api-key-env`. The key is never stored (D34).
- A subscription login is done inside the sandbox and kept in
  `$XDG_DATA_HOME/projectfence/auth/` (mode 0700).
- The host's `~/.claude` is never read or mounted.

## Consequences
- The agent can read the login it runs with. This is stated in the security model (NFR-SEC-007).
  The credential proxy (F-16) is the later fix.
- The login folder is shared across sessions. The spike checks whether a narrower mount works
  (architecture § 14).
