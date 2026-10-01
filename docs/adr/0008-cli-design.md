# ADR-0008: CLI with simple verbs, stable exit codes and a human approval for apply

- **Status:** Accepted (2026-11-07)
- **Date:** 2026-11-07
- **Deciders:** owner
- **Related:** D4, D33, D36, D39, CLI_SPEC

## Context
The owner asked that the commands be designed for this tool's own workflow (D4). The workflow is:
set up, run a session, review, then apply or discard.

## Options considered
1. **Simple verbs:** `init`, `check`, `run`, `list`, `review`, `apply`, `discard`, `logout`,
   `update`.
   - Pro: one word per step, and the ID is optional.
2. **Git-like words:** `open`, `status`, `diff`, `merge`, `purge` (S2).
   - Con: `merge` suggests git merge semantics that do not apply.
3. **Grouped commands:** `policy check`, `sessions list` (S1).
   - Con: more typing for no gain at this size.

## Decision
- Use option 1, with the command name `projectfence` only (D36).
- Without an ID, a command uses the newest ended session of the current project.
- Exit codes are fixed in CLI_SPEC § 2.
- `apply` always asks a human, and has no `--yes` (D39).

## Consequences
- Scripts cannot apply changes without a person. This is intended for the MVP.
- After the first public release, exit codes and command names are a contract: changing them
  needs a new ADR.
- Revisit the short alias once the final name is chosen (D24).
