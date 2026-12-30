# Release Checklist

Status: Approved by the owner 2026-11-07 · Date: 2026-11-07 ·
Sources: [PRD § 14](../PRD.md#14-release-criteria), D15, D24, ADR-0002

Only the owner tags, publishes, or makes the repository public (the steps marked 👤).

## 1. Before the release

**Scope and proof**
- [ ] Every Must feature in `docs/FEATURES.md` has status Implemented.
- [ ] SC-1, NFR-COMP-001: `make escape` passes for every threat on a **clean** Ubuntu 24.04 x86_64 machine. The output is
      saved in `docs/releases/<version>/escape.txt`, without user names or personal paths.
- [ ] SC-2: the stale-patch test passes.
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
- [ ] For the first release: PyPI and GitHub were checked again for the name (first checked
      2026-11-07, D53). A search of the trademark registers is not part of the release (D66).

## 2. Release (👤 owner only)

- [ ] 👤 The dry run is green on the commit to release: start the `release` workflow
      (`.github/workflows/release.yml`) by hand. It runs everything below except the upload.
- [ ] 👤 Tag the release: `v<version>`, the same version as in `pyproject.toml`. The workflow runs
      the checks of CI, builds the sdist and the wheel with tools pinned by hash
      (`.github/release-tools.txt`), lists what is in them, installs the wheel and starts it.
- [ ] 👤 Publish the package: read the file list in the `verify` job, then approve the `pypi`
      deployment. The upload uses Trusted Publishing, so no PyPI token is stored. A published
      version can never be replaced, only followed by a new one.
- [ ] 👤 For the first public release: make the repository public (D15).

## 3. After the release

- [ ] 👤 Create the GitHub Release for the tag, with the version's section of `CHANGELOG.md` as its notes.
- [ ] Install from the package index on a clean machine, and run `projectfence check`.
- [ ] Open the next `Unreleased` section in `CHANGELOG.md`.
- [ ] Review `docs/planning/RISKS.md`, and close or add risks.
