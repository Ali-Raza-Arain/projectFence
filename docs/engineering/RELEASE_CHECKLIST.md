# Release Checklist

Status: Approved by the owner 2026-11-07 · Date: 2026-11-07 ·
Sources: [PRD § 14](../PRD.md#14-release-criteria), D15, D24, ADR-0002

Only the owner tags, publishes, or makes the repository public (the steps marked 👤).

## 1. Before the release

**Scope and proof**
- [ ] Every Must feature in `docs/FEATURES.md` has status Implemented.
- [ ] SC-1, NFR-COMP-001: `make escape` passes for every threat on a **clean** Ubuntu 24.04 x86_64 machine. The output is
      saved in the release notes folder.
- [ ] SC-2: the stale-patch test passes.
- [ ] SC-3: the owner's two-week daily-use log shows no damage (PRD § 10).
- [ ] `make check` and `make trace` are green: every MUST requirement and threat has a test, or an
      exception (TESTING_STRATEGY § 5) whose step below or above is ticked.
- [ ] The performance targets (NFR-PERF-001, NFR-PERF-002) are set and met.

**Honesty of the docs** (NFR-DOC-001, NFR-DOC-002, NFR-SEC-007)
- [ ] The README and `docs/USER_GUIDE.md` describe only implemented behavior
      (`tests/unit/test_user_docs.py` compares commands, options, exit codes and limits).
- [ ] The README lists every item in SECURITY_MODEL § 4 (what is not protected), plus the known
      limits in NFR-DOC-002.
- [ ] The security model, the risks and the ADR index are current.
- [ ] The tested Claude Code version is recorded (NFR-COMP-002).
- [ ] The competitive landscape in the PRD (§ 13) has been checked again.

**Repository hygiene**
- [ ] `LICENSE` is Apache-2.0, and `pyproject.toml` says the same (D15).
- [ ] No secrets, real keys, personal paths or host names in the repository. Run a secret scan and
      record its result.
- [ ] `CHANGELOG.md` has the release section, and the version is bumped in one place.

**Package** (ADR-0002)
- [ ] The sdist and wheel build cleanly, and their contents have been checked: no tests'
      secrets, and only the files that `pyproject.toml` lists.
- [ ] In a fresh environment, `pipx install <wheel>`, then `projectfence --version`,
      `projectfence check` and one real session work.

**Name** (D24)
- [ ] 👤 The trademark check for "ProjectFence" is done. PyPI and GitHub were checked again (first
      checked 2026-11-07, D53).

## 2. Release (👤 owner only)

- [ ] 👤 Tag the release.
- [ ] 👤 Publish the package.
- [ ] 👤 For the first public release: make the repository public (D15).

## 3. After the release

- [ ] Install from the package index on a clean machine, and run `projectfence check`.
- [ ] Open the next `Unreleased` section in `CHANGELOG.md`.
- [ ] Review `docs/planning/RISKS.md`, and close or add risks.
