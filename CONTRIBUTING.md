# Contributing to ProjectFence

Thank you for helping. ProjectFence is a security tool. A boundary that holds matters more than
any feature, and honesty about what is not protected matters more than polish.

> **Status:** early development. 0.1.0 is the first release.

Everyone taking part follows the [code of conduct](CODE_OF_CONDUCT.md).

## Development setup

```bash
git clone https://github.com/Ali-Raza-Arain/projectFence.git
cd projectFence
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

**How a pull request is accepted.** The maintainer reviews it and adds an accepted change to `main` as
a commit of their own, with a `Co-authored-by` line that credits you by the name and address in your
commits. The pull request is then closed with a link to that commit. GitHub shows it as closed, not
merged, but your change is in. If you do not want your address there, use your GitHub `noreply`
address in your commits.

## Commit messages

A short summary in the imperative mood, with no type prefix (no `feat:`, `fix:` and the like).
Add a body when the reason for the change is not obvious from the summary.

```
Reject '..' segments in policy patterns
Restore the backup when a write fails during apply
Check that a planted core.fsmonitor never runs on the host
Accept ADR-0010, the sandbox runtime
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
- Leave a sandbox, a process or the gateway running after a session ends, or remove a resource
  that ProjectFence did not record itself.
- Need root.
- Add a security test that was never shown to fail with its control removed.

## Security-sensitive code

Anything in `sandbox/`, `gateway/`, `changes/`, `apply/`, `workspace/`, `policy/`, `auth/` or
`system/` under `src/projectfence/` is security-sensitive. A change there is reviewed against
[SECURITY_MODEL.md](docs/security/SECURITY_MODEL.md) and
[CODING_STANDARDS § 4](docs/engineering/CODING_STANDARDS.md), and every control it adds or
changes has a test that fails when the control is removed.

## Architecture decisions

Significant changes need an ADR: a new boundary, a change to apply, a new runtime dependency, or
a change to the CLI, policy or log format. Copy
[docs/adr/0000-template.md](docs/adr/0000-template.md).

## Security issues

Do not open public issues for vulnerabilities. See [SECURITY.md](SECURITY.md).
