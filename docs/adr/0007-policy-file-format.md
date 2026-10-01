# ADR-0007: Policy file is `.projectfence.yaml` with a small pattern language

- **Status:** Accepted (2026-11-07)
- **Date:** 2026-11-07
- **Deciders:** owner
- **Related:** D18, D19, D26, D35, D37, FR-POL-*, POLICY_SPEC

## Context
Developers need to say which files are secret, which are read-only, which ignored files to bring,
and which domains to allow. The rules travel with the project. Both source discussions proposed
YAML in the project root.

## Options considered
1. **YAML.**
   - Pro: familiar, allows comments, and both sources proposed it.
   - Con: it needs a parser dependency and a safe loader.
2. **TOML.**
   - Pro: Python 3.11+ reads it with the standard library.
   - Con: fewer developers write it for lists of paths, and neither source proposed it.
3. **A gitignore-style plain file per list.**
   - Pro: familiar syntax.
   - Con: several files, no place for network rules or limits, and gitignore's negation makes the
     precedence hard to reason about.

## Decision
- A single `.projectfence.yaml` in the project root, `version: 1`, meant to be committed (D35).
- It is parsed with a safe loader, and unknown keys are errors.
- Lists: `exclude`, `read_only`, `include`, `network.allow`, and optional `limits`.
- There is no `writable` list (D26).
- An absent `exclude` key means the defaults apply (D37).
- Patterns are gitignore-like, but without negation or character classes (POLICY_SPEC § 3).

## Consequences
- PyYAML (or an equivalent) becomes a runtime dependency. It is justified in the coding standards.
- The precedence is simple: exclude beats read-only, and everything else is writable.
- Revisit if users ask for per-file exceptions inside a read-only folder.
