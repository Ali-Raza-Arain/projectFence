# Roadmap

Status: Approved by the owner 2026-11-07 · Date: 2026-11-07 ·
Sources: [PRD](PRD.md), [FEATURES](FEATURES.md), decisions D44–D46

Milestones are ordered by what depends on what, not by calendar dates. A milestone is done only
when its exit criteria have been shown to hold. The detailed tasks are in
[planning/TASKS.md](planning/TASKS.md).

```
M0 Spike + proof of concept ──► M1 Foundation ──► M2 Policy + safe copy ──► M3 Network gateway
                                                                                   │
        0.1.0 public ◄══ release checklist ◄── M6 Audit, escape suite, docs ◄── M5 Review + apply ◄── M4 Sandbox + sessions
```

## Release plan

| Version | Contents | Visibility |
|---|---|---|
| (none) | No release before the MVP (D45) | Private repository |
| 0.1.0 | M0–M6: every Must feature F-01 – F-14. SC-1 and SC-2 met | **Public:** repository and package, after the name check (D15, D24) |
| 0.2.0 | M7: Should features F-15, F-17 and F-18, and a spike for F-16 (D67) | Public |
| Later | F-16 for API keys, when a user asks for it (ADR-0013). Could features F-19 – F-26, chosen by need | Public |

---

## M0 — Spike and proof of concept

**Goal:** decide the sandbox runtime and the network wiring with evidence, and prove the core idea
end to end before writing product code (K6, K17, D13).

- Rootless Podman and bubblewrap on Ubuntu 24.04: mounts, read-only paths, capabilities, limits,
  and AppArmor.
- Claude Code inside each option: login, terminal, proxy settings, the Anthropic domains it uses,
  and turning off its own sandbox inside ours (D52).
- A prototype allowlist gateway.
- Git safety: a trusted baseline, and neutralizing workspace attributes.
- Timings for copy and diff.
- A throwaway proof of concept: copy without secrets → Claude in the sandbox, with no host home
  → a patch → manual approval → apply.

**Exit criteria:**
- ADR-0010 (runtime) and ADR-0011 (gateway wiring, default limits, Claude Code's own sandbox
  turned off) are accepted.
- The provisional start-time target (D51) is confirmed or adjusted.
- NFR-PERF-001 and NFR-PERF-002 have numbers.
- The Anthropic domains are recorded in the architecture.
- The proof of concept is shown to the owner.

## M1 — Foundation

**Goal:** the shared helpers that every later milestone depends on for safety exist and are
tested before any feature uses them: process calls, hardened git, path checks, private files,
output escaping and the resource tracker.

- Package skeleton, `make check`, and CI.
- Errors and exit codes, and the argparse skeleton.
- `system` helpers: running programs, hardened git, path containment, private files, output
  escaping, XDG paths, the resource tracker and signals.
- The audit logger.
- The trace script.

**Exit criteria:**
- `make check` is green locally and in CI.
- `projectfence --version` works after `pip install`.
- Every `system` helper has tests, including tests with hostile names.

## M2 — Policy and safe copy

**Goal:** turn a project into a safe workspace on disk. No sandbox yet.

- Policy loader and validation.
- The pattern language, domain validation, defaults and approval.
- `init` and `check`.
- Project inspection and warnings.
- The copy plan, the copier, fingerprints, the trusted baseline and the agent repository.

**Exit criteria:**
- On sample repositories, the workspace contains exactly the allowed files: no excluded files, no
  `.git`, and no links pointing outside.
- `check` explains a broken policy.
- A changed policy needs approval.

## M3 — Network gateway

**Goal:** the allowlist gateway that every session will use.

- Host-name allowlist.
- Refusal of IP literals and private addresses.
- Decisions logged.
- Fail closed.
- Endpoint wiring per ADR-0011.

**Exit criteria:** sandbox tests show:
- an allowed domain works;
- every other destination is blocked and logged;
- there is no route that skips the gateway (TH-09, TH-10).

## M4 — Sandbox and sessions

**Goal:** `projectfence run` works end to end.

- The runtime implementation.
- The login folder and `--api-key-env`.
- Session records, lock, states and recovery.
- `run`, `list`, `logout` and `update`.

**Exit criteria:**
- The owner runs a real Claude Code session on a sample project.
- Sandbox tests prove:
  - mounts, the environment, limits and read-only paths hold;
  - teardown after exit, Ctrl+C, SIGTERM and SIGHUP;
  - recovery after SIGKILL.

## M5 — Review, apply and discard

**Goal:** the agent's work comes back safely, or not at all.

- The change set built from the trusted baseline.
- `review`, with highlights and escaping.
- Apply checks, approval, backup, journal and restore.
- `discard`.

**Exit criteria:**
- SC-2 is shown: a stale patch is refused, and the original is unchanged.
- Fault-injection tests pass (NFR-REL-003).
- The hostile-workspace tests pass (TH-11, TH-12, TH-14, TH-15).

## M6 — Audit, escape suite and docs

**Goal:** prove the whole thing and make it honest to publish.

- Audit events completed.
- The full escape suite, with instructions for users.
- The README and user docs, describing only what exists.
- The trace script in strict mode.

**Exit criteria:**
- SC-1: the full escape suite passes on a clean Ubuntu 24.04 machine.
- Then the release checklist leads to 0.1.0.

## M7 — Release 0.2.0

**Goal:** make sessions more useful and easier to watch, without weakening a boundary.

- Replacements for excluded files, named in the policy (F-15).
- A policy option that ends the session on a blocked network attempt (F-18).
- `status`, a live view for a second terminal (F-17).
- A spike for the credential proxy (F-16). It works for API keys, and is built when a user asks for it (ADR-0013).

**Exit criteria:**
- A project's tests that need `.env` run in the sandbox, and the real `.env` never enters it.
- Every new behavior that touches a boundary has an escape test, and the full escape suite passes.
- The F-16 spike has ended with an owner decision.

---

## Scope control rule

If a milestone slips, these **may be cut** or moved to 0.2.0:
- SHOULD requirements inside Must features: FR-POL-007, FR-SBX-006, FR-SBX-011, FR-AUTH-005,
  FR-NET-007, FR-SES-008, FR-REV-006, FR-AUD-005;
- polish of output;
- the `update` command, if updates are documented as a manual step (FR-SBX-010 still holds:
  never automatic).

These are **never cut:**
- any control in the security model, or its test;
- the apply checks, the backup and the restore;
- fail-closed behavior;
- the escape suite;
- honest docs.
