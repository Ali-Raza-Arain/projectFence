# Contributing to ProjectFence

Thank you for helping. ProjectFence is a security tool. A boundary that holds matters more than
any feature, and honesty about what is not protected matters more than polish.

> **Status:** early development. The setup below works since T1.1; `review`, `apply` and `discard` do not exist yet.

## Development setup

```bash
git clone <repository URL>
cd projectfence
make install     # creates .venv and installs the pinned dev tools from constraints-dev.txt
make check
```

Requirements: Ubuntu 24.04 (x86_64), Python 3.12 or newer, git. Sandbox and escape tests also need
Podman, the runtime chosen in ADR-0010.

## Workflow

1. Pick a task from [docs/planning/TASKS.md](docs/planning/TASKS.md). For anything not listed,
   open an issue first.
2. Create a branch: `feat/<task-id>-short-name` or `fix/<short-name>`.
3. One task per pull request. Keep it small.
4. Write tests first for pure logic. Use the approach for each kind of work in
   [TESTING_STRATEGY § 3](docs/engineering/TESTING_STRATEGY.md#3-approach-by-kind-of-work).
5. Run `make check`. If you touched the sandbox or gateway, also run the sandbox tests:
   `PROJECTFENCE_SANDBOX_TESTS=1 pytest -m sandbox`.
6. In the same pull request, update:
   - the spec, if behavior changed;
   - the status in `docs/FEATURES.md`;
   - the checkbox in `docs/planning/TASKS.md`;
   - `CHANGELOG.md` (Unreleased).
7. Open the pull request with the template checklist.

## Commit messages

Use [Conventional Commits](https://www.conventionalcommits.org/), and name the task:

```
feat(policy): reject '..' segments in patterns (T2.2)
fix(apply): restore backup when a write fails (T5.4)
test(escape): planted core.fsmonitor never runs on the host (T5.6)
docs(adr): accept ADR-0010 sandbox runtime (T0.8)
```

## Tests

| Marker | Needs | Runs in CI |
|---|---|---|
| (none): unit, integration | git and a temporary folder | yes |
| `sandbox` | the chosen runtime on Ubuntu 24.04 | no; run locally |
| `escape` | the chosen runtime | no; run locally and before every release |

Sandbox and escape tests are skipped unless `PROJECTFENCE_SANDBOX_TESTS=1` is set. **No test ever
needs root.**

## Things a pull request must never do

- Expose anything new to the sandbox (a mount, an environment variable, a socket, a domain)
  without updating `SECURITY_MODEL.md` and adding an escape test.
- Run, trust or follow anything from a workspace on the host: its `.git`, settings, hooks,
  `.gitattributes` or links.
- Write to the original project outside an approved apply.
- Use `shell=True`, `os.system`, or a command built as a string.
- Add a fallback that starts a session when a boundary failed to set up.
- Put real secrets, tokens, host names or personal paths in code, fixtures, logs or commits.
- Claim support for a platform or a Claude Code version that has not been tested.

## Architecture decisions

Significant changes need an ADR: a new boundary, a change to apply, a new runtime dependency, or
a change to the CLI, policy or log format. Copy
[docs/adr/0000-template.md](docs/adr/0000-template.md).

## Security issues

Do not open public issues for vulnerabilities. See [SECURITY.md](SECURITY.md).
