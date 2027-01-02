# Changelog

All notable changes to this project are documented here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and versions follow
[Semantic Versioning](https://semver.org/).

## [Unreleased]

## [0.2.0] - 2027-01-02

Tested with Claude Code 2.1.357 on Ubuntu 24.04 (x86_64): `make escape` passed all 25 threats on a clean
machine ([the output](docs/releases/0.2.0/escape.txt)).

### Added
- Issue forms and a code of conduct. The package has keywords on PyPI.
- The policy key `replace` names the file that stands in for an excluded one, such as `.env.example` for
  `.env`. The agent finds that content at the excluded path, read-only; the real file never enters the
  sandbox. The approval screen and `check` show every entry.
- The policy option `network.on_block: "end"` ends the session at the first attempt to reach something that is
  not allowed. The work is kept, and `run` names the host and exits with 7.
- `projectfence status`, for a second terminal, shows the files the running session has added, changed and deleted so
  far, and the hosts that were blocked. It refreshes itself and only reads.

### Changed
- The README shows a real review, the result of the escape suite, and how ProjectFence differs from Claude Code's
  built-in sandbox, a dev container and a git worktree. Each limit is one line; the security model has the details.
- Claude Code no longer tries to fetch its official plugin marketplace from `github.com` at startup. The request was
  always blocked.

### Fixed
- When Claude Code is killed or crashes, `run` puts the terminal back in its normal state. Before, mouse
  movements could show up as text at the prompt.

## [0.1.0] - 2026-12-30

The first release. Tested with Claude Code 2.1.357 on Ubuntu 24.04 (x86_64): `make escape` passed
all 25 threats on a clean machine ([the output](docs/releases/0.1.0/escape.txt)).

### Added
- **`projectfence run`** opens Claude Code on a copy of your project, in a rootless Podman container
  that is removed when the session ends. `init` writes a policy file, `check` says whether the
  machine is ready and which files stay out, and `update` builds the sandbox image.
- **Secrets stay out.** Files on the policy's exclude list (by default `.env`, `.env.*`, `*.pem`,
  `*.key` and `secrets/`) are never copied, and neither are the git history, your home folder and
  your environment variables.
- **The network is closed**, except for Anthropic's API and login servers and the domains you list.
- **`projectfence review`** shows what the session changed: a summary, the files that can run code
  later, what `apply` will refuse, then the full diff.
- **`projectfence apply`** writes the changes to your project only after you approve them, and only if
  the files they touch have not changed meanwhile. It backs up every file it touches
  first, and `apply --restore` puts them back after a crash. It never commits.
- **Sessions are kept until you decide:** `list` shows them, `discard` deletes one, and the next
  command cleans up after a crash. `logout` deletes the login used inside the sandbox.
- **An audit log** of every session: what was started, blocked, reviewed and applied. File names are
  in it, file contents are not.
- **`make escape`** tests the boundaries on your own machine, with a result for each threat. The clean
  machine found one mistake of our own: the test for TH-01 failed there because the image had a
  user with the same name as the machine's. The image no longer has that user, and the test now
  compares the folder itself.
- **Releases** are built from a version tag with tools pinned by hash, and published to PyPI with
  Trusted Publishing after a manual approval.

### Known limits
- What ProjectFence does not protect against is in the
  [README](README.md#what-is-not-protected). Read it before you rely on it.
- Tests that need excluded files cannot run in the sandbox, and it holds no git history.
- Anything but Ubuntu 24.04 on x86_64 is untested, and Claude Code must come from its native
  installer.
