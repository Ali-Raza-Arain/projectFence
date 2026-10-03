# Changelog

All notable changes to this project are documented here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and versions follow
[Semantic Versioning](https://semver.org/).

## [Unreleased]

### Added
- A CI workflow (T1.2) that runs `make check` on Ubuntu 24.04 with Python 3.12 for every push
  and pull request. Actions are pinned to commit SHAs, and it has read-only permissions.
- The package skeleton (T1.1). `projectfence --version` and `python -m projectfence --version`
  work. There are no commands yet.
- Development tooling: `make check` runs the ruff format and lint checks (including security
  rules), `mypy --strict` and pytest. The development tools are pinned in `constraints-dev.txt`.
- The planning and documentation pack: PRD, features, requirements, architecture, CLI, policy and
  session specs, ADR-0001 to ADR-0012, security model, risks, engineering docs, roadmap and task
  backlog.
- The M0 spike results: rootless Podman, a `--network=none` sandbox with a Unix-socket gateway,
  and a hardened git change set (ADR-0010, ADR-0011).
- Contributor rules (`CONTRIBUTING.md`, `SECURITY.md`) and the pull request template.
