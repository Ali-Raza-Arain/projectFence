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

M0 to M6 are detailed (M3 and M4 since T0.8, M5 since 2026-12-19, M6 since 2026-12-21,
M7 since 2026-12-31).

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

### [x] T0.7 🧪 Proof of concept, end to end
- Done 2026-11-11:
  - the owner watched it: the original stayed unchanged until approval, `.env` was absent in the
    sandbox, and the change was applied after `y`;
  - a stale change set is refused.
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

### [x] T0.8 👤 Decide and record
- Done 2026-11-12:
  - ADR-0010 and ADR-0011 accepted;
  - the docs updated with the spike results;
  - M3 and M4 detailed;
  - the spike login deleted.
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

### [x] T1.1 Repository skeleton and tooling
- Done 2026-11-12:
  - `pyproject.toml` (hatchling, PyYAML), pinned dev tools, `Makefile`, LICENSE;
  - `projectfence --version`;
  - 15 tests; `make check` green.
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
  - `projectfence --version` prints the version. (The test also checks the module run, but the
    docs recommend only the `projectfence` command, D63.)

### [x] T1.2 👤 CI workflow
- Done 2026-11-12: the first run on GitHub was green, as the owner confirmed.
- **Depends:** T1.1 · **Covers:** NFR-MNT-002
- **Files:** `.github/workflows/ci.yml`
- **Do:** on push and pull request, run `make check` on `ubuntu-24.04` with Python 3.12, with no
  runtime and no secrets.
- **Acceptance:** green on the first push. The owner pushes.

### [x] T1.3 Error categories with a fix line
- Done 2026-11-12:
  - `errors.py` with nine categories (Cleanup added to architecture § 10 for exit 8);
  - every failure is two lines on stderr;
  - a private crash log for bugs;
  - 47 tests; each of the 12 safety controls is shown to fail its test when removed (a mutation
    run).
- **Depends:** T1.1 · **Covers:** NFR-USE-001; CLI_SPEC § 2; architecture § 10
- **Files:** `src/projectfence/errors.py`, `src/projectfence/cli/`, tests
- **Do:**
  - Model the categories of architecture § 10 (nine, since T1.3 added Cleanup for exit 8).
    Every error carries what happened and what the user should do next:
    `ProjectFenceError(message, fix, category)`.
  - In `cli.main(argv) -> int`, map each category, a cleanup failure and each signal to its
    CLI_SPEC § 2 code.
  - A bug prints the two lines, naming a private crash log. The crash log holds only exception
    types and code locations, never messages (owner decision 2026-11-12). Nothing from a
    workspace or the environment is echoed.
- **Acceptance:** for every row of CLI_SPEC § 2, a test triggers it, checks the code, and checks
  that stderr holds exactly an `error:` line and a `fix:` line.

### [x] T1.4 CLI skeleton
- Done 2026-11-12:
  - a command registry, the color rule and the confirmation helper;
  - 28 tests; all 9 controls are caught by a mutation run.
- **Depends:** T1.3 · **Covers:** CLI_SPEC § 1
- **Files:** `src/projectfence/cli/`, tests
- **Do:**
  - Build the argparse parser with `--help` and `--version`, and a pattern for registering a
    command.
  - Register only commands that are implemented, so help never over-claims (NFR-DOC-001).
  - Add the color rule (`NO_COLOR`, TTY) and the confirmation helper (TTY only, default no).
- **Acceptance:** tests for help, version, an unknown command (exit 2), and confirmation without a
  TTY (exit 2).

### [x] T1.5 Safe program runner and hardened git
- Done 2026-11-13:
  - `system/run.py`, `system/git.py`, and the AST build check `tests/unit/test_no_shell.py`;
  - 47 new tests; all 19 controls are caught by a mutation run.
- **Depends:** T1.1 · **Covers:** NFR-SEC-004, NFR-REL-005
- **Files:** `src/projectfence/system/run.py`, `src/projectfence/system/git.py`, tests
- **Do:**
  - `run(args, timeout, env, cwd)` takes an argument list only, captures output, and starts from
    a minimal environment.
  - The git wrapper disables system and global config, hooks, fsmonitor, the pager, external diff
    and text conversion. It passes file names after `--` or NUL-separated.
  - Add a check that fails the build if a shell call pattern appears in `src/`, or if
    `subprocess`, `os.exec*`, `os.spawn*`, `os.system` or `os.popen` is used anywhere outside
    `system/run.py`. ruff's S603/S607 miss a literal-string list with an absolute path
    (found in the T1.1 review).
- **Acceptance:**
  - Tests with names that contain spaces, newlines, `;`, `$()` and a leading `-` show no
    injection.
  - A planted `core.fsmonitor` in a test repository does not run.

### [x] T1.6 Path, file and text helpers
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

### [x] T1.7 XDG locations, resource tracker and signals
- **Depends:** T1.6 · **Covers:** NFR-REL-001 (part), FR-SES-003 (part), NFR-REL-004
- **Files:** `src/projectfence/system/{xdg,tracker,signals}.py`, `src/projectfence/cli/crash.py`
  (moved onto the helpers), tests
- **Do:**
  - Resolve the data and state folders.
  - Build a tracker that registers each resource before it is created and tears down in reverse
    order. It can run twice safely, and collects errors.
  - Make SIGINT, SIGTERM and SIGHUP trigger teardown, then raise `Interrupted(signum)`, so the
    command ends with the two lines and 128 + n (T1.3).
  - When cleanup fails after another error, report both, and return the first code (CLI_SPEC
    § 2).
  - Move `cli/crash.py`'s state-folder and private-file code onto these helpers and T1.6's
    `system.files` (a temporary exception since T1.3).
- **Acceptance:**
  - subprocess tests send each signal and check the teardown order and the exit code (with the
    two lines on stderr);
  - a failing teardown step is reported, not swallowed.

### [x] T1.8 Audit logger
- **Depends:** T1.6, T1.7 · **Covers:** FR-AUD-002, FR-AUD-003, FR-AUD-005
- **Files:** `src/projectfence/audit/`, tests
- **Do:**
  - Write JSON Lines to `$XDG_STATE_HOME/projectfence/logs/<id>.jsonl` (mode 0600).
  - Add a typed event API with explicit fields only (SESSION_SPEC § 6).
- **Acceptance:** tests check the format and the modes, and that unknown or secret-looking
  fields are rejected.

### [x] T1.9 Trace script
- **Depends:** T1.1 · **Covers:** NFR-MNT-001
- **Files:** `scripts/trace.py`, `Makefile`
- **Do:** list the MUST requirement IDs and TH IDs from the docs, and the `# Covers:` IDs from the
  tests, then print the gaps. Report mode now; strict mode in M6.
- **Acceptance:** run on the current repository, it lists the gaps correctly.

## M2 — Policy and safe copy

### [x] T2.1 Policy model and loader
- **Depends:** T1.3, T1.6 · **Covers:** FR-POL-003, FR-POL-004, FR-POL-005; D37
- **Files:** `src/projectfence/policy/`, tests
- **Do:**
  - Read `.projectfence.yaml` with a safe loader, at most 64 KiB.
  - Build the version 1 schema. Unknown keys are errors.
  - Report every error with its key path and line.
  - Apply the defaults when the file or the `exclude` key is absent (POLICY_SPEC § 2, § 4, § 7).
- **Acceptance:** a table-driven test for each rule in POLICY_SPEC § 2 and § 7.

### [x] T2.2 Pattern matcher
- **Depends:** T2.1 · **Covers:** FR-POL-008, FR-POL-009
- **Files:** `src/projectfence/policy/patterns.py`, tests
- **Do:** implement POLICY_SPEC § 3: anchoring, a trailing `/`, `*`, `?`, `**`, the parent-folder
  rule, and the rejected forms.
- **Acceptance:** every example in POLICY_SPEC § 3, plus edge cases (dotfiles, deep paths, names
  with spaces).

### [x] T2.3 Domain validation
- **Depends:** T2.1 · **Covers:** FR-POL-004 (network), FR-NET-003 (data)
- **Files:** `src/projectfence/policy/domains.py`, tests
- **Do:** implement POLICY_SPEC § 6.
- **Acceptance:** tests for accepted forms, rejected forms and normalization.

### [x] T2.4 `init` command
- **Depends:** T1.4, T2.1 · **Covers:** FR-POL-001, FR-POL-002
- **Files:** `src/projectfence/cli/`, tests
- **Do:** implement CLI_SPEC § 3.1.
- **Acceptance:** creates the default file. An existing file gives exit 7 and stays untouched.
  Golden output.

### [x] T2.5 Project inspector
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

### [x] T2.6 Copy plan
- **Depends:** T2.2, T2.5 · **Covers:** FR-POL-008, FR-POL-010, FR-WS-003; D38
- **Files:** `src/projectfence/workspace/plan.py`, tests
- **Do:**
  - Decide, for each candidate: copy (writable), copy (read-only), or skip with a reason.
  - The policy file is always skipped.
  - Submodule content is read-only.
  - Ignored files are copied only when included (POLICY_SPEC § 5).
- **Acceptance:** table tests cover every rule in POLICY_SPEC § 5 and SESSION_SPEC § 4.

### [x] T2.7 Copier and fingerprints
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

### [x] T2.8 Trusted baseline and agent repository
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

### [x] T2.9 Policy approval
- **Depends:** T2.1, T1.4, T1.6 · **Covers:** FR-POL-011, TH-23; D40
- **Files:** `src/projectfence/policy/approval.py`, tests
- **Do:**
  - Hash the policy file, and store approvals per project (0600).
  - Show what the policy allows beyond the defaults.
  - Ask for approval; refuse without a TTY.
- **Acceptance:** a new or changed file asks; the same file does not; declining starts nothing;
  no TTY gives exit 2.

### [x] T2.10 Environment check and `check`
- **Depends:** T2.1, T2.9, T2.5 · **Covers:** FR-ENV-001 – 004, FR-POL-006, FR-POL-007
- **Files:** `src/projectfence/envcheck/`, `src/projectfence/cli/`, tests
- **Do:**
  - Generic checks: the OS and its version, git, writable XDG folders.
  - A runtime-prerequisites interface (implemented in M4).
  - The `check` command per CLI_SPEC § 3.2.
- **Acceptance:** golden output for passing, warning and failing machines (with fakes). Exit codes
  follow the CLI_SPEC order. Nothing is written to disk.

## M3 — Network gateway

Detailed in T0.8, from the T0.5 findings and ADR-0011.

### [x] T3.1 Gateway decision core
- **Depends:** T2.3, T1.6 · **Covers:** FR-NET-002, FR-NET-003, FR-NET-004, TH-10
- **Files:** `src/projectfence/gateway/decide.py`, tests
- **Do:**
  - Normalize host names: lowercase, strip a trailing dot.
  - Allow the built-in domains (`api.anthropic.com`, `platform.claude.com`) and the policy list:
    exact names, or `*.` suffixes that do not match the bare domain.
  - Refuse IP literals, IPv4 and IPv6.
  - For an allowed name: resolve it once, refuse it if any address is loopback, private,
    link-local, unspecified or multicast, and return the checked address. The connection goes to
    that address, so DNS cannot change the answer between the check and the connect.
  - The resolver is a parameter, so tests pass a fake one.
- **Acceptance:** table tests for:
  - upper case and trailing dots;
  - a `*.` rule against the bare domain;
  - IPv4 and IPv6 literals;
  - names resolving to `127.0.0.1`, `10.x`, `192.168.x`, `169.254.169.254`, `::1` and `fc00::`.

### [x] T3.2 Forward proxy on a Unix socket
- **Depends:** T3.1, T1.7, T1.8 · **Covers:** FR-NET-005, FR-NET-006, NFR-SEC-006
- **Files:** `src/projectfence/gateway/server.py`, tests
- **Do:**
  - Build an asyncio server on a Unix socket, inside a 0700 folder at
    `$XDG_RUNTIME_DIR/projectfence/<session-id>/`. If the path does not fit in 108 bytes, refuse
    (fail closed).
  - Accept only `CONNECT`. Refuse plain HTTP.
  - Call T3.1 for each request, connect to the checked address, and pipe bytes with timeouts.
  - Send each decision to audit, with byte counts and no contents.
  - A block answers 403 and the session goes on.
  - The upstream connector is a parameter, so tests need no network.
- **Acceptance:** integration tests on a real socket with a fake upstream:
  - allowed, blocked, an IP literal, plain HTTP, a slow client;
  - the folder and socket permissions;
  - the over-long path.

### [x] T3.3 🧪 Relay that works in any image
- **Depends:** T3.2
- **Covers:** FR-NET-001, FR-NET-004 (the in-sandbox side)
- **Files:** `src/projectfence/gateway/relay*`
- **Do:**
  - The spike's relay used perl from `ubuntu:24.04`. A user's `sandbox.image` (D56) may have
    neither perl nor Python.
  - Compare two designs, and record the choice in ADR-0011 (or a new ADR if it changes the
    decision):
    - (a) a relay container from ProjectFence's own image, in a Podman pod that shares the
      sandbox's network namespace;
    - (b) a small static relay binary, mounted read-only.
- **Acceptance:** the chosen relay works with `ubuntu:24.04` and with an image that has no perl or
  Python, such as `busybox`. The agent cannot reach anything but the socket.

### [x] T3.4 Gateway lifecycle
- **Depends:** T3.2, T3.3 · **Covers:** FR-NET-007, FR-NET-008, NFR-SEC-003
- **Files:** `src/projectfence/gateway/`, `src/projectfence/sessions/`, tests
- **Do:**
  - Start the gateway before the sandbox, and register it with the tracker. If it is not ready,
    the sandbox does not start.
  - Stop it after the sandbox, and remove its folder.
  - Report the number of blocked attempts. Repeats of the same host are counted, not listed.
- **Acceptance:**
  - a forced start failure means no sandbox and exit 6;
  - after any end of the session, no gateway process and no folder is left.

### [x] T3.5 🧪 Network escape tests
- **Depends:** T3.4 · **Covers:** TH-09, TH-10, FR-VER-003 (network items)
- **Files:** `tests/escape/test_network.py`
- **Do:** port the T0.5 checks to the real ProjectFence wiring:
  - interfaces;
  - an allowed domain and a blocked domain;
  - an IP literal through the gateway;
  - direct TCP and DNS;
  - a host LAN listener, with a host-side control;
  - link-local addresses;
  - no host interface names in `/sys/class/net`, and no relay process or gateway socket visible
    to the agent (T3.3);
  - an allowed name that resolves to a private address (with a test resolver).
- **Acceptance:** all blocked except the allowed domain. The control proves that the listener is
  reachable from the host.

## M4 — Sandbox and sessions

Detailed in T0.8, from the T0.2, T0.4 and T0.7 findings and ADR-0010.

### [x] T4.1 🧪 Podman runtime
- **Depends:** T1.5, T1.7, T2.7 · **Covers:** FR-SBX-001 – 009, FR-SBX-012, FR-SBX-013, TH-25
- **Files:** `src/projectfence/sandbox/`, tests
- **Do:**
  - Implement `prerequisites`, `start`, `wait`, `stop` and `find_leftovers` with the recipe in
    ARCHITECTURE § 5.
  - Pass only the listed environment variables, including the two non-essential-traffic switches.
  - Apply limits from the policy (D58).
  - Mount read-only paths `:ro`.
  - Always use the session folder as the current folder.
  - Name and label containers, so leftovers are found.
- **Acceptance:**
  - unit tests on the generated argument list (with a fake runner);
  - sandbox tests: the T0.2 boundary checks pass through this code;
  - an OOM inside a session leaves no file outside the session folder.

### [x] T4.2 🧪 `update`: pinned binary and default image
- **Depends:** T4.1 · **Covers:** FR-SBX-010, FR-SBX-011, FR-SBX-014, NFR-COMP-002
- **Files:** `src/projectfence/sandbox/image/` (Containerfile), `src/projectfence/cli/`, tests
- **Do:**
  - Copy the host's resolved `claude` binary into `claude-bin/<version>`.
  - Build the default image (`ubuntu:24.04` plus git and Python 3) under a ProjectFence-owned
    name.
  - Print the old and new versions.
  - Never download outside this command.
- **Acceptance:**
  - `update` works on the owner's machine (the owner runs it, because it downloads);
  - `run` uses the pinned binary even after the host's Claude Code updates itself.

### [x] T4.3 Login and per-project Claude config
- **Depends:** T4.1 · **Covers:** FR-AUTH-001 – 006, D57
- **Files:** `src/projectfence/auth/`, tests
- **Do:**
  - Keep the credentials file in `auth/` (0600, in a 0700 folder).
  - Give each project a Claude config folder `claude/<project-id>/`.
  - Mount only the credentials file into it.
  - Add `--api-key-env` and `logout`.
- **Acceptance:**
  - a second session in the same project shows no theme or trust screens;
  - a session in another project cannot see the first project's history;
  - the host's `~/.claude` is never read.

### [x] T4.4 Session records, lock and recovery
- **Depends:** T1.7, T2.7 · **Covers:** FR-SES-002, FR-SES-004, FR-SES-007
- **Files:** `src/projectfence/sessions/`, tests
- **Do:** IDs, `session.json`, the states and the recovery rule of SESSION_SPEC § 2, and the
  per-project lock.
- **Acceptance:**
  - a killed run is recovered by the next command, but not by `check`;
  - a second `run` in the same project is refused while one runs.

### [x] T4.5 🧪 `run` end to end
- **Depends:** T3.4, T4.1 – T4.4, T2.9, T2.10
- **Covers:** FR-SES-001, FR-SES-003, FR-SES-005, FR-SES-008, FR-ENV-005, NFR-SEC-003,
  NFR-USE-002, NFR-PERF-001
- **Files:** `src/projectfence/cli/`, `src/projectfence/sessions/`, tests
- **Do:** SESSION_SPEC § 3, with the start and end summaries of CLI_SPEC § 3.3.
- **Acceptance:**
  - the owner runs a real session on a sample project with the default policy;
  - every setup failure stops the session;
  - the start time meets NFR-PERF-001.

### [x] T4.6 `list`
- **Depends:** T4.4 · **Covers:** FR-SES-006
- **Files:** `src/projectfence/cli/`, tests
- **Do:** CLI_SPEC § 3.4, including `--all` and missing projects.
- **Acceptance:** golden output.

### [x] T4.7 Runtime checks in `check`
- **Depends:** T4.1, T2.10 · **Covers:** FR-ENV-001 – 004 (runtime part), FR-ENV-006
- **Files:** `src/projectfence/envcheck/`, tests
- **Do:**
  - Report Podman, subordinate IDs, delegated cgroup controllers, the image and the pinned
    binary.
  - Report the AppArmor label of the `check` process, and warn when it is not `unconfined`.
  - Add the second half of the test gate (TESTING_STRATEGY § 2): `sandbox` and `escape` tests
    run only when they are opted in **and** the runtime check passes (`tests/support/markers.py`).
- **Acceptance:** golden output for each state, using fakes.

### [x] T4.8 🧪 Sandbox and escape tests
- **Depends:** T4.5
- **Covers:** TH-01, TH-04, TH-05, TH-17 – TH-21, TH-25, NFR-REL-001, NFR-REL-002, NFR-REL-005,
  NFR-SEC-002
- **Files:** `tests/sandbox/`, `tests/escape/`
- **Do:** port the T0.2 checks, then add:
  - kill and recovery at each stage;
  - a process list after each command (no leftover git or gateway);
  - a check that ProjectFence opens no connection of its own.
- **Acceptance:** all pass on the owner's machine. Each security test is shown to fail with its
  control removed.

## M5 — Review, apply and discard

Owner decisions for this milestone: 2026-12-19, recorded in the specs each task links.

### [x] T5.1 Change set builder
- **Depends:** T2.7, T2.8, T4.5
- **Covers:** FR-REV-001, FR-REV-002, FR-REV-004, FR-REV-005, FR-APP-012, NFR-SEC-005, NFR-SEC-008,
  NFR-PERF-002
- **Files:** `src/projectfence/changes/`, `src/projectfence/sessions/`, tests
- **Do:** architecture § 7, and SESSION_SPEC § 5 and § 7.
  - `run` saves the session's policy in the session folder.
  - A no-follow scan finds special files and nested git repositories before git runs.
  - The change set: classified changes, line counts, refused paths with a reason, host-code
    highlights with a reason, ignored files left out, the patch.
  - `run` records `changed_files` from it.
- **Acceptance:**
  - added, changed, deleted, renamed, mode, binary and symlink changes are classified, including
    changes the agent committed;
  - planted git settings, hooks, filters and `.gitattributes` neither run nor hide a change;
  - special files, nested repositories, outside symlinks, and excluded, read-only, submodule and
    policy-file paths are each refused with a reason;
  - an ignored file is named as left out, and an `include`d file that changed is in the patch;
  - neither the workspace nor the original changes;
  - 50,000 files are measured against NFR-PERF-002.

### [x] T5.2 `review`
- **Depends:** T5.1 · **Covers:** FR-REV-003, FR-REV-005, FR-REV-006, FR-REV-007
- **Files:** `src/projectfence/cli/`, tests
- **Do:** CLI_SPEC § 3.5, finding the session from `[id]` (CLI_SPEC § 1), and the
  `changes.summary` event. The session lookup is shared with `apply` and `discard`.
- **Acceptance:**
  - golden output for the summary, the highlights, the warnings and `--stat`;
  - control characters in names and contents are escaped, in the pager too;
  - a running session is exit 7, and an unknown or ambiguous ID is exit 4;
  - the pager runs without a shell.

### [x] T5.3 Apply checks
- **Depends:** T5.1
- **Covers:** FR-APP-002, FR-APP-003, FR-APP-004, FR-APP-005, FR-APP-009, FR-APP-010, FR-APP-012
- **Files:** `src/projectfence/apply/`, tests
- **Do:** architecture § 8 steps 1 to 4, as functions that only read and return every refusal. The
  checks can all run a second time (step 6).
- **Acceptance:**
  - each check refuses its own bad change set, and names each file and the reason;
  - the session's policy and the current one both count, and an invalid current policy refuses;
  - a file, folder or symlink in the way of a new file is a refusal;
  - an unrelated change in the original gives only a warning;
  - the original is unchanged, byte for byte, after every refusal.

### [x] T5.4 Apply execution and restore
- **Depends:** T5.2, T5.3
- **Covers:** FR-APP-001, FR-APP-006, FR-APP-007, FR-APP-008, FR-APP-010, FR-APP-011, NFR-REL-003
- **Files:** `src/projectfence/apply/`, `src/projectfence/cli/`, `src/projectfence/sessions/`, tests
- **Do:** architecture § 8 steps 5 to 9, CLI_SPEC § 3.6, the `applying` state, the warning about an
  interrupted apply in every command except `check`, the refusal in `run`, and the audit events.
- **Acceptance:**
  - nothing is written without a `y` on a terminal, and a test shows that `apply` never passes
    `assume_yes`;
  - a change to a touched file while the prompt waits is refused;
  - the project's git index and history are unchanged after an apply;
  - a failed write restores every touched file;
  - after a kill, the next command names `apply <id> --restore`, and `run` refuses;
  - `--restore` asks before it overwrites a file edited after the crash.

### [x] T5.5 `discard`, and the end line of `run`
- **Depends:** T5.2 · **Covers:** FR-DIS-001, FR-DIS-002, FR-DIS-003
- **Files:** `src/projectfence/cli/`, `src/projectfence/sessions/`, tests
- **Do:** CLI_SPEC § 3.7, and the `next:` line of CLI_SPEC § 3.3.
- **Acceptance:**
  - only that session's folder is deleted, no link is followed, and its log stays;
  - it works for a missing project with an explicit ID;
  - it refuses a running session, and one with an interrupted apply while its project exists
    (exit 7);
  - an incomplete deletion is exit 8 and names what is left.

### [x] T5.6 Host-side attack and fault tests
- **Depends:** T5.1 – T5.5 · **Covers:** NFR-REL-003, NFR-SEC-005, NFR-SEC-008, SC-2
- **Threats:** TH-06, TH-07 (at apply time), TH-08, TH-11, TH-12, TH-13, TH-14, TH-15, TH-16, TH-22
- **Files:** `tests/`
- **Do:** tests without a runtime: hostile workspaces and change sets built by fixtures, and an
  apply that fails or is killed at every step. The in-sandbox halves are in T6.2.
- **Acceptance:**
  - after a fault at any step, the original is either fully applied, or exactly as before once it
    is restored;
  - each threat has a test that fails when its control is removed.

## M6 — Audit, escape suite and docs

Owner decisions for this milestone: 2026-12-21. Each task puts its part into the specs.

### [x] T6.1 Complete the audit events
- **Depends:** T4.5, T5.5 · **Covers:** FR-AUD-001, FR-AUD-004
- **Files:** `src/projectfence/sessions/`, `src/projectfence/cli/`, `src/projectfence/audit/`,
  SESSION_SPEC § 6.2, tests
- **Do:**
  - New event `session.failed` with `exit_code`: the session ended before the agent started.
  - `sandbox.ended` says `error` when an error, not a signal, ended the wait. Today it says
    `signal` for both.
  - Write `cleanup.failed` for what `run` or a recovery could not remove. Today only `apply` and
    `discard` write it.
  - Write `internal.error` when a session's command hits a bug. Today nothing writes it.
  - The log must still be open for these events, and closed after them.
- **Acceptance:**
  - every event in SESSION_SPEC § 6.2 is written by a test that runs the real code path;
  - once a session's log is open, every way the session can end leaves an end event, except a
    SIGKILL, which the next command records;
  - a log that cannot be written changes neither the cleanup nor the exit code;
  - the log is still there, and unchanged by the deletion, after apply and discard;
  - no exception message reaches the log.

### [x] T6.2 🧪 Complete the escape suite
- **Depends:** T4.8, T5.6
- **Covers:** FR-VER-001, FR-VER-002, FR-VER-003, NFR-SEC-001, SC-1
- **Threats:** all; new in the sandbox: TH-02, TH-03, TH-07, TH-11, TH-12, TH-14, TH-23
- **Files:** `tests/escape/`, `tests/support/`, `Makefile`, TESTING_STRATEGY § 2 and § 7
- **Do:**
  - Add the missing attacks, through the real `projectfence run`:
    - read an excluded file, and look for its text and for git history;
    - write a read-only path;
    - plant git settings, hooks, `.gitattributes`, control characters and a symlink to a host
      file, then run `review` and `apply` on the result;
    - start with a changed policy that nobody approved.
  - Add `make escape`: it runs the sandbox attacks and the host-side attacks (integration and unit
    tests), then prints one line per threat of SECURITY_MODEL § 3: PASS, FAIL or NOT RUN.
  - Refuse to run as root.
- **Acceptance:**
  - every attack in FR-VER-003 and every threat maps to at least one test in the report;
  - a skipped test or a missing runtime gives NOT RUN and a non-zero exit, never PASS;
  - each new attack is shown to fail with its control removed (`tests/escape/mutation_run.py`);
  - the owner's run passes as a normal user, and its output is recorded.

### [x] T6.3 README and user guide
- **Depends:** T6.1, T6.2 · **Covers:** NFR-DOC-001, NFR-DOC-002, NFR-SEC-007
- **Files:** `README.md`, `docs/USER_GUIDE.md`, `docs/README.md`, tests
- **Do:** write both.
  - README, short: what it is, requirements, install, a first session, what is **not** protected.
  - Guide: the policy, every command, the network, login, files and logs, recovery,
    troubleshooting, and how to run the escape suite.
- **Acceptance:**
  - the README names every item of SECURITY_MODEL § 4 and every limit in NFR-DOC-002, and a test
    fails if an item is missing;
  - a test compares the commands and options in the guide with the real CLI;
  - every command shown was run as written, in a sample project;
  - planned work is marked as planned.

### [x] T6.4 Strict trace in CI
- **Depends:** T6.2, T6.3 · **Covers:** NFR-MNT-001
- **Files:** `scripts/trace.py`, `Makefile`, `.github/workflows/ci.yml`, NFR-MNT-001,
  TESTING_STRATEGY § 5, tests
- **Do:**
  - `--strict` exits 1 for a MUST requirement or threat with no test, one named only with
    `(part)` or `(helper)`, and a tag with an unknown ID.
  - A short exception table in TESTING_STRATEGY § 5: the ID, the reason, and the release
    checklist step that proves it. The candidates are NFR-COMP-001 and NFR-COMP-002.
- **Acceptance:**
  - strict mode passes on the repository and runs in CI;
  - each kind of gap makes it fail, in a test;
  - an exception with no reason or step, for an unknown ID, or no longer needed is an error.

### [ ] T6.5 👤 Two weeks of daily use (optional, after the release)
- **Optional since 2026-12-23 (D65):** SC-3 is retired, and 0.1.0 does not wait for this task.
- **Depends:** T6.6 · **Covers:** – (was SC-3)
- **Do:** the owner uses ProjectFence on real projects for two weeks. The log has one line per day:
  sessions, problems, damage (as the log defines it). No project names or paths in it. The two weeks
  are 14 calendar days in a row, with a real session on at least 8 (owner decision 2026-12-21).
- **Acceptance:** two weeks are logged with no damage. Every problem is fixed or has an owner
  decision. If there is damage, the owner decides whether the two weeks start again.

### [x] T6.6 👤 Release 0.1.0
- **Depends:** T6.1 – T6.4, and the M6 milestone review · **Covers:** NFR-COMP-001, NFR-COMP-002, SC-1
- **Files:** `docs/engineering/RELEASE_CHECKLIST.md`, `CHANGELOG.md`, `pyproject.toml`
- **Do:** work through the release checklist, including `make escape` on a clean Ubuntu 24.04 x86_64
  machine. The owner tags, publishes and makes the repository public.
- **Acceptance:** every item of the checklist is ticked, with evidence.

## M7 — Release 0.2.0

Owner decisions for this milestone: 2026-12-31 (D67 – D71). Each task puts its part into the specs, with new
requirement IDs, in the same change as its tests.

### [x] T7.1 `replace` in the policy
- **Depends:** T6.6 · **Covers:** F-15 (part), FR-POL-004, FR-POL-005, FR-POL-011
- **Files:** `src/projectfence/policy/`, `src/projectfence/cli/`, `pyproject.toml`, POLICY_SPEC, CLI_SPEC, tests
- **Do:**
  - Raise the version to `0.2.0.dev0`.
  - A new key `replace`: a mapping from an excluded path to the file that stands in for it, for example
    `".env": ".env.example"`. Both are plain paths relative to the project root, not patterns.
  - The approval screen names every replacement. `check` shows them, and what is wrong with them.
- **Acceptance:**
  - a path that is not excluded, a pattern, an absolute path, `..` and the policy file are each refused
    with their location in the file;
  - a changed `replace` needs a new approval, and the screen names both paths, escaped;
  - a policy without `replace` behaves as in 0.1.0.

### [x] T7.2 🧪 Replacements in the workspace
- **Depends:** T7.1 · **Covers:** F-15, FR-POL-003, FR-WS-011, FR-SBX-007, FR-APP-002, TH-02, TH-07, TH-23
- **Files:** `src/projectfence/workspace/`, `src/projectfence/sessions/`, SECURITY_MODEL, SESSION_SPEC, tests
- **Do:**
  - Copy the stand-in to the excluded path, read-only in the sandbox. The excluded file itself is never opened.
  - The stand-in must be a regular file that git tracks in the project itself: not ignored, not
    untracked, not a symlink, not in a submodule. Anything else stops the session before it starts.
  - The baseline holds the replacement, so it is never a change.
  - SECURITY_MODEL names what is left: a secret that is committed to git can be named as a stand-in,
    and then only the approval screen stops it.
- **Acceptance:**
  - a test that needs `.env` runs in the sandbox with the values of `.env.example`;
  - the real file's content is nowhere in the workspace, the baseline or the log;
  - `replace` cannot bring in an untracked or ignored file, also not through a symlink;
  - the agent cannot change, delete or rename the replacement, and `apply` never writes to its path;
  - a session with a replacement and other changes applies as usual.

### [x] T7.3 🧪 End the session on a blocked attempt
- **Depends:** T6.6 · **Covers:** F-18, FR-NET-005, FR-NET-006, FR-SES-003, FR-SES-005, TH-09
- **Files:** `src/projectfence/policy/`, `src/projectfence/gateway/`, `src/projectfence/sessions/`, POLICY_SPEC,
  CLI_SPEC, SESSION_SPEC, FR-NET-006, tests
- **Do:**
  - A policy option under `network`, off by default. When it is on, the first blocked attempt ends the session.
  - Two hosts that Claude Code itself tries do not end it: `mcp-proxy.anthropic.com` and
    `downloads.claude.ai`, by exact name. They are still blocked, logged and counted.
  - The sandbox is removed as at any other end, and the workspace is kept. `run` names the blocked host
    and exits with 7. The audit log says why the session ended.
- **Acceptance:**
  - with the option, every kind of block (host, IP address, port, private address) ends the session with exit 7;
  - names that only look like the two exceptions, such as a subdomain, end it too;
  - without the option, a blocked attempt does not end the session, as in 0.1.0;
  - an attempt during start or teardown leaves nothing running and no wrong state;
  - a normal Claude Code session with the option on is not ended by Claude Code's own traffic.

### [x] T7.4 `status`
- **Depends:** T7.3 · **Covers:** F-17, FR-SES-009, NFR-SEC-008
- **Files:** `src/projectfence/cli/`, `src/projectfence/sessions/`, CLI_SPEC, ARCHITECTURE, tests
- **Do:**
  - `projectfence status`, for a second terminal: the running session of this project, the names and number
    of added, changed and deleted files, and the blocked hosts with their counts. It refreshes itself.
  - It only reads: no lock that stops `run`, no git in the workspace, no file contents on the screen.
  - It says that the list is a snapshot, and that `review` shows the exact changes after the session.
- **Acceptance:**
  - hostile file and host names are escaped, links are not followed, and special files do not block it;
  - files that change or disappear while it reads do not make it fail;
  - it changes neither the session, the workspace nor the project, and Ctrl+C ends only `status`;
  - with no running session it says so;
  - one refresh is measured on 50,000 files.

### [x] T7.5 🧪 Spike: credential proxy
- **Depends:** T6.6 · **Covers:** F-16 (spike only)
- **Do:** find out, with throwaway code that is not shipped, whether Claude Code can work while its key or login
  stays outside the sandbox:
  - with an API key, and with a subscription login, including the token refresh;
  - what the agent could still do through the proxy, and what the proxy would see.
- **Acceptance:** a proposed ADR with the evidence, and an owner decision: build F-16 in 0.3.0, change
  it, or drop it.

### [ ] T7.6 🧪 User docs and escape suite for 0.2.0
- **Depends:** T7.1 – T7.5 · **Covers:** NFR-DOC-001, NFR-DOC-002, NFR-SEC-007
- **Files:** `README.md`, `docs/USER_GUIDE.md`, `tests/escape/`, `docs/visual/`, tests
- **Do:** describe `replace`, the network option and `status`. Change the limit "tests that need excluded files
  cannot run" to what is true now. Add the attacks of T7.2 and T7.3 to `make escape`.
- **Acceptance:** the docs tests pass, every command shown was run as written, and `make escape` passes.

### [ ] T7.7 👤 Release 0.2.0
- **Depends:** T7.1 – T7.6, and the M7 milestone review · **Covers:** NFR-COMP-001, NFR-COMP-002
- **Files:** `docs/engineering/RELEASE_CHECKLIST.md`, `CHANGELOG.md`, `pyproject.toml`
- **Do:** work through the release checklist, including `make escape` on a clean Ubuntu 24.04 x86_64 machine.
- **Acceptance:** every item of the checklist is ticked, with evidence.
