# Coding Standards

Status: Approved by the owner 2026-11-07 · Date: 2026-11-07 ·
Sources: ADR-0002, ADR-0012, [architecture](../architecture/ARCHITECTURE.md), decisions D41–D43

> These rules apply to every line of code.

## 1. Language and tools

| Item | Rule | Source |
|---|---|---|
| Python | 3.12 or newer. Use only standard-library features available in 3.12 | ADR-0002 |
| Layout | `src/projectfence/`, laid out as in architecture § 12 | ADR-0002 |
| Packaging | `pyproject.toml`, hatchling build backend, dev setup with venv + pip | D43 |
| CLI | argparse | D41 |
| Format and lint | `ruff format` and `ruff check` | D42 |
| Types | `mypy --strict` on `src/`. No `Any` in a public signature without a comment explaining why | D42 |
| Tests | pytest (see [TESTING_STRATEGY.md](TESTING_STRATEGY.md)) | D42 |
| One check command | `make check` runs format check, lint, types and the unit and integration tests | — |
| Running the tool in docs | Only the `projectfence` command. Never `python -m projectfence`, which imports from the current folder first; if needed, `python -P -m` | D63 |

## 2. Structure

- Components and the direction of their dependencies follow architecture § 3. A feature component
  never imports `cli`.
- **Only `cli` writes to the terminal.** Other components return data or raise errors. Progress
  reaches `cli` through callbacks, not prints.
- **No global state**, except the resource tracker and the signal handlers in `system`.
- Keep functions small and pure where possible. Any code that touches files, processes or the
  network takes its paths and runners as parameters, so tests can pass fakes.

## 3. Errors

- One base class, `ProjectFenceError(message, fix, category)`, with the categories from
  architecture § 10. `cli` turns an error into the two-line message and the exit code
  (CLI_SPEC § 2).
- Never use a bare `except:`. Never swallow an error silently.
- An unexpected exception becomes exit 1: the two lines on the terminal, naming a private crash
  log. The crash log holds the exception types and code locations, never the messages.
- Cleanup errors are collected and reported, never dropped (exit 8).

## 4. Security rules in code

These turn the security model into rules a reviewer can check. A change that breaks one is
rejected.

| Rule | How |
|---|---|
| **No shell** (NFR-SEC-004) | Run external programs only through `system.run()`, with an argument list, a timeout, captured output and a minimal environment. Never use `shell=True`, `os.system`, `os.popen`, or a command built as a string. Put file names after `--`, or pass them NUL-separated. `tests/unit/test_no_shell.py` enforces this (T1.5). |
| **Hardened git** (architecture § 9) | Call git only through the `system` git wrapper, which disables system and global config, hooks, fsmonitor, pagers, external diff and text conversion. Never run git in a workspace without ProjectFence's own `--git-dir`. |
| **Workspace is untrusted** (NFR-SEC-008) | Read workspace paths only through `system.files`: `open_regular` and `read_regular` walk a path one name at a time with `O_NOFOLLOW`, and `scan` lists a tree without following links. Handle only regular files, folders and symlinks; never open a device, FIFO or socket. Never run anything from the workspace. Never use its `.git` |
| **Path containment** (NFR-SEC-005) | Before reading or writing on the host, resolve the path and check it with the single helper `system.paths.inside(root, path)`. No other code checks containment its own way. The check holds only when it is made, so the read or write itself goes through `system.files`, which refuses symlinks and `..` at use time |
| **Private files** (NFR-SEC-006) | Create files and folders through `system.files` helpers (`private_dir`, `create_private_file`, `write_atomic`) with mode 0600 or 0700. Never rely on the umask. Walk folders with file descriptors (`O_DIRECTORY` and `O_NOFOLLOW`, `dir_fd=`), refuse symlinks and folders owned by someone else, and set modes with `fchmod` (T1.3 review) |
| **Atomic records** | Write session records, journals and approvals with `system.files.write_atomic`: a temporary file in the same folder, `fsync`, then a rename |
| **Escape output** (FR-REV-007) | Every string that came from a workspace passes through `system.text.escape_untrusted()` before printing |
| **No secrets in logs** (FR-AUD-003) | Audit events take explicit fields: `audit.AuditLog.write` accepts only the fields of SESSION_SPEC § 6.2, refuses secret-looking field names and redacts secret-looking values. Never log a whole environment, file contents, or exception text that might contain them. Crash logs hold exception types and code locations only |
| **Fail closed** (NFR-SEC-003) | If any boundary setup step fails, raise, and do not start the sandbox. Never fall back to a weaker mode silently |
| **Runtime current folder** (FR-SBX-013) | Start `podman` with the session folder as the current folder, never the project |
| **No background git** (NFR-REL-005) | Every git call sets `gc.auto=0` and `maintenance.auto=false` |
| **No `git apply`** (T0.6, T5.3) | It converts content by the project's attributes, and git 2.43 crashes when `GIT_ATTR_SOURCE` is set. Apply writes the reviewed bytes itself (ADR-0005) |
| **Track before it exists** (NFR-REL-001) | Register a resource with the tracker before the call that creates it. A signal arriving in between must not leak it |

## 5. Style

- Names: `snake_case` for functions and modules, `PascalCase` for classes, `UPPER_CASE` for
  constants.
- Every public function has a docstring that says what it guarantees, especially the security
  ones.
- Use `pathlib.Path` for paths, `dataclasses` for internal data, and plain dictionaries only at
  I/O edges (JSON records, the audit log).
- Prefer explicit code over cleverness. A reviewer must be able to follow each security check
  line by line.

## 6. Dependencies

Every runtime dependency becomes part of what users must trust. A new runtime dependency needs an
ADR. A new development dependency needs a row in this table, with its reason, in the same change.

| Package | Kind | Why | Alternative rejected |
|---|---|---|---|
| PyYAML | Runtime | Parses `.projectfence.yaml` with `safe_load` (ADR-0007). The standard library has no YAML parser | Hand-written parser: risky. TOML: not the chosen format |
| hatchling | Build | Build backend (D43) | setuptools: more configuration for the same result |
| pytest | Dev | Tests (D42) | unittest: more boilerplate |
| pytest-cov | Dev | Coverage targets (TESTING_STRATEGY § 6) | — |
| ruff | Dev | Format and lint (D42) | black + flake8: two tools |
| mypy | Dev | Strict types (D42) | pyright: needs Node |
| types-PyYAML | Dev | Types for PyYAML under `mypy --strict` | — |
| build, twine | Release | Build the package and check its metadata, only in the release workflow | — |

Version rules:
- Runtime dependencies use a minimum version and no upper pin, unless a known break exists.
- Development tools are pinned in a constraints file, so `make check` gives the same results
  everywhere.
- Release tools (build, twine, hatchling and what they need) are pinned by version and hash in
  `.github/release-tools.txt`: they write what users install.
- GitHub actions are pinned to a full commit SHA, with the version in a comment.

## 7. Commits and changes

- One task per commit. The message is a short imperative summary with no type prefix
  (CONTRIBUTING § Commit messages), for example `Match policy patterns against parent folders`.
- Specs change in the same commit as code that changes behavior. A change of direction needs an
  ADR.
- Never commit secrets, real keys, machine-specific paths or host names. Test keys are obviously
  fake, for example `sk-ant-FAKE-FOR-TESTS`.
