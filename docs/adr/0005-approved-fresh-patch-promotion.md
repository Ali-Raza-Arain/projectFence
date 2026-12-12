# ADR-0005: Changes reach the original only as an approved, fresh patch

- **Status:** Accepted (2026-11-07)
- **Date:** 2026-11-07
- **Deciders:** owner
- **Related:** D17, D25, D28, D30, D39, FR-APP-*, NFR-REL-003, architecture § 8

## Context
Promise 1 means that bringing the agent's work back is the most dangerous moment. While the agent
worked, the developer may have changed the original. A crash during the write could leave a mix
of old and new files.

## Options considered
1. **Copy the workspace files over the original.**
   - Con: overwrites newer work silently.
2. **`git apply` with only its own conflict check.**
   - Pro: simple.
   - Con: it does not notice a touched file that changed without a textual conflict, and a crash
     in the middle can leave a partial apply.
3. **A sequence of checks, then a backup, a journal and the apply, with a restore on failure, and
   no commit.**
   - Pro: refuses stale work, protects against a partial write, and leaves the developer in
     control of git.
   - Con: more code, and the backup needs disk space.

## Decision
Use option 3.
- **Before anything is written:**
  - path checks: read-only, excluded, policy file, inside the root, symlink targets;
  - freshness against the fingerprints (D17);
  - a dry-run apply (replaced, see the amendment below).
- **Then:**
  - an interactive approval, with no `--yes` (D39);
  - every check again, right before writing;
  - a backup of the touched files and a journal (D28);
  - the apply to the working tree, with no commit and no staging (D30);
  - a restore on failure.
- **On success,** remove the workspace (D25).
- **Amended 2026-12-19 (T5.3, owner decision):** ProjectFence writes the files itself, and
  `git apply` is not used. There is no separate dry run.
  - Why: a probe with temporary test projects (T5.3) showed that `git apply` converts
    content by the project's `.gitattributes`. With line-ending or `ident` attributes it wrote
    bytes that differ from the reviewed ones. With a filter such as Git LFS it refused a correct
    change.
  - How: the new content comes from the reviewed git tree, byte for byte. Each file is written to a
    temporary file and renamed into place, and keeps its permissions.
  - What replaces the dry run: the freshness check proves that the original equals the baseline
    wherever the change set touches it, and every new path must be free. So the change set fits.

## Consequences
- A refused apply never touches the original, and the workspace is kept.
- An interrupted apply is found on the next run and can be restored (`apply --restore`).
- The developer always sees the result in their own `git diff` before committing.
- Revisit if developers need to rebase a stale change set instead of starting a new session.
  That would be a new feature with its own ADR.
