# Task Backlog

Status: Approved by the owner 2026-11-07 · Date: 2026-11-07 · Source: [ROADMAP](../ROADMAP.md)

**How to work through it:**
- Go top to bottom inside a milestone, and respect `Depends`.
- One task per commit.
- Every task must also meet the Definition of Done in the
  [pull request template](../../.github/pull_request_template.md).

**Markers:**

| Marker | Meaning |
|---|---|
| 🧪 | Needs the real sandbox runtime on the owner's machine. The owner runs the commands and keeps their output |
| 👤 | An owner action or decision |

ProjectFence itself never needs root (N3). Installing system packages for a spike does: that is a
👤 step.

M0 to M2 are detailed. M3 to M6 are outlines until M0's ADRs refine them.

---

## M0 — Spike and proof of concept

Spike code is throwaway, and has no TDD. The output of each spike is a findings note, plus
captured outputs; the results went into the ADRs and specs.

### [x] T0.1 👤 Prepare the spike machine
- Done 2026-11-07:
  - podman 4.9.3, Claude Code CLI 2.1.319, bwrap 0.9.0 and git 2.43.0;
  - the functional `bwrap` check moved to T0.3.
- **Depends:** —
- **Do:**
  - The owner installs `podman` (it needs `sudo apt install`) and confirms `bwrap` works.
  - The owner makes the `claude` CLI available on PATH, and notes its version.
- **Acceptance:** `podman --version`, `bwrap --version`, `claude --version` and `git --version`
  are recorded.

### [x] T0.2 🧪 Spike: rootless Podman on Ubuntu 24.04
- Done 2026-11-07:
  - 25 of 25 boundary checks hold; memory, CPU and pids limits enforced; start in about 0.22 s;
  - trap found: an OOM-killed container drops `oom` into the current folder.
- **Depends:** T0.1 · **Covers (evidence for):** FR-SBX-002 – 008, NFR-SEC-001, R-02
- **Do:**
  - Run a rootless container with a workspace bind mount, read-only sub-path mounts (a folder and
    a single file), all capabilities dropped, no new privileges, memory and CPU limits, and no
    network.
  - Check each property from inside the container. Record AppArmor or cgroup errors and their
    fixes.
  - Measure the start time.
- **Acceptance:** `FINDINGS.md` lists each property as holds, fails or needs a fix, with the
  command and output for each.

### [x] T0.3 🧪 Spike: bubblewrap on Ubuntu 24.04
- Done 2026-11-07: blocked by AppArmor in a normal terminal (`RTM_NEWADDR: Operation not
  permitted`); the fix needs root, so Podman is recommended.
- **Depends:** T0.1 · **Covers (evidence for):** same as T0.2, R-02
- **Do:**
  - Run the same checks as T0.2 with `bwrap`. Include the AppArmor user-namespace restriction
    and how to allow it without root, if possible.
  - Test memory and CPU limits through `systemd-run --user --scope`.
  - Test exposing the Claude Code binary read-only without exposing the rest of home.
- **Acceptance:** same as T0.2.

### [x] T0.4 🧪 Spike: Claude Code inside the sandbox
- Done 2026-11-07:
  - works in Podman: login, terminal, resize, Ctrl+C;
  - honors the proxy; needs only `api.anthropic.com` once non-essential traffic is off;
  - a narrow login mount works.
- **Depends:** T0.2, T0.3 · **Covers (evidence for):** FR-AUTH-001 – 003, FR-SBX-009, FR-NET-002, D52, R-03, R-13
- **Do:** in each runtime that passed, test:
  - a subscription login stored in a separate folder;
  - `ANTHROPIC_API_KEY` passed alone;
  - the terminal, window resize and Ctrl+C;
  - whether Claude Code honors the standard proxy variables;
  - which domains it contacts (record them at a logging proxy);
  - that its own sandbox can be turned off, and that it then works normally (D52);
  - whether a narrower login mount works.
- **Acceptance:** `FINDINGS.md` answers every item. The list of Anthropic domains is recorded.

### [x] T0.5 🧪 Spike: gateway wiring
- Done 2026-11-07:
  - `--network=none` plus a Unix-socket bridge to the host gateway: every escape path is closed,
    and Claude Code works through it;
  - pasta was rejected.
- **Depends:** T0.4 · **Covers (evidence for):** FR-NET-001 – 004, ADR-0006
- **Do:**
  - Build a minimal asyncio CONNECT proxy with a host allowlist.
  - Wire it into the sandbox as a port and as a bridged Unix socket.
  - Prove that DNS, direct IP connections and the host's own services are unreachable except
    through the gateway.
- **Acceptance:** the chosen wiring is recommended, with evidence for each blocked path.

### [x] T0.6 Spike: git safety and timings
- Done 2026-11-07:
  - the hardened baseline recipe makes the planted traps inert and hides nothing;
  - session preparation takes 1.6 s at 5,000 files and 12.0 s at 50,000;
  - `git apply` crashes under `GIT_ATTR_SOURCE`, and auto-gc must be off.
- **Depends:** — · **Covers (evidence for):** NFR-SEC-008, ADR-0004, NFR-PERF-001, NFR-PERF-002, R-05, R-11
- **Do:**
  - Build a change set with a separate git folder and `--work-tree`.
  - Plant `core.fsmonitor`, hooks, a pager and `.gitattributes` (`-diff`, `binary`, filters) in a
    workspace, and prove nothing runs and nothing is hidden. Try `GIT_ATTR_SOURCE` with an empty
    tree on git 2.43.
  - Time the copy and the diff on three sample repositories (about 100, 5,000 and 50,000 files).
- **Acceptance:** a safe recipe, or a recommendation to compare without git. Timing tables.

### [ ] T0.7 🧪 Proof of concept, end to end
- **Depends:** T0.4, T0.5, T0.6
- **Do:** write a throwaway script:
  - copy a sample project without its secrets;
  - start Claude Code in the chosen sandbox, behind the gateway;
  - make a change;
  - build the patch from the trusted baseline;
  - ask for approval;
  - apply it.
- **Acceptance:** the owner watches it work, and confirms the original was untouched until the
  approval.

### [ ] T0.8 👤 Decide and record
- **Depends:** T0.2 – T0.7
- **Files:**
  - `docs/adr/0010-*.md` and `docs/adr/0011-*.md`;
  - `docs/architecture/ARCHITECTURE.md` (§ 5, § 6, the domain list);
  - `docs/requirements/NON_FUNCTIONAL_REQUIREMENTS.md` (the PERF targets);
  - `docs/design/POLICY_SPEC.md` (the limit defaults);
  - `docs/planning/RISKS.md`.
- **Do:** the agent drafts ADR-0010 and ADR-0011 from the findings. Confirm or adjust the provisional
  start-time target (D51). The owner accepts them. Then
  update the listed docs, and refine M3 and M4 below into detailed tasks.
- **Acceptance:** the ADRs are Accepted, no "TBD" is left in NFR-PERF, and M3 and M4 are
  detailed.

## M1 — Foundation

### [ ] T1.1 Repository skeleton and tooling
- **Depends:** T0.8 · **Covers:** NFR-MNT-002, NFR-MNT-003
- **Files:**
  - `pyproject.toml`, `Makefile`, `constraints-dev.txt`;
  - `src/projectfence/{__init__,__main__}.py`;
  - `LICENSE`, `.gitignore`;
  - `tests/unit/test_smoke.py`.
- **Do:**
  - Set up hatchling, the PyYAML dependency and the `[dev]` extras from CODING_STANDARDS § 6.
  - Read the version from package metadata.
  - Add the ruff, mypy (strict) and pytest settings, and the test markers `sandbox` and `escape`
    (skipped unless opted in).
  - Add `make check`.
- **Acceptance:**
  - `pip install -e '.[dev]'` works and `make check` passes.
  - `projectfence --version` and `python -m projectfence --version` print the version.

### [ ] T1.2 👤 CI workflow
- **Depends:** T1.1 · **Covers:** NFR-MNT-002
- **Files:** `.github/workflows/ci.yml`
- **Do:** on push and pull request, run `make check` on `ubuntu-24.04` with Python 3.12, with no
  runtime and no secrets.
- **Acceptance:** green on the first push. The owner pushes.

### [ ] T1.3 Error categories with a fix line
- **Depends:** T1.1 · **Covers:** NFR-USE-001; CLI_SPEC § 2; architecture § 10
- **Files:** `src/projectfence/errors.py`, `src/projectfence/cli/`, tests
- **Do:**
  - Model the eight categories of architecture § 10. Every error carries what happened and what
    the user should do next: `ProjectFenceError(message, fix, category)`.
  - In `cli.main(argv) -> int`, map each category, a cleanup failure and each signal to its
    CLI_SPEC § 2 code.
  - A bug prints one line that points to the log. The details go only to the log, so nothing
    from a workspace or the environment is echoed to the terminal.
- **Acceptance:** for every row of CLI_SPEC § 2, a test triggers it, checks the code, and checks
  that stderr holds exactly an `error:` line and a `fix:` line.

### [ ] T1.4 CLI skeleton
- **Depends:** T1.3 · **Covers:** CLI_SPEC § 1
- **Files:** `src/projectfence/cli/`, tests
- **Do:**
  - Build the argparse parser with `--help` and `--version`, and a pattern for registering a
    command.
  - Register only commands that are implemented, so help never over-claims (NFR-DOC-001).
  - Add the color rule (`NO_COLOR`, TTY) and the confirmation helper (TTY only, default no).
- **Acceptance:** tests for help, version, an unknown command (exit 2), and confirmation without a
  TTY (exit 2).

### [ ] T1.5 Safe program runner and hardened git
- **Depends:** T1.1 · **Covers:** NFR-SEC-004
- **Files:** `src/projectfence/system/run.py`, `src/projectfence/system/git.py`, tests
- **Do:**
  - `run(args, timeout, env, cwd)` takes an argument list only, captures output, and starts from
    a minimal environment.
  - The git wrapper disables system and global config, hooks, fsmonitor, the pager, external diff
    and text conversion. It passes file names after `--` or NUL-separated.
  - Add a check that fails the build if a shell call pattern appears in `src/`.
- **Acceptance:**
  - Tests with names that contain spaces, newlines, `;`, `$()` and a leading `-` show no
    injection.
  - A planted `core.fsmonitor` in a test repository does not run.

### [ ] T1.6 Path, file and text helpers
- **Depends:** T1.1 · **Covers:** NFR-SEC-005, NFR-SEC-006, FR-REV-007 (helper), TH-24
- **Files:** `src/projectfence/system/{paths,files,text}.py`, tests
- **Do:**
  - `inside(root, path)`.
  - No-follow reading and scanning.
  - Private file and folder creation (0600 and 0700), regardless of the umask.
  - Atomic writes.
  - `escape_untrusted()` for control characters.
- **Acceptance:**
  - Containment tests with `..`, absolute paths and symlinks.
  - Mode tests with a permissive umask.
  - Escape tests with ANSI sequences, carriage returns and other control characters.

### [ ] T1.7 XDG locations, resource tracker and signals
- **Depends:** T1.6 · **Covers:** NFR-REL-001 (part), FR-SES-003 (part), NFR-REL-004
- **Files:** `src/projectfence/system/{xdg,tracker,signals}.py`, tests
- **Do:**
  - Resolve the data and state folders.
  - Build a tracker that registers each resource before it is created and tears down in reverse
    order. It can run twice safely, and collects errors.
  - Make SIGINT, SIGTERM and SIGHUP trigger teardown.
- **Acceptance:** subprocess tests send each signal and check the teardown order and the exit
  code. A failing teardown step is reported, not swallowed.

### [ ] T1.8 Audit logger
- **Depends:** T1.6, T1.7 · **Covers:** FR-AUD-002, FR-AUD-003, FR-AUD-005
- **Files:** `src/projectfence/audit/`, tests
- **Do:**
  - Write JSON Lines to `$XDG_STATE_HOME/projectfence/logs/<id>.jsonl` (mode 0600).
  - Add a typed event API with explicit fields only (SESSION_SPEC § 6).
- **Acceptance:** tests check the format and the modes, and that unknown or secret-looking
  fields are rejected.

### [ ] T1.9 Trace script
- **Depends:** T1.1 · **Covers:** NFR-MNT-001
- **Files:** `scripts/trace.py`, `Makefile`
- **Do:** list the MUST requirement IDs and TH IDs from the docs, and the `# Covers:` IDs from the
  tests, then print the gaps. Report mode now; strict mode in M6.
- **Acceptance:** run on the current repository, it lists the gaps correctly.

## M2 — Policy and safe copy

### [ ] T2.1 Policy model and loader
- **Depends:** T1.3, T1.6 · **Covers:** FR-POL-003, FR-POL-004, FR-POL-005; D37
- **Files:** `src/projectfence/policy/`, tests
- **Do:**
  - Read `.projectfence.yaml` with a safe loader, at most 64 KiB.
  - Build the version 1 schema. Unknown keys are errors.
  - Report every error with its key path and line.
  - Apply the defaults when the file or the `exclude` key is absent (POLICY_SPEC § 2, § 4, § 7).
- **Acceptance:** a table-driven test for each rule in POLICY_SPEC § 2 and § 7.

### [ ] T2.2 Pattern matcher
- **Depends:** T2.1 · **Covers:** FR-POL-008, FR-POL-009
- **Files:** `src/projectfence/policy/patterns.py`, tests
- **Do:** implement POLICY_SPEC § 3: anchoring, a trailing `/`, `*`, `?`, `**`, the parent-folder
  rule, and the rejected forms.
- **Acceptance:** every example in POLICY_SPEC § 3, plus edge cases (dotfiles, deep paths, names
  with spaces).

### [ ] T2.3 Domain validation
- **Depends:** T2.1 · **Covers:** FR-POL-004 (network), FR-NET-003 (data)
- **Files:** `src/projectfence/policy/domains.py`, tests
- **Do:** implement POLICY_SPEC § 6.
- **Acceptance:** tests for accepted forms, rejected forms and normalization.

### [ ] T2.4 `init` command
- **Depends:** T1.4, T2.1 · **Covers:** FR-POL-001, FR-POL-002
- **Files:** `src/projectfence/cli/`, tests
- **Do:** implement CLI_SPEC § 3.1.
- **Acceptance:** creates the default file. An existing file gives exit 7 and stays untouched.
  Golden output.

### [ ] T2.5 Project inspector
- **Depends:** T1.5 · **Covers:** FR-WS-001, FR-WS-009, FR-WS-010
- **Files:** `src/projectfence/project/`, `tests/fixtures/captured/git-<version>/`, tests
- **Do:**
  - Capture real git output first.
  - Find the repository root.
  - List tracked, untracked and ignored files (NUL-separated).
  - Detect uncommitted changes, submodules, symlinks pointing outside, LFS files and special
    files (SESSION_SPEC § 4).
- **Acceptance:** builder-made repositories give the exact lists and warnings. A folder outside
  any repository gives exit 4.

### [ ] T2.6 Copy plan
- **Depends:** T2.2, T2.5 · **Covers:** FR-POL-008, FR-POL-010, FR-WS-003; D38
- **Files:** `src/projectfence/workspace/plan.py`, tests
- **Do:**
  - Decide, for each candidate: copy (writable), copy (read-only), or skip with a reason.
  - The policy file is always skipped.
  - Submodule content is read-only.
  - Ignored files are copied only when included (POLICY_SPEC § 5).
- **Acceptance:** table tests cover every rule in POLICY_SPEC § 5 and SESSION_SPEC § 4.

### [ ] T2.7 Copier and fingerprints
- **Depends:** T2.6, T1.6 · **Covers:** FR-WS-002, FR-WS-005, FR-WS-006, FR-WS-008, FR-WS-011
- **Files:** `src/projectfence/workspace/copy.py`, tests
- **Do:**
  - Create the session folder in the XDG data folder (0700).
  - Copy without following links, keeping the executable bit. Symlinks follow the rules,
    hardlinks become independent files, and special files are skipped.
  - Record SHA-256 fingerprints with mode, type and link target.
- **Acceptance:**
  - On builder-made repositories, the workspace holds exactly the planned files.
  - No excluded file is reachable under any path, including through a link (TH-02 at copy level).
  - The fingerprints match.

### [ ] T2.8 Trusted baseline and agent repository
- **Depends:** T2.7, T1.5 · **Covers:** FR-WS-004, FR-WS-007, TH-03; ADR-0004
- **Files:** `src/projectfence/workspace/baseline.py`, tests
- **Do:** following the T0.6 recipe:
  - create `baseline/` as ProjectFence's own git folder holding the copied tree;
  - create a fresh repository inside `workspace/` with one baseline commit;
  - never copy the original `.git`.
- **Acceptance:**
  - The workspace has no history from the original.
  - The baseline is outside the workspace.
  - Planted settings in `workspace/.git` do not affect the baseline.

### [ ] T2.9 Policy approval
- **Depends:** T2.1, T1.4, T1.6 · **Covers:** FR-POL-011, TH-23; D40
- **Files:** `src/projectfence/policy/approval.py`, tests
- **Do:**
  - Hash the policy file, and store approvals per project (0600).
  - Show what the policy allows beyond the defaults.
  - Ask for approval; refuse without a TTY.
- **Acceptance:** a new or changed file asks; the same file does not; declining starts nothing;
  no TTY gives exit 2.

### [ ] T2.10 Environment check and `check`
- **Depends:** T2.1, T2.9, T2.5 · **Covers:** FR-ENV-001 – 004, FR-POL-006, FR-POL-007
- **Files:** `src/projectfence/envcheck/`, `src/projectfence/cli/`, tests
- **Do:**
  - Generic checks: the OS and its version, git, writable XDG folders.
  - A runtime-prerequisites interface (implemented in M4).
  - The `check` command per CLI_SPEC § 3.2.
- **Acceptance:** golden output for passing, warning and failing machines (with fakes). Exit codes
  follow the CLI_SPEC order. Nothing is written to disk.

## M3 — Network gateway (outline; detailed in T0.8)

- [ ] **T3.1** Allowlist core:
  - host-name matching (the Anthropic domains plus the policy);
  - refusal of IP literals;
  - refusal of private, loopback and link-local addresses after resolution;
  - every decision sent to audit.

  Covers: FR-NET-002 – 006.
- [ ] **T3.2** 🧪 Endpoint wiring per ADR-0011. No other route out of the sandbox. Covers:
  FR-NET-001, FR-NET-004.
- [ ] **T3.3** Gateway lifecycle in the tracker; fail closed; the blocked-attempt count. Covers:
  FR-NET-007, FR-NET-008, NFR-SEC-003.
- [ ] **T3.4** 🧪 Network escape tests. Covers: TH-09, TH-10.

## M4 — Sandbox and sessions (outline; detailed in T0.8)

- [ ] **T4.1** 🧪 Runtime implementation per ADR-0010:
  - prerequisites, start, wait, stop and find_leftovers;
  - mounts, read-only paths, capabilities, limits, environment and terminal.

  Covers: FR-SBX-001 – 009, FR-ENV-001.
- [ ] **T4.2** Login: the login folder, `--api-key-env`, and `logout`. Covers: FR-AUTH-*, D34.
- [ ] **T4.3** Session IDs, records, states, the per-project lock, and stale recovery. Covers:
  FR-SES-002, FR-SES-004, FR-SES-007.
- [ ] **T4.4** 🧪 `run` end to end (SESSION_SPEC § 3), with the start and end summaries. A first session
  works with the default policy. Every setup failure stops the session. Covers: FR-SES-001,
  FR-SES-003, FR-SES-005, FR-SES-008, FR-ENV-005, NFR-SEC-003, NFR-USE-002.
- [ ] **T4.5** `list` and `list --all`. Covers: FR-SES-006.
- [ ] **T4.6** `update`, and the version shown at start. Covers: FR-SBX-010, FR-SBX-011,
  NFR-COMP-002.
- [ ] **T4.7** 🧪 Sandbox and escape tests: TH-01, TH-04, TH-05, TH-17 – TH-21. Kill and recovery
  tests. A check that ProjectFence itself opens no connection. Covers: NFR-REL-001, NFR-REL-002,
  NFR-SEC-002.

## M5 — Review, apply and discard (outline)

- [ ] **T5.1** Change set builder:
  - from the trusted baseline, with a no-follow scan;
  - special files refused;
  - classification, host-code highlights and refused paths.

  Covers: FR-REV-001, FR-REV-002, FR-REV-004, FR-REV-005, NFR-SEC-008.
- [ ] **T5.2** `review`: summary, highlights, warnings, diff, pager and escaping. Covers:
  FR-REV-003, FR-REV-006, FR-REV-007.
- [ ] **T5.3** Apply checks: paths (read-only, including submodule content; excluded; the policy
  file), containment, symlinks, freshness, a dry run, and the re-check after approval. Covers:
  FR-APP-002 – 005, FR-APP-009, FR-APP-012.
- [ ] **T5.4** Apply execution:
  - approval;
  - backup and journal;
  - apply with no commit;
  - restore;
  - workspace removal;
  - `apply --restore`.

  Covers: FR-APP-001, FR-APP-006 – 008, FR-APP-010, FR-APP-011.
- [ ] **T5.5** `discard`. Covers: FR-DIS-*.
- [ ] **T5.6** Host-side tests, with no runtime:
  - fault injection during apply;
  - hostile change sets and workspaces built by fixtures.

  Threats: TH-06, TH-07 (at apply time), TH-08, TH-11, TH-12, TH-13, TH-14, TH-15, TH-16,
  TH-22. The in-sandbox halves of these attacks are in T6.2. Covers: NFR-REL-003, SC-2.

## M6 — Audit, escape suite and docs (outline)

- [ ] **T6.1** Complete the audit events (SESSION_SPEC § 6) across components. Covers:
  FR-AUD-001, FR-AUD-004.
- [ ] **T6.2** 🧪 Complete the escape suite and write the instructions for users. Covers:
  FR-VER-001 – 003, SC-1.
- [ ] **T6.3** README and user guide (only what exists), with the known limits. Covers:
  NFR-DOC-001, NFR-DOC-002, NFR-SEC-007.
- [ ] **T6.4** Trace script in strict mode in CI. Covers: NFR-MNT-001.
- [ ] **T6.5** 👤 Two weeks of daily use, with a damage log. Covers: SC-3.
- [ ] **T6.6** 👤 Release checklist, then 0.1.0. Covers: NFR-COMP-001.
