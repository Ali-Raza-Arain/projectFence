# Changelog

All notable changes to this project are documented here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and versions follow
[Semantic Versioning](https://semver.org/).

## [0.1.0] - unreleased

The first release. Tested with Claude Code 2.1.357 on Ubuntu 24.04 (x86_64): `make escape` passed
all 25 threats on a clean machine ([the output](docs/releases/0.1.0/escape.txt)).

### Added
- A release workflow: a version tag is tested, built with tools pinned by hash, and published to PyPI
  with Trusted Publishing after a manual approval. Started by hand, it is a dry run.
- `make trace` now fails, locally and in CI, on a MUST requirement or threat without a full test and on
  a mistyped ID (T6.4). The two requirements that only a release can prove are listed as exceptions.
- A new README and `docs/USER_GUIDE.md` (T6.3). Tests compare them with the real commands, options, exit
  codes and the list of what is not protected.
- `make escape` (T6.2): runs the escape suite, now with a hostile agent in a real session, and prints
  PASS, FAIL or NOT RUN for each threat.
- The audit log is complete (T6.1): a session that fails before the agent starts writes
  `session.failed`, an error is no longer logged as a signal, and bugs and failed cleanups are logged.
  A full disk at the end of a session gives a warning instead of an internal error, and exit 5 with a
  clear message while a session is set up (M6 review).
- Host-side attack and crash tests (T5.6): a hostile session against the real commands on a
  terminal, and an apply, restore and discard that are killed, or meet a full disk, at every single
  change to the disk.
- `projectfence discard [id] [--yes]` (T5.5): asks with a fresh count of the unapplied changes, then
  deletes that session only. Its log stays. It refuses a session that is running or that holds the
  backup of an interrupted apply, and a deletion that was cut short is finished by the next command.
- `run` ends with the next commands, ready to paste: `review`, `apply` and `discard` with the
  session ID.
- `projectfence apply [id] [--restore]` (T5.4): shows the summary, asks, checks everything again, and
  writes the reviewed content to the project without committing or staging. Every touched file is
  backed up first and put back if a write fails. After a crash or Ctrl+C, the next command names
  `projectfence apply <id> --restore`, and `run` refuses that project until it is restored. Files
  keep their permissions. The workspace is removed after a successful apply, read-only folders the
  agent left included.
- The checks that come before an apply (T5.3): every touched file must still be
  what was copied, new paths must be free, nothing may leave the project, and protected paths are
  refused. Apply will write the reviewed bytes itself instead of using `git apply`, which changes
  content in projects with line-ending or filter attributes (ADR-0005 amended).
- `projectfence review [id] [--stat]` (T5.2): a summary of every changed file, the files that can
  run code later, what apply will refuse and what is left out, then the full diff in your pager.
  Nothing from the workspace reaches the terminal unescaped, and files with invisible characters
  are named.
- The audit log records the size of the change set, with line counts, when a session ends and at
  every review.
- The change set builder (T5.1), used by `run` to count the changed files. It reads the workspace
  without running or following anything in it, names ignored files as left out, and finds what
  apply will refuse. A session now keeps the policy it started with. Sessions made before this
  change have none, so apply will refuse them.
- The audit log notes a session that a later command had to recover (`session.recovered`).
- Sandbox and escape tests on the real runtime (T4.8): host files, the original project, the
  environment, the audit log, privileges, limits, SIGKILL at each stage, and every way a session
  ends. `tests/escape/mutation_run.py` shows that they fail when a control is removed.
- `projectfence check` now reports the sandbox runtime (T4.7): Podman (4.9 or newer), subordinate
  IDs, cgroup delegation, the sandbox image and the pinned Claude Code, each with a fix. It never
  lets Podman create its storage. `run` refuses a Podman older than 4.9 as well.
- `projectfence list [--all]` (T4.6): the kept sessions of this project, or of every project,
  newest first, with the start time, state and number of changed files. A project whose folder is
  gone is marked `(missing)`.
- `projectfence run [--api-key-env]` (T4.5): finds the project, takes the lock, checks the
  machine, asks to approve a new or changed policy, copies the project, starts the gateway, the
  relay and Claude Code with the terminal attached, and at the end prints the changed files, the
  blocked network attempts, the log and where the workspace is kept. Start time: 5,000 files in
  about 1 s and 50,000 in about 6 s on the owner's machine. A start failure shows Podman's last
  lines, escaped.

- Session records, the project lock and recovery (T4.4), used by `run` from T4.5: random
  six-character IDs, `session.json` (0600, atomic; owner = PID and process start time), the
  state rules of SESSION_SPEC § 2, and a `flock` per project (`locks/<project-id>`; a second
  session is exit 7). Every command except `check` first recovers leftovers: a killed `running`
  session's sandbox is removed and it becomes `ended` (workspace kept); failed or stuck setups
  are removed; an unreadable record is reported and kept.
- Login storage and `projectfence logout [--yes]` (T4.3): one private credentials file
  (`auth/.credentials.json`, 0600 in 0700), mounted alone into a per-project Claude config
  folder `claude/<project-id>/`; Claude Code writes the login into it in place (owner spike: a
  second session shows no login, theme or trust screen). `logout` deletes every stored login and
  keeps project history. `ANTHROPIC_API_KEY` is read for `--api-key-env` (exit 5 if unset; the
  flag arrives with `run`, T4.5).
- `projectfence update` (T4.2): copies the host's native Claude Code binary into
  `claude-bin/<version>` (its version read by running the copy in a throwaway home), records it
  in `claude-bin/current` and deletes older copies; then builds
  `localhost/projectfence/default:latest` from `ubuntu:24.04` with git, Python 3 and CA
  certificates (30-minute timeout; only our previous image is removed). Prints
  `Claude Code: <old> -> <new> (pinned)` and `sandbox image: … (built)`; exit 5 without a usable
  `claude`, exit 6 if the build fails (podman's last lines shown, escaped).
- The Podman runtime (T4.1), not yet called by `run`. Claude Code's exit code comes from
  `podman wait`, because the attached client can report 0 for an agent that was killed: `sandbox.start` creates the agent's
  container (`--network=none`, rootless, all capabilities dropped, no new privileges, read-only
  root, policy limits, only the listed environment, `--pull=never`), starts the relay into its
  namespaces, waits for `relay: ready`, then starts Claude Code with the terminal attached.
  Read-only files are bind-mounted read-only one by one (symlinks are not mounted); every podman
  call runs in the session folder. `stop` removes the relay, then the agent (safe twice);
  `find_leftovers` lists ProjectFence's labelled containers. `prerequisites` reports Podman,
  subordinate IDs, cgroup delegation, the image and the pinned binary (shown by `check` from
  T4.7). Containers are named `projectfence-<id>` and `projectfence-<id>-relay`; the default
  image is `localhost/projectfence/default:latest` (built by `update`, T4.2).
- Network escape tests (T3.5, owner-run with `PROJECTFENCE_SANDBOX_TESTS=1`): 18 checks on the
  T3.3 wiring with a busybox agent: only `lo` (also in `/sys/class/net`), no gateway socket or
  relay process visible, the allowed name passes, everything else is blocked (other names, IP
  literals, private resolution, direct TCP, DNS, host LAN and loopback listeners with host-side
  controls).
- The session's network step (T3.4), not yet called by `run`: `sessions/network.py` starts the
  gateway before the sandbox and is torn down after it; the folder is removed. A gateway that does
  not listen within 10 s, or cannot start, is exit 6 and nothing else starts; one that cannot be
  stopped is reported as left over (exit 8). Blocked attempts are counted by host for the end
  output: the total, then `blocked: <host> (<n>), …` for at most 5 hosts, then `+N more`.
- The relay (T3.3), not yet started by a session: `gateway/relay.py`, standard library only,
  maps `127.0.0.1:18080` to the gateway socket (at most 64 connections; prints `relay: ready`).
  It runs in its own container from ProjectFence's image, which joins the agent's
  `--network=none` namespace, so any `sandbox.image` works, even one without perl or Python.

- The gateway proxy (T3.2), not yet started by a session: a CONNECT-only proxy on
  `$XDG_RUNTIME_DIR/projectfence/<session-id>/gw.sock` (folder 0700, socket 0600; refused if
  the path is over 107 bytes or `XDG_RUNTIME_DIR` is not a private folder). It connects only to
  the checked addresses and pipes bytes; blocks answer 403 and the session goes on. Limits:
  request head 10 s and 8 KiB, DNS 5 s, connect 10 s, 10 minutes idle, 64 tunnels. Audit:
  `net.allow`, the new `net.closed` (byte counts, never contents) and `net.block` with the new
  reasons `port`, `bad_name`, `unresolved`, `bad_request` and `too_many`.
- The gateway decision core (T3.1), not yet used by a running gateway: allows only port 443 to
  `api.anthropic.com`, `platform.claude.com` and the policy's `network.allow` (exact names, or
  `*.domain` for subdomains only). Host names are normalized (ASCII, lowercase, one trailing dot
  removed); IP literals, including `127.1` and `0x7f000001`, are refused. An allowed name is
  resolved once and refused if any address is not public (loopback, private, link-local,
  multicast, CGNAT, reserved, or an IPv6 form embedding one); the checked addresses are
  returned for the connection.
- `projectfence check [--files]` (T2.10): checks the OS (warns off Ubuntu 24.04), its own
  AppArmor label (warns when confined, such as in an IDE's snap terminal), git (2.43 or newer),
  the data and state folders, then the project's policy, its approval (reported, never given)
  and how many files `exclude`, `read_only` and `include` match; excluded files are listed by
  path, the others with `--files`. One row per check on stdout, with a fix under each `warn` or
  `fail`. Runtime prerequisites show one `warn` row until M4. Exit 0, or 4, 5, 3 for the first
  failure in that order. It writes nothing.
- Policy approval (T2.9), not yet used by a command (`run` arrives in T4.5): a policy file is
  used only after the user approved its exact bytes for this project. The screen lists what it
  allows beyond the defaults: allowed domains, default exclusions it drops, include patterns and
  the sandbox image. The SHA-256 of the approved file is stored in
  `$XDG_DATA_HOME/projectfence/approvals/<project-id>` (0600), where `<project-id>` is the SHA-256
  of the real repository root path. A changed file asks again; declining starts nothing; without
  a terminal it exits with 2. The defaults (no file) need no approval.
- The trusted baseline and the agent repository (T2.8), not yet used by a command:
  `<session>/baseline/` is ProjectFence's own git folder holding the copied tree, used with the
  workspace's attributes neutralized and its `.git` never read; `workspace/.git` is a fresh
  repository with one commit on `main`. No history of the original is copied. `git()` gained a
  `config=` option that refuses any `core.*`, `protocol.*`, `gc.*`, `maintenance.*` or other
  hardened setting.
- The copier (T2.7), not yet used by a command: creates the session folder
  (`$XDG_DATA_HOME/projectfence/sessions/<id>/`, 0700) and copies the plan into `workspace/`
  without following links: file contents with the executable bit, symlinks as their planned
  target. A file that is also a hard link to a name that is not copied (such as an excluded
  `.env`) is skipped and warned. If the project changes during the copy, the copy stops (exit
  4) and the half-made folder is removed. SHA-256 fingerprints of the copied files are written
  to `fingerprints` (0600).
- The copy plan (T2.6), not yet used by a command: decides for every candidate whether it is
  copied writable, copied read-only, or skipped with a reason, in the order of POLICY_SPEC § 5.
  The policy file is never copied; `exclude` wins over everything, silently; gitignored files
  count only when `include` asks for them; submodule content is read-only. Symlinks into `.git`
  or to an excluded file are skipped and warned. The plan gives the warnings `run` will print.
- The project inspector (T2.5), not yet used by a command: lists the tracked, untracked and
  ignored files of the project through hardened git (NUL-separated, so any name is read
  exactly), looks at each path without following links, and finds what SESSION_SPEC § 4 warns
  about: uncommitted changes, submodules (also ones not checked out), separate git repositories
  inside the project (not copied, D64), symlinks that point outside (absolute targets and targets
  that climb above the root always count), Git LFS files and special files. `git status` runs
  with the repository's attributes neutralized, so no filter program from its config runs.
- The first command, `projectfence init` (T2.4): creates `.projectfence.yaml` in the project
  root (the top of the git repository) with the default rules and comments, and prints its path
  and the next step. It never overwrites: if anything is already there, even a symlink or a
  folder, nothing is written and the exit code is 7. Outside a git repository, the exit code is
  4.
- Domain validation (T2.3): the policy loader checks every name in `network.allow` with the rules
  of POLICY_SPEC § 6 and stores it lowercased, without a trailing dot. Accepted: host names and
  a leading `*.`. Rejected, with their lines: schemes, ports, paths, IP addresses (also `[::1]`,
  `127.1` and `0x7f000001`), `*` anywhere else, invalid labels, names over 253 characters, and
  non-ASCII names. The gateway that enforces the list comes later (M3).
- The pattern matcher (T2.2): the pattern rules of POLICY_SPEC § 3. A path matches when it or
  any parent folder matches. The policy loader now rejects bad patterns in `exclude`,
  `read_only` and `include` with their lines: empty, `..`, `.` and empty segments, `!`, `[`,
  backslashes, `**` inside a name, and host paths such as `/home/...` or `~/...`. Matching uses
  no regular expressions, so a hostile pattern cannot make it take exponential time.
- The policy loader (T2.1): reads `.projectfence.yaml` (a regular file of at most 64 KiB) with
  a safe loader, checks the version 1 schema (unknown keys, types, limits, image references),
  and reports every problem together with its key path and line (exit 3). Without a file, or
  without an `exclude` key, the default exclusions apply.
- `make trace` (T1.9): lists the MUST requirements and threats that no test names yet, those
  named only by a helper or in part, and tags that name unknown IDs. Report mode; it never fails.
  CI runs it after `make check`.
- The session audit logger (T1.8): one private JSON Lines file per session under
  `$XDG_STATE_HOME/projectfence/logs/`. It accepts only the events and fields of SESSION_SPEC
  § 6, refuses fields named like secrets, writes secret-looking values as `[redacted]`, and
  writes ASCII-only lines. Sessions start using it with M2–M4.
- Clean endings for every command (T1.7):
  - SIGINT, SIGTERM and SIGHUP end a command with the two error lines and 128 + n;
  - a resource tracker removes what a command created, newest first, after every command,
    however it ends. A second signal never cuts this short;
  - if removing something fails, it is named and the exit code is 8, or the first error's code
    if there was one; both errors are reported;
  - the data and state folders follow the XDG rules and are never relative; crash logs now use
    the shared private-file helpers.
- Path, file and text helpers (T1.6):
  - one containment check, `inside(root, path)`, which resolves `..`, absolute paths and
    symlinks the way the kernel does;
  - private folders (0700) and files (0600) whatever the umask, walked by file descriptor,
    refusing symlinks and folders owned by someone else; atomic writes for records;
  - reading and scanning a hostile tree without following links; devices, FIFOs and sockets
    are never opened;
  - one escaping rule for terminal output. It now also escapes unassigned code points and bytes
    that are not valid UTF-8, which Python would otherwise write to the terminal raw.
- A safe program runner and hardened git (T1.5):
  - programs start only from argument lists, with a timeout, a minimal environment and their
    own process group, which is killed on a timeout or interruption and swept afterwards;
  - git ignores user and system settings, never runs a repository's hooks, fsmonitor, pager,
    external diff, text conversion or signing program, never touches the network, and treats
    file names literally;
  - a build check fails if any other module starts a program or uses a shell.
- The CLI skeleton (T1.4):
  - a command registry, so `--help` lists only implemented commands (still none);
  - the color rule (only on a terminal, and never when `NO_COLOR` is set);
  - a confirmation helper: only `y` or `yes`, the default is no, and without a terminal it
    exits 2.
- Error reporting (T1.3):
  - every error the program reports prints two lines on stderr (`error:` and `fix:`) and exits
    with the codes of CLI_SPEC § 2; usage errors use the same format;
  - Ctrl+C gives 130; SIGTERM and SIGHUP handling arrives with T1.7;
  - an internal error writes its exception types and code locations, never the messages, to a
    private crash log under `$XDG_STATE_HOME/projectfence/crash/`. The log's folders must be
    real, user-owned folders, and are forced to 0700. Paths under the home folder are shown as
    `~`.
- A CI workflow (T1.2) that runs `make check` on Ubuntu 24.04 with Python 3.12 for every push
  and pull request. Actions are pinned to commit SHAs, and it has read-only permissions.
- The package skeleton (T1.1). `projectfence --version` works. There are no commands yet.
- Development tooling: `make check` runs the ruff format and lint checks (including security
  rules), `mypy --strict` and pytest. The development tools are pinned in `constraints-dev.txt`.
- The planning and documentation pack: PRD, features, requirements, architecture, CLI, policy and
  session specs, ADR-0001 to ADR-0012, security model, risks, engineering docs, roadmap and task
  backlog.
- The M0 spike results: rootless Podman, a `--network=none` sandbox with a Unix-socket gateway,
  and a hardened git change set (ADR-0010, ADR-0011).
- Contributor rules (`CONTRIBUTING.md`, `SECURITY.md`) and the pull request template.

### Changed
- The competitive landscape (PRD § 13) was checked again on 2026-12-23 (T6.6).
- SC-3 (two weeks of real use) is retired: 0.1.0 is released on SC-1, SC-2 and the release
  checklist. The daily use (T6.5) is optional, after the release (D65).
- `docs/planning/RISKS.md` describes how reviews are really done: a security review and mutation
  runs at the end of each milestone. R-10 (patch edge cases) is mitigated (T6.6 preparation).
- The relay container now owns the sandbox's network and user namespaces, and Claude Code's
  container joins them with an empty read-only `/sys` (T4.5; ADR-0011 amended). Before, Podman
  started Claude Code together with the relay, before the relay was ready and before the
  terminal was attached (it was still without network).
- ADR-0011 amended (T3.3): the agent's container no longer gets the gateway socket folder; only
  the relay container has it. (Its "the agent owns its network namespace" part is replaced by
  T4.5, above.)
- The gateway's "could not start" error is exit 6 (SANDBOX), as CLI_SPEC § 2 says; it was exit 5
  (T3.4). An unusable `XDG_RUNTIME_DIR` stays exit 5.

### Fixed
- The runtime sandbox tests no longer need a spike image that only the development machine had:
  by default they use ProjectFence's own image (T6.6).
- The escape test for TH-01 failed on a clean machine whose user is named `ubuntu`: it checked only
  that the home path was absent, and the image had its own `/home/ubuntu`. It now checks that the
  host's folder itself (device and inode) is not there, and the default image no longer has the
  unused `ubuntu` user (T6.6).
- A repository owned by another user is no longer reported as "not inside a git repository": the
  message says that git refuses it and what to do (exit 4, T2.4 follow-up).
- The source package holds only the files it lists: its include patterns are anchored at the top,
  so the `docs/` READMEs no longer slip in (T6.6 preparation).
- Ctrl+C (or SIGTERM, SIGHUP) could be swallowed, and the command went on: for example while leftover
  sessions were recovered, or while `podman` or `git` was looked up. It now always stops the command
  (M5 review).
- Text typed before a question no longer answers it. `apply` could be approved before its summary
  was on the screen (M5 review).
- `apply --restore` says when it will delete a file that was made after the crash (M5 review).
- A removal of a session folder that was killed could leave files behind for good, if the session's
  record was deleted first. The record now goes last, and the next command finishes the removal (T5.6).
- The sandbox no longer gets a copy of the host's `/etc/hosts`, which held the computer's name and
  any private names in it. It now gets ProjectFence's own file, with only `localhost` (M4 review).
- Ctrl+P Ctrl+Q in a session no longer detaches the terminal, which ended the session, and a single
  Ctrl+P reaches Claude Code at once (M4 review).
- After ProjectFence was killed (SIGKILL), the next command now also removes the session's gateway
  socket folder under `$XDG_RUNTIME_DIR/projectfence/`, and the containers of a session that was
  killed while a failed start was being cleaned up (T4.8).
- M3 review: the gateway counts at most 1000 distinct blocked hosts, so made-up names cannot grow
  ProjectFence's memory; later new hosts are counted as `(other hosts)`. The gateway refuses a
  session ID that is not six lowercase letters and digits before building a path from it. Test
  listeners are shut down before they are closed (threads left in `accept()` held descriptor
  numbers and broke a later test).
- The gateway's stop removes `gw.sock` only when it is a socket; a failed cleanup during a failed
  start no longer hides the start error (T3.4).
