# ADR-0002: Python as the implementation language

- **Status:** Accepted (2026-11-07)
- **Date:** 2026-11-07
- **Deciders:** owner
- **Related:** D31, PRD A1, NFR-MNT-003, OQ9

## Context
ProjectFence mostly orchestrates other programs:
- it runs git and the sandbox runtime;
- it copies files and compares trees;
- it runs a small forward proxy for one agent.

None of these is compute-heavy. The owner works part-time and wants to use ProjectFence daily on
their own projects (D5, D16).

## Options considered
1. **Python.**
   - Pro: the owner knows it well, so the MVP is fastest to build. Ubuntu 24.04 ships Python
     3.12. Its standard library covers subprocesses, hashing, file walking and asyncio sockets.
     Both source discussions proposed it.
   - Con: the user needs a Python environment (installed with pipx). It is not a single binary.
2. **Go.**
   - Pro: a single static binary, and several sandbox tools are written in it.
   - Con: a new language for the owner, so the MVP comes much later.
3. **Rust.**
   - Pro: a single binary and strong safety guarantees.
   - Con: the steepest learning curve; the MVP comes latest.

## Decision
Write ProjectFence in Python 3.12 or newer, using the standard `src/` package layout. Keep runtime
dependencies few (NFR-MNT-003).

## Consequences
- Distribution is a Python package installed with pipx. The release checklist confirms this
  (closes OQ9 once the owner accepts this ADR).
- The proxy (architecture § 6) is written with asyncio from the standard library, unless the
  spike shows a dependency is needed.
- Revisit if installing with Python becomes the main thing stopping adoption. A rewrite of the
  CLI in Go would then be a new ADR.
