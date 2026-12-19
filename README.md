# ProjectFence

> **Status: early development, not released.** Sessions run (`init`, `check`, `run`, `list`, `logout`
> and `update`), and the agent's changes can be reviewed and applied (`review`, `apply`). `discard`
> does not exist yet, so an unwanted session stays in its kept workspace. The design documents describe what is planned.

ProjectFence is a planned local command-line tool for Linux. It will run Claude
Code on a protected copy of your project:

- **Files you mark as secret never enter the sandbox.** Common ones (`.env`, keys, `secrets/`)
  are excluded by default.
- **The agent cannot see your home folder, your host credentials or your original project.** Its
  only credential is the Claude login you give it.
- **The agent can reach only the Anthropic API and the domains you list.**
- **Changes come back as one patch.** You review it, and it is applied only after you approve and
  only if the files it touches have not changed in the meantime.

The goal: even when the agent makes a mistake, your original project stays intact and the files
you mark as secret stay out of its reach. What is **not** protected is listed in the security
model.

## What exists today

- The complete specification: [docs/README.md](docs/README.md).
- The security model, including what will **not** be protected:
  [docs/security/SECURITY_MODEL.md](docs/security/SECURITY_MODEL.md).
- The roadmap: [docs/ROADMAP.md](docs/ROADMAP.md). The first release, 0.1.0, is planned after
  the MVP is built and has been used daily for two weeks.

## Planned platform

Ubuntu 24.04 on x86_64, Python 3.12 or newer, and Claude Code. Other platforms are not planned
for 0.1.0.

## Contributing and security

- How to work on it: [CONTRIBUTING.md](CONTRIBUTING.md).
- Reporting vulnerabilities: [SECURITY.md](SECURITY.md).

## License

Apache-2.0. See [LICENSE](LICENSE).
