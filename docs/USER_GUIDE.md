# User guide

How to use ProjectFence day to day. For what it is, how to install it and **what it does not protect**,
read the [README](../README.md) first. This guide describes only what works today.

- [How a session works](#how-a-session-works)
- [Decide what the agent sees: the policy file](#decide-what-the-agent-sees-the-policy-file)
- [Network access](#network-access)
- [Login](#login)
- [Commands](#commands)
- [Files ProjectFence keeps](#files-projectfence-keeps)
- [When something was interrupted](#when-something-was-interrupted)
- [Troubleshooting](#troubleshooting)
- [Exit codes](#exit-codes)
- [Test the boundaries yourself](#test-the-boundaries-yourself)

## How a session works

1. `projectfence run` copies your project into a private folder. Excluded and gitignored files are
   left out. Uncommitted changes are copied as they are.
2. Claude Code opens in a container that has this copy, its own login and nothing else of yours. It
   has no root rights. By default it gets 4 GiB of memory, 2 CPUs and 1024 processes.
3. When you leave Claude Code (`/exit`), the container is removed. The copy is kept.
4. `projectfence review` shows what changed. `projectfence apply` writes it to your project after you
   say yes. `projectfence discard` deletes it.

You can keep working in your project meanwhile. If you change a file that the agent also changed,
`apply` refuses and changes nothing, so your work is never overwritten. One session per project can run
at a time.

Claude Code may edit files in the copy without asking you. That depends on its own permission mode, which
ProjectFence does not set. Your project changes only when you say yes to `apply`.

Inside the sandbox, the project is a new git repository with one commit. Your history is not there, and
commits the agent makes do not matter: review compares the files.

![What is copied into the sandbox](visual/img/05-what-is-copied.svg)

## Decide what the agent sees: the policy file

The policy is `.projectfence.yaml` in the top folder of your repository. Without one, the defaults
apply. `projectfence init` writes the defaults for you to edit. Commit the file, so the rules travel
with the project.

```yaml
version: 1

exclude:                    # never copied into the sandbox
  - ".env"
  - ".env.*"
  - "*.pem"
  - "*.key"
  - "secrets/"
  - "credentials.json"

read_only:                  # copied, but the agent cannot change them
  - "docs/adr/"

include:                    # gitignored files to copy anyway
  - "generated/"

replace:                    # from 0.2.0: what the agent finds at an excluded path
  ".env": ".env.example"

network:
  allow:                    # domains the agent may reach besides Anthropic's
    - "pypi.org"
    - "files.pythonhosted.org"
  on_block: "log"           # from 0.2.0: "end" ends the session at a forbidden attempt

limits:                     # optional; these are the defaults
  memory_mib: 4096
  cpus: 2
  pids: 1024
```

- **Your own `exclude` list replaces the defaults.** Keep the default lines, as above. If you leave
  `exclude` out completely, the defaults stay.
- `exclude` wins over everything else.
- `sandbox: {image: "…"}` runs the agent in another image. Pull or build that image yourself first:
  ProjectFence never downloads one during a session.
- Mistakes are reported with their line, all at once. An unknown key is an error, so a typo cannot
  silently weaken the rules.

After an edit, run `projectfence check --files` to see which files each list matches.

### Patterns

| Pattern | Matches |
|---|---|
| `.env` | that name in any folder |
| `secrets/` | every folder with that name, and everything in it |
| `config/production.json` | that path, from the project's top folder |
| `/Makefile` | only the one in the top folder |
| `*.pem` | any name that ends in `.pem`, in any folder |
| `docs/**/private.md` | `docs/private.md`, `docs/a/private.md`, `docs/a/b/private.md` |

`*` never crosses a `/`, and `?` is exactly one character. Upper and lower case differ: `.env` does not
match `.ENV`. There is no `!` and no `[...]`.

### A stand-in for an excluded file

New in 0.2.0. Many projects do not start without a `.env`. With `replace`, the agent finds the content of another file
at that path, and the real file still never enters the sandbox:

```yaml
version: 1
replace:
  ".env": ".env.example"
```

- **Put no real secret in the stand-in.** The agent can read it.
- The stand-in must be a file that git tracks. The path it replaces must be on the exclude list.
- The agent cannot change it: a tool that writes to `.env` gets an error. `apply` never touches your real `.env`.
- It is there in every session, even if you have no `.env` yourself.

`projectfence check` shows each one:

```
ok    replace   1 file
        .env (content of .env.example)
```

### Approving a policy

A repository you cloned may carry a policy that lets more through than you want. So `run` uses a policy
file only after you approved it. It asks the first time, and again after every change to the file. It
shows what the file allows beyond the defaults: domains, dropped exclusions, included files, stand-ins and
the image. Any answer but `y` or `yes` starts nothing.

### Files that are never copied

Besides excluded and gitignored files, these stay out, and `run` prints a warning for them:

- symlinks that point outside the project, to an excluded file or into `.git`. Absolute symlinks always
  count as outside;
- a file that is also a hard link to a file that is not copied;
- a separate git repository inside the project;
- devices, pipes and sockets.

Submodules are copied read-only.

## Network access

The agent has no direct network. Its requests go through a filter on your machine that allows:

- `api.anthropic.com` and `platform.claude.com`, for the model and the login;
- the domains in `network.allow`.

Only HTTPS on port 443 works. `pypi.org` allows exactly that name. `*.example.com` allows every
subdomain, but not `example.com` itself. IP addresses are always refused, and so is an allowed name that
leads to your own machine or local network.

At the end, `run` shows what was blocked. A few blocked hosts are normal: Claude Code tries some
background requests of its own.

```
blocked: mcp-proxy.anthropic.com (1)
```

Every domain you add can also receive your code. Add only what the task needs.

### End the session at the first forbidden attempt

New in 0.2.0. For work you do not watch, a blocked request can end the session:

```yaml
version: 1
network:
  on_block: "end"
```

The container is removed, the work is kept for `review`, and `run` names the host and exits with 7:

```
error: the session was ended because of a blocked network attempt: example.com:443
```

- Two hosts that Claude Code tries by itself do not end it: `mcp-proxy.anthropic.com` and `downloads.claude.ai`. Nor do
  technical failures, such as an allowed name that cannot be looked up. All of them are still blocked.
- An attempt that goes around the filter, such as a direct connection to an IP address, fails as always, but nothing
  notices it, so the session goes on.
- On a Wi-Fi that wants you to log in first, Claude Code's own request can end the session.

![How the agent reaches the network](visual/img/06-network.svg)

## Login

The first session asks you to log in to Claude inside the sandbox. The login is stored once, in
ProjectFence's own folder, and used for all projects. Your own `~/.claude` is never read.

To use an API key instead, set `ANTHROPIC_API_KEY` and start with `projectfence run --api-key-env`. The
key is not stored.

Claude Code's settings and history are kept per project, and carry over to the next session of the same
project.

## Commands

Commands work from any folder inside the project. `[id]` is a session's ID, or the start of one. If you
leave it out, you get the newest ended session of the current project.

### `projectfence init`

Writes `.projectfence.yaml` with the default rules. It never overwrites a file.

### `projectfence check [--files]`

Checks the machine and the policy, and changes nothing. Every `warn` or `fail` comes with a `fix:` line.
Excluded files are always listed; `--files` also lists what `read_only` and `include` match.

```
ok    os        Ubuntu 24.04.5 LTS
ok    git       2.43.0
ok    podman    4.9.3
fail  claude    Claude Code is not pinned yet
      fix: run 'projectfence update'
ok    exclude   1 file
        .env
```

### `projectfence run [--api-key-env]`

Starts a session. It checks the machine, asks you to approve a new or changed policy, copies the project
and opens Claude Code. `--api-key-env` uses your `ANTHROPIC_API_KEY` instead of the stored login.

After Claude Code closes, `run` prints the number of changed files, the blocked requests, the path of the
log and the next commands. Claude Code itself may suggest `claude --resume …`: that works only inside a
ProjectFence session.

### `projectfence status`

New in 0.2.0. Shows what the running session has done so far. Run it in the project, in a second terminal. It
refreshes every 2 seconds until the session ends; Ctrl+C closes only this view.

```
session k3f9qa · running for 12 min
1 changed · 12,342 added · 0 deleted · 2 network attempts blocked

  changed  package.json
  added    node_modules/  (12,341 files)
  added    src/new.py

blocked: registry.npmjs.org (2)
```

It is a snapshot and counts files that git ignores too. `review` shows the exact changes after the session.

### `projectfence list [--all]`

Lists the sessions you have not applied or discarded yet. `--all` lists every project's.

```
ID      STARTED           STATE  CHANGED
k3f9qa  2026-12-15 14:03  ended        3
```

### `projectfence review [id] [--stat]`

Shows the changed files, a list of those that deserve a closer look, everything `apply` would refuse, and
the full diff in your pager. `--stat` leaves out the diff.

```
3 files changed · 3 lines added · 1 removed

  added    .github/workflows/ci.yml  +1 -0
  changed  app.py                    +1 -1
  added    tests/test_app.py         +1 -0

look closely: these files can run code later, or steer agents:
  .github/workflows/ci.yml  runs in CI
```

Control characters are shown as text such as `\x1b`, so a file cannot fake what you see. New files that
git ignores (`node_modules/`, build output) are named, but never applied.

### `projectfence apply [id] [--restore]`

Shows the summary, asks, and writes the changes to your project. It needs a terminal, and there is no
option to skip the question. Nothing is staged or committed. The session is deleted afterwards.

`apply` refuses the whole change set, and names each file, if:

- a file changed in your project since the session started, or a new file's place is taken;
- a change touches an excluded, read-only or submodule file, or the policy file;
- a symlink leads outside the project, or there is a device, a pipe or a nested git repository.

If writing fails, everything is put back. `--restore` is for an apply that was
[cut short](#when-something-was-interrupted).

A replaced file keeps its permissions, but it is a new file on disk: hard links to it are split, and ACLs
and extended attributes are not kept.

### `projectfence discard [id] [--yes]`

Deletes a session and its unapplied changes. This cannot be undone. `--yes` skips the question; give the
ID when you use it in a script. For a project whose folder is gone, find the ID with
`projectfence list --all`.

### `projectfence logout [--yes]`

Deletes the stored Claude login. Settings and history stay. `--yes` skips the question.

### `projectfence update`

Copies the Claude Code installed on your machine for use in sessions, and builds the sandbox image. Run
it once after installing, and again when you want a newer Claude Code in sessions. This is the only
command in which ProjectFence itself downloads anything.

## Files ProjectFence keeps

Everything is private to your user. If you set `XDG_DATA_HOME` or `XDG_STATE_HOME`, those are used
instead of `~/.local/share` and `~/.local/state`.

| Where | What |
|---|---|
| `~/.local/share/projectfence/sessions/<id>/` | A session: the agent's copy is in `workspace/` |
| `~/.local/share/projectfence/auth/` | The Claude login |
| `~/.local/share/projectfence/claude/` | Claude Code's settings and history, one folder per project |
| `~/.local/share/projectfence/approvals/` | Which policy files you approved |
| `~/.local/share/projectfence/claude-bin/` | The Claude Code used in sessions |
| `~/.local/state/projectfence/logs/<id>.jsonl` | The log of each session |
| `~/.local/state/projectfence/crash/` | Reports of ProjectFence's own bugs, without file contents |

**The log** has one JSON object per line: when the session started, how it ended, which connections were
allowed and blocked, and what was applied or refused. It holds file names, but no file contents and no
keys. It stays after `apply` and `discard`; delete old logs yourself. To see the blocked connections:

```bash
grep net.block ~/.local/state/projectfence/logs/k3f9qa.jsonl
```

**To reset what a project's sessions remember** (settings, hooks, memory), delete its folder under
`~/.local/share/projectfence/claude/`. Discarding a session does not do that.

## When something was interrupted

- **The session.** After Ctrl+C or a closed terminal, the container is removed and the agent's work is
  kept. After a power cut or `kill -9`, the next ProjectFence command (any but `check` and `status`) cleans up
  and says so. Then use
  `review` as usual. If Claude Code had not started yet, there is no work to keep.
- **The apply.** Your project may be half-changed. The next command warns you, and `run` refuses in that
  project until you put it back with `projectfence apply <id> --restore`. If you edited one of those
  files since, it asks first.

## Troubleshooting

Every error has a second line, `fix:`, that says what to do. Start with `projectfence check`.

| Message | What it means |
|---|---|
| `warn apparmor` in `check` | You are in an IDE's terminal. Use a normal one |
| `the git repository here belongs to another user, and git refuses to read it` | Run ProjectFence as the user who owns the repository. git's `safe.directory` setting does not help: ProjectFence ignores your global git settings on purpose |
| `another ProjectFence run or apply is busy in this project` | Finish it in its own terminal. An `apply` that waits for your answer counts |
| `the project changed while it was copied` | A build or watcher was writing. Stop it, then run again |
| `this needs a confirmation, but there is no terminal to ask` | Run it in a terminal. Only `discard` and `logout` have `--yes` |
| `the session could not be set up: …` | Nothing was started or kept. Free some disk space, or check the permissions of `~/.local/share/projectfence` and `~/.local/state/projectfence` |
| `the end of the session could not be saved` | Your work is kept. Free some disk space; the next `projectfence` command finishes the session, and you can review it |
| `refused: <file>: changed in the project …` | You and the agent both changed that file. Copy what you need from the session's `workspace/` by hand, or start a new session |
| `pattern looks like an absolute host path` | Write paths from the project's top folder, without `/home/…` |
| `replace[<path>]: this path is not excluded` | Add the path to `exclude`. Only an excluded file can have a stand-in |
| `<file> cannot stand in for <path>: …` | The message says why: git does not track the file, it is not a regular file, or it has a second name (a hard link) |
| `the session was ended because of a blocked network attempt: …` | Your policy has `on_block: "end"`. The work is kept. Add the domain to `network.allow` if you want it |
| `no running session for this project` | `status` shows only a session that is running. `projectfence list` shows the kept ones |
| `domain may not contain a scheme` | Write `pypi.org`, not `https://pypi.org` |
| `XDG_RUNTIME_DIR is not set …` | Start from a normal login, not from `su` or cron |
| `the sandbox could not be started …` | Podman's last lines are shown above the error |
| `cleanup failed; still there: …` | Remove what it names. For a container: `podman rm -f <name>` |

- **`run` asks about a policy you already approved:** the file changed, even by one byte, or the project
  moved. `git diff .projectfence.yaml` shows a change.
- **A secret file is not on the exclude list:** names are case-sensitive, and a pattern with a `/` in it
  starts at the top folder. `projectfence check` lists what is really excluded.
- **A command in the sandbox cannot download:** see the `blocked:` line at the end of `run`, and add the
  domain to `network.allow` if you want it. Plain `http://` never works.

## Exit codes

| Code | Meaning |
|---|---|
| 0 | Done. Also when you answered no |
| 1 | A bug in ProjectFence. The message names a report you can attach |
| 2 | Wrong usage, or a question without a terminal |
| 3 | The policy file is invalid |
| 4 | Not in a git repository, or no such session or project. For `status`: no session is running |
| 5 | Something is missing on the machine, or a disk or permission problem |
| 6 | The sandbox or the network filter failed |
| 7 | Refused for safety. Also when a forbidden request ended the session |
| 8 | Done, but something could not be cleaned up. It is named |
| 129, 130, 143 | Stopped by a closed terminal, Ctrl+C or SIGTERM |

`run` exits with 0 when Claude Code closes, whatever Claude Code's own exit code was.

## Test the boundaries yourself

The escape suite attacks the sandbox on your own machine, with throwaway projects and fake secrets. In a
clone of the repository, after the install steps of the README:

```bash
podman pull docker.io/library/busybox:1.36   # small network tools for the tests
make escape
```

It takes one or two minutes and never needs root. It prints one line for each threat in the
[security model](security/SECURITY_MODEL.md):

- `PASS`: every test for that threat ran, and the attack was blocked;
- `FAIL`: a test failed. Do not rely on that boundary, and please [report it](../SECURITY.md);
- `NOT RUN`: something is missing, so nothing is known. The last line says what.
