# ADR-0001: Record architecture decisions

- **Status:** Accepted (2026-11-07)
- **Date:** 2026-11-07
- **Deciders:** owner
- **Related:** docs/adr/README.md

## Context
ProjectFence is a security tool, so why a boundary exists matters as much as the boundary itself.
Work happens part-time, across many sessions. Decisions made only in chat get lost, and later
sessions undo them by accident.

## Options considered
1. **Decisions only in the idea brief and the chat.**
   - Pro: no extra files.
   - Con: the reasons and rejected options are lost, and nothing stops a silent change.
2. **One ADR per significant decision in `docs/adr/`.**
   - Pro: each decision keeps its context, options and consequences, and has a status.
   - Con: some writing overhead.

## Decision
Every significant decision gets an ADR in `docs/adr/`, numbered and listed in `docs/adr/README.md`.

- A new ADR starts as **Proposed**.
- Only the owner accepts it.
- Once **Accepted**, an ADR is never edited. A new ADR supersedes it.

## Consequences
- Work may build against a Proposed ADR, but must not change its decision.
- Small decisions are still written down right away. Only decisions that shape the design or a
  public contract need an ADR.
