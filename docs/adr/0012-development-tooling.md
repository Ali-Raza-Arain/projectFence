# ADR-0012: Development tooling: argparse, pytest, ruff, mypy, venv + pip, hatchling

- **Status:** Accepted (2026-11-07)
- **Date:** 2026-11-07
- **Deciders:** owner
- **Related:** D41, D42, D43, ADR-0002, CODING_STANDARDS § 1 and § 6, NFR-MNT-003

## Context

ProjectFence is a security tool written in Python (ADR-0002):
- every runtime dependency is code that users must trust;
- every check in the security rules (CODING_STANDARDS § 4) should be caught by tooling where
  possible, not only by review;
- the owner works 5–8 hours a week (D46), so the tooling must be familiar and quick to run.

## Options considered

**CLI parsing**
1. **argparse (standard library).**
   - Pro: no dependency, and enough for nine commands.
   - Con: plainer help text.
2. **Typer (proposed by S1).**
   - Pro: nicer help.
   - Con: adds `typer`, `click` and usually `rich` as runtime dependencies.

**Quality checks**
1. **pytest + ruff + `mypy --strict`.**
   - Pro: common and fast. Strict types catch path and `None` mistakes in security code.
2. **pytest + ruff + pyright.**
   - Pro: similar strength.
   - Con: needs Node in the toolchain.
3. **pytest + ruff only.**
   - Con: no type checking in code that guards boundaries.

**Environment and packaging**
1. **venv + pip, with the hatchling build backend.**
   - Pro: standard; the owner already knows it.
2. **uv.**
   - Pro: fast, with a lockfile.
   - Con: a new tool to learn now.

## Decision

- argparse for the CLI (D41).
- pytest, ruff and `mypy --strict` for quality (D42).
- venv + pip, with hatchling as the build backend (D43).
- The development tools are pinned in a constraints file.
- PyYAML stays the only runtime dependency (ADR-0007).

## Consequences

- The runtime dependency surface is one package, PyYAML.
- `make check` runs format, lint, types and tests in one command, locally and in CI.
- Revisit:
  - argparse, if the CLI grows enough that its help becomes hard to use;
  - uv, if dependency drift between machines becomes a real problem.
