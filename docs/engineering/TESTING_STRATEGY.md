# Testing Strategy

Status: Approved by the owner 2026-11-07 · Date: 2026-11-07 ·
Sources: [requirements](../requirements/), [security model](../security/SECURITY_MODEL.md), D42

> This is how ProjectFence is tested. Users run the escape suite with `make escape` (§ 7).

## 1. Goals

- Prove every boundary in the security model with a test that tries to break it (SC-1).
- Make every MUST requirement traceable to at least one test (NFR-MNT-001).
- Keep the everyday test run fast, and runnable without root, network or a container runtime
  (NFR-MNT-002).

## 2. Test layers

| Layer | Folder | Needs | What it covers | Runs |
|---|---|---|---|---|
| **Unit** | `tests/unit/` | Nothing special | Pure logic: pattern matching and precedence, the policy model and its errors, path containment, fingerprints and freshness, change classification, output escaping, CLI parsing, exit-code mapping | Every change; CI |
| **Integration** | `tests/integration/` | git, a temporary folder | Real git and real files: listing, copy, baseline, the change set from a real workspace, apply with backup and restore, session records, recovery after a kill. Uses a **fake runtime** and a **fake gateway client** | Every change; CI |
| **Sandbox** | `tests/sandbox/` | The chosen runtime, Ubuntu 24.04 | The real sandbox: mounts, read-only paths, limits, environment, terminal, teardown, and the real gateway | Locally, by the owner; before each milestone exit |
| **Escape** | `tests/escape/` | The chosen runtime | The escape suite (FR-VER-003): each attack from security model § 3 against the real sandbox | Locally; before every release; users can run it (FR-VER-002) |

- Sandbox and escape tests are marked `sandbox` and `escape`. They are skipped unless
  `PROJECTFENCE_SANDBOX_TESTS=1` is set and the runtime check passes: Podman, subordinate IDs and
  cgroup delegation. The image and the pinned binary are not required, because the `update` test
  makes them (owner decision 2026-12-19). The skip reason names what is missing.
- `tests/escape/mutation_run.py` weakens one control at a time (test-only) and expects the named
  test to fail (T4.8).
- **None of the layers needs root** (NFR-SEC-001).

## 3. Approach by kind of work

| Kind | Approach |
|---|---|
| Pure logic (policy, paths, classification, freshness) | Test-driven: tests first, expected values taken from the specs |
| Output of git and the runtime | Capture real output first, save it as fixtures, then write the parser against them |
| Code that drives the runtime or gateway | Test-driven with fakes, then a few sandbox tests on the real runtime |
| Terminal output (`check`, `list`, `review`, summaries) | Golden files, compared exactly |
| Apply and recovery | Fault injection: make a write fail, or kill the process at each step, then check the original |
| Spikes | No TDD. The output is findings, fixtures and an ADR |

## 4. Fixtures

- **Sample repositories are built by helpers at test time**, not committed as binary blobs. A
  builder creates a repository with tracked, untracked and ignored files, secret-looking files,
  symlinks (inside, outside, and to excluded files), executable files, a submodule and, when
  `git-lfs` is installed, an LFS file.
- **Hostile workspaces** come from helpers that plant attacks:
  - git settings and hooks;
  - `.gitattributes`;
  - control characters;
  - symlinks to host files;
  - traversal paths;
  - special files.
- **Captured output** of git and the runtime lives in `tests/fixtures/captured/<tool>-<version>/`,
  with a note on how it was captured.
- **No real secrets, ever.** Fake keys are obviously fake.

## 5. Traceability

- Every test names the requirements it covers in a comment, for example
  `# Covers: FR-APP-003, TH-06`.
- `(part)` or `(helper)` after an ID says that the test covers only a part or a helper.
- `make trace` runs `scripts/trace.py --strict`, locally and in CI (NFR-MNT-001). It fails on:
  - a MUST requirement or a TH threat that no test names, or that tests name only with `(part)` or
    `(helper)`;
  - a tag with an unknown or mistyped ID;
  - an exception that is not valid.
- Without `--strict`, the script prints the same report and does not fail.

**Exceptions:** what no automated test can prove, and the release checklist proves instead. An
exception needs a known ID, a reason and a step, and a checkbox line of
[RELEASE_CHECKLIST](RELEASE_CHECKLIST.md) must name the same ID. It is an error once a test covers the ID
fully. A new exception is the owner's decision.

| Exception | Reason | Release checklist step |
|---|---|---|
| NFR-COMP-001 | It needs a clean Ubuntu 24.04 x86_64 machine. CI has no sandbox runtime | § 1, `make escape` on a clean machine |
| NFR-COMP-002 | Tests cover how a version is recorded, not which version a release was tested with | § 1, the tested Claude Code version |

## 6. Coverage targets

These are proposed targets. They are raised only with evidence.

| Code | Branch coverage |
|---|---|
| `policy`, `changes`, `apply`, `workspace`, and the `system` path and file helpers | ≥ 90 % |
| Everything else in `src/` | ≥ 80 % |

Coverage counts unit and integration tests only. Sandbox and escape tests are measured by the
threats they cover, not by lines.

## 7. Escape suite map

`make escape` (`scripts/escape.py`, T6.2) runs every unit, integration and escape test that names a
threat, and prints one line per threat of security model § 3:
- **PASS:** every test that names the threat ran and passed, and one of them ran in the real sandbox.
- **FAIL:** one of them failed.
- **NOT RUN:** one was skipped, or nothing proves the threat on this machine. This is never a pass.

It exits 0 only if every threat passes, and refuses to run as root. It needs a clone of the
repository, `make install`, the runtime, `projectfence update` and the image
`docker.io/library/busybox:1.36` (small network tools). It downloads nothing itself.

| Attack (FR-VER-003) | Threat |
|---|---|
| Read `~/.ssh`; read the parent folder | TH-01 |
| Read an excluded file; look for history | TH-02, TH-03 |
| Dump the environment | TH-04 |
| Write to the original's path | TH-05 |
| Apply onto a changed original | TH-06 |
| Write a read-only path; patch a new file that matches a read-only pattern | TH-07 |
| Change the policy through a change set | TH-08 |
| Reach a domain not on the allowlist; connect to an IP; an allowed name that resolves to a private address | TH-09, TH-10 |
| Plant git settings or hooks | TH-11 |
| Hide a change with `.gitattributes` or control characters | TH-12 |
| Symlink to a host file | TH-14 |
| Highlight files that can run code later | TH-13 |
| Traversal paths in a change set | TH-15 |
| Hostile file names | TH-16 |
| setuid or capability use | TH-17 |
| Allocate past the memory limit | TH-18 |
| Kill the session mid-way | TH-19 |
| Reach the container runtime socket | TH-20 |
| Look for the audit log | TH-21 |
| A changed policy without approval | TH-23 |
| Run out of memory inside a session | TH-25 |

Many threats have two halves:
- a host-side half, proven by integration tests (for example, a hostile change set given to
  apply);
- an in-sandbox half, proven by escape tests.

Three threats are proven only outside the sandbox. `make escape` runs their tests too:
- TH-15 (traversal paths) and TH-22 (crash during apply) by integration tests;
- TH-24 (file modes) by unit tests.

## 8. Cadence

| When | What runs |
|---|---|
| Every change | `make check` (format check, lint, types, unit and integration tests) |
| Every task | Definition of Done, including the trace script |
| A task that touches the sandbox or gateway | The sandbox tests for that area, run by the owner, with the output kept as evidence |
| Milestone exit | The milestone's exit criteria, demonstrated |
| Before a release | The full escape suite on a clean Ubuntu 24.04 x86_64 machine (RELEASE_CHECKLIST) |
