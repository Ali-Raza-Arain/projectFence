# CLI Specification

Status: Approved by the owner 2026-11-07 · Date: 2026-11-07 ·
Sources: [functional requirements](../requirements/FUNCTIONAL_REQUIREMENTS.md),
[architecture](../architecture/ARCHITECTURE.md), owner decisions D33–D36

> Every command of this document is implemented (T5.5). Not released yet.

## 1. Conventions

**Command form.** `projectfence <command> [options] [arguments]`. The only command name is
`projectfence` (D36).

**Project.**
- `init`, `check`, `run`, `status` and `list` work on the git repository that contains the current
  folder. Its top-level folder is the project root (FR-WS-001).
- `review`, `apply` and `discard` do the same when no ID is given. With an explicit ID, they work
  from any folder, because the session record names its project.
- `list --all`, `logout` and `update` need no project.

**Session argument `[id]`.**
- If given, it is a session ID, or a unique prefix of one.
- If left out, it means the newest session of the current project that is in state `ended`
  (D33). If there is none, the command fails with exit 4.

**Output streams.**
- stdout: results only (the check table, the session list, the status, the review).
- stderr: progress, warnings, errors and prompts.

**Color.** Color is used only when the stream is a terminal and `NO_COLOR` is not set.

**Messages.** Every error and refusal has two lines (NFR-USE-001):
```
error: <what happened>
  fix: <what to do next>
```
Warnings start with `warning:`.

**Untrusted text.** File names and contents that come from a workspace are printed through one
escaping rule (FR-REV-007). It escapes:
- control characters;
- format characters, such as bidi overrides;
- line and paragraph separators;
- unassigned code points, which a newer Unicode version may give a meaning the terminal knows;
- bytes that are not valid UTF-8, shown as `\udcXX`, because Python would otherwise write them
  to the terminal raw.

A backslash is escaped as well, so an escaped character can never be confused with literal text.
The one exception is the text of a diff: a backslash stays as it is there, so code reads normally,
and the summary names the files whose added lines hold escaped characters (owner decision
2026-12-19).
Multi-line output, such as a diff, keeps its newlines and tabs. The `error:` and `fix:` lines
escape those too, so each message stays exactly two lines.

**Confirmations.**
- A confirmation is read from the terminal and needs `y` or `yes`. The default is "no".
- What was typed before the question is thrown away: an answer counts only after the question is
  shown (owner decision 2026-12-20, M5 review).
- If stdin is not a terminal, a command that needs a confirmation fails with exit 2, unless it
  offers `--yes`.
- In the MVP, only `discard` and `logout` offer `--yes`. `apply` always asks, because promise 1
  needs a human approval (FR-APP-001, D39).

**Environment variables read.**

| Variable | Used for |
|---|---|
| `XDG_DATA_HOME`, `XDG_STATE_HOME` | Data and log locations (architecture § 4.1) |
| `NO_COLOR` | Turns color off |
| `PAGER` | The pager for `review`. If unset, `less -R`. If that is missing, no pager |
| `ANTHROPIC_API_KEY` | Read only by `run --api-key-env` (D34) |

**Global options.** `-h`, `--help` and `--version`. Each command also accepts `-h` and
`--help`.

## 2. Exit codes

| Code | Name | When |
|---|---|---|
| 0 | OK | The command did what was asked. A session that ended normally, or a confirmation the user declined, also returns 0 |
| 1 | INTERNAL | A bug. Two lines go to stderr, naming the private crash log (`$XDG_STATE_HOME/projectfence/crash/`, architecture § 4.1). The log holds the exception types and code locations, never the messages. If the log cannot be written, the `fix:` line says so instead |
| 2 | USAGE | Unknown command or option, a bad argument, or a confirmation needed without a terminal |
| 3 | POLICY | The policy file is invalid (FR-POL-005) |
| 4 | PROJECT | Not inside a git repository, no such session, or the session's project is missing |
| 5 | ENVIRONMENT | A prerequisite is missing (FR-ENV-005), `ANTHROPIC_API_KEY` is not set for `--api-key-env`, or a disk or permission problem stopped the command |
| 6 | SANDBOX | The sandbox or the gateway failed to start, or stopped unexpectedly |
| 7 | REFUSED | A safety refusal: apply refused (FR-APP-002 – 004, 012), the project is locked by a running session, or the session is running |
| 8 | CLEANUP | The main action finished, but cleanup failed. What is left is named (architecture § 10) |
| 128+n | SIGNAL | Ended by signal n: 129 SIGHUP, 130 SIGINT, 143 SIGTERM |

- A command stops at its first error and returns that code.
- If cleanup then also fails, both are reported and the first code is returned.

## 3. Commands

### 3.1 `init`

Creates `.projectfence.yaml` in the project root with the defaults from POLICY_SPEC § 4
(FR-POL-001, D35).

- If the file already exists, nothing is written: exit 7 with
  `fix: edit the existing file, or delete it first` (FR-POL-002).
- On success, prints the path (relative to the current folder) on stdout, then:
  `Review the file, then commit it so the rules travel with the project.`
- Anything in the file's place counts as existing, even a symlink or a folder. A symlink is
  never followed (T2.4).
- The file is an ordinary project file: its mode follows the umask, like any file the user
  creates, because it is meant to be committed (T2.4).
- If the file cannot be written, for example in a read-only folder, the result is exit 4, and
  a half-written file is removed (T2.4).

### 3.2 `check [--files]`

Checks the machine and the policy. It changes nothing (FR-ENV-003).

1. Machine (FR-ENV-001, FR-ENV-002, FR-ENV-004, FR-ENV-006):
   - the OS and its version;
   - the AppArmor label of the `check` process itself;
   - git;
   - each prerequisite of the runtime: Podman, subordinate IDs, delegated cgroup controllers,
     the sandbox image, and the pinned Claude Code binary.
2. Policy (FR-POL-006): finds and validates `.projectfence.yaml`. If there is none, it says the
   defaults apply.
3. Approval: whether the current policy file is approved for this project (FR-POL-011). `check`
   never approves a policy; only `run` does.
4. Policy effect (FR-POL-007): for each list, the number of files it matches. With `--files`, the
   matched paths too. Excluded files are always listed by path. If the policy has replacements, a
   `replace` row lists them, and each stand-in that cannot be used (POLICY_SPEC § 5.1) is a `fail` row,
   exit 3 (owner decision 2026-12-31).

Output: one row per check, with `ok`, `warn` or `fail`, the detail, and a fix for each `warn` or
`fail`. Layout (owner decision 2026-12-07, T2.10): the status padded to 6 columns, the check name
to 10, then the detail; the fix on the next line as `      fix: ...`; listed paths below the row,
indented 8. Every detail, fix and path is escaped.

Rules settled in T2.10 (owner decisions 2026-12-07):
- git older than 2.43 (the tested version) fails; 2.43 or newer is `ok`.
- The runtime rows (T4.7, owner decisions 2026-12-19) are `podman`, `user ids` (subordinate ID
  ranges), `cgroups`, `image` (the policy's, or the default one) and `claude` (the pinned binary).
  - Podman older than 4.9 (the tested version) fails; 4.9 or newer is `ok`. The same holds for
    `run`.
  - Without a usable Podman, there is no `image` row.
  - Podman may create its storage when it is first asked about an image. If its default storage
    folder does not exist, `check` does not ask, and says `warn image not checked: Podman has not
    been used yet`. `run` always asks.
- A valid policy that is not approved is a `warn`, not a failure: `run` asks.
- Outside a git repository, the machine rows still run; the project row fails and the policy
  rows are skipped.

Exit code: 0 if nothing failed. Otherwise the code of the first failure in this order: 4 project,
5 environment, 3 policy.

### 3.3 `run [--api-key-env]`

Starts a session (FR-SES-001). The steps are in SESSION_SPEC § 3.

- `--api-key-env`: passes the host's `ANTHROPIC_API_KEY` into the sandbox (D34, FR-AUTH-002). If
  it is not set: exit 5. Without the flag, Claude Code uses the stored subscription login, or asks
  the user to log in inside the sandbox (FR-AUTH-001).

**Policy approval (FR-POL-011, D40).** If `.projectfence.yaml` is new or changed since it was last
approved for this project, `run` first shows what the file allows beyond the defaults:
- allowed domains;
- default exclusions it drops;
- include patterns;
- the sandbox image, if it sets one (owner decision 2026-12-07: a hostile repository could pick
  another local image);
- replaced files: each excluded path, and on the next line the file whose content the agent sees there
  (POLICY_SPEC § 5.1). Two lines, so that a file name cannot imitate the separator.

A new or changed file asks even when it allows nothing beyond the defaults; the screen then says
so.

It then asks `Use this policy for <project>? [y/N]`. Declining exits with 0 and starts nothing.
Without a terminal, it exits with 2.

At start, it prints to stderr (T4.5):
- line 1: the session ID, the project root, the runtime and the image;
- line 2: the Claude Code version (FR-SBX-011), then counts of excluded files, replaced files (only if the
  policy has any; POLICY_SPEC § 5.1), read-only paths and allowed domains (`Anthropic only`, or `Anthropic + <domains>`). "Excluded" counts candidates
  that the exclude list drops; a gitignored file is never a candidate (POLICY_SPEC § 5), so it is
  not counted, and it is not copied either;
- if the policy sets `network.on_block: "end"`: `a blocked network attempt ends this session
  (network.on_block)`;
- every warning (FR-WS-009, FR-WS-010).

Then it attaches the terminal to Claude Code. Claude Code's screen covers these lines while it
runs; they are in the terminal again after it exits. If Claude Code is killed or crashes (its exit code
is not 0), `run` itself puts the terminal back in its normal state before it prints anything else.

If the sandbox cannot be started, the error is followed by Podman's last 10 lines, escaped, each
after `  | ` (exit 6).

At the end, it prints (FR-SES-008, FR-NET-007):
- the session ID;
- the number of changed files (against the trusted baseline);
- the number of blocked network attempts, and if there were any, one line naming the most-blocked
  hosts: at most 5, most first, each with its count, then `+N more`. Repeats of a host are
  counted, not listed. A request without a host shows as `(bad request)`. Hosts are escaped
  (T3.4). The gateway counts at most 1000 distinct hosts; attempts to further new hosts end the
  line as `(other hosts) (<n>)`, and the total stays exact (M3 review);
- Claude Code's exit code, on the first line, only when it is not 0;
- the log path;
- the next steps, one command per line with the session ID, ready to paste (owner decision
  2026-12-20):
  ```
  next: projectfence review k3f9qa
        projectfence apply k3f9qa
        projectfence discard k3f9qa
  ```
  If nothing changed, and there is nothing apply would refuse, only `discard` is named.

If a blocked attempt ended the session (POLICY_SPEC § 6.1, D70), the same lines are followed by
`error: the session was ended because of a blocked network attempt: <host>:<port>` and a fix, and the exit
code is 7. Claude Code's exit code is not shown, because ProjectFence ended it.

A disk or permission problem (owner decisions 2026-12-21):
- before the agent starts: `the session could not be set up: <reason>`, without a path, and exit 5.
  Nothing is kept;
- at the end, when the session's record cannot be saved: a warning, and exit 0. The sandbox is gone
  and the workspace is kept; the next command finds the record and marks the session as ended.

Exit codes:
- 0 when Claude Code exits, whatever its own code (which is shown);
- 3, 4 or 5 before the sandbox starts;
- 6 if the sandbox or gateway fails;
- 7 if the project is locked, or if a blocked network attempt ended the session (`network.on_block`);
- 128+n on a signal.

### 3.4 `list [--all]`

Lists the kept sessions of the current project (FR-SES-006). With `--all`, it lists the kept
sessions of every project, with a project column. A project whose folder is gone is shown as its
path followed by `(missing)`.

```
ID      STARTED           STATE  CHANGED  PROJECT
k3f9qa  2026-12-15 14:03  ended        3  /home/me/app
p81xzc  2026-12-14 09:20  ended       12  /home/me/old (missing)
```

- Columns: `ID`, `STARTED` (local time, to the minute), `STATE`, `CHANGED` (number of files), and
  `PROJECT` with `--all` only. The newest session is listed first.
- `CHANGED` is `-` when the number is not known: the session has not ended, was cut short, or its
  files could not be counted.
- With no session to list, stdout stays empty, and stderr says `no kept sessions for this project`
  (with `--all`: `no kept sessions`).
- A session whose record cannot be read is left out; the recovery warning names it
  (SESSION_SPEC § 2).

Exit codes: 0; 4 outside a git repository (without `--all`); 5 if the sessions folder cannot be
read.

### 3.5 `review [id] [--stat]`

Shows the session's change set (FR-REV-*). It changes nothing (FR-REV-003).

1. Summary: the session and its project, the number of files, and lines added and removed
   (FR-REV-006). Then one line per file: added, changed, deleted or renamed (`old => new`), with
   its line counts, `binary, <size>` or `link -> <target>`, and any change to the executable bit.
2. Highlighted host-code files, each with its reason (FR-REV-004).
3. Warnings: files whose added lines hold invisible or control characters, and anything apply will
   refuse, with the reason (FR-REV-005). Then the files left out because git ignores them
   (SESSION_SPEC § 7): the first 20, and how many more.
4. The full diff (FR-REV-001, FR-REV-002). Binary files are shown as `binary, <size>`. Symlinks
   are shown as `link -> <target>`.

Parts 2 and 3 come after the list of files, so a long list cannot push them off the screen (owner
decision 2026-12-19). With `--stat`, only parts 1 to 3 are shown.

**Pager.** When stdout is a terminal, parts 1 to 3 are printed, and then the pager opens with
everything. After it closes, the summary is still on the terminal. Otherwise all of it goes to
stdout, without a pager or color. `PAGER` is split into arguments and run without a shell, with a
small environment (`PATH`, `HOME`, `TERM`, `LESS`). If it cannot be started, a warning is printed
and the diff goes to stdout. An empty `PAGER` means no pager.

**Log.** Each review writes `changes.summary` to the session's audit log. If the log cannot be
written, a warning is printed and the review goes on.

Exit codes: 0; 4 if there is no such session; 7 if the session is still starting or running, or if
its sandbox could not be removed yet.

### 3.6 `apply [id] [--restore]`

Applies a session's change set to the original project (FR-APP-*). The steps are in
architecture § 8.

1. Runs every check first: paths, symlinks, freshness, and free paths for new files. Any failure means a
   refusal (exit 7). Each refusal names the file and the reason, and the workspace is kept
   (FR-APP-010). The audit log must be open by now: if it cannot be written, nothing is applied
   (exit 5, owner decision 2026-12-20).
2. Prints the review summary, the highlights and the ignored files that are left out, and the number and first 20 names of other
   project files that changed since the session started (FR-APP-005). Then it asks:
   `Apply <n> changed files to <project>? [y/N]`
   stdin, stdout and stderr must all be terminals, so the summary is seen before the answer. If
   not: exit 2 (owner decision 2026-12-19).
3. Runs every check again, because the original may have changed while
   the prompt waited. Then it backs up the touched files, applies the change set, and verifies
   the result. Each file is looked at once more right before it is replaced. On a failure, it
   restores the backup and says so: exit 5 if a write failed, exit 7 if a file changed meanwhile.
   If the project cannot be put back completely, the backup stays and the `fix:` line names
   `--restore` (exit 5; owner decision 2026-12-20).
4. On success, prints the applied files and
   `Changes are uncommitted. Check them with git diff, then commit.`
   The workspace is then removed (D25).

A file that exists keeps its permissions, also when it is renamed, so a private file stays private
(owner decision 2026-12-20). Only a reviewed change to the executable bit is applied, and
set-user-ID and set-group-ID are dropped. A new file gets the ordinary permissions, less the umask.
A folder that becomes empty is removed, as git does.

If there is nothing to apply, it says so, names the ignored files that were left out, keeps the
session, points to `projectfence discard <id>`, and exits with 0 (owner decision 2026-12-19).

`--restore`: if an earlier apply of that session was interrupted (a journal exists), it restores
the backed-up originals (FR-APP-007). A file that is neither the backed-up version nor the one
being applied was edited after the crash, or is half-written. Such files are named, and the user
is asked before they are overwritten. A file at a path that was free before the apply would be
deleted, and the list says so (owner decision 2026-12-20). "No" changes nothing and keeps the backup (owner decision
2026-12-19). Without an ID, it takes the newest interrupted apply of the current project. If there
is nothing to restore, it says so and exits with 0. If the audit log cannot be written, it warns
and goes on (owner decisions 2026-12-20).

Any command that finds an interrupted apply prints a warning naming
`projectfence apply <id> --restore`. `run` refuses to start in that project until it is restored
(exit 7).

Exit codes:
- 0, including when the user declines;
- 2 without a terminal to approve on;
- 5 if a write failed, or the project could not be put back;
- 7 when refused, or when the session or another apply is running;
- 4 if there is no such session;
- 8 if the apply succeeded but removing the workspace failed;
- 128+n on a signal (the journal stays for `--restore`, and a warning names the command).

### 3.7 `discard [id] [--yes]`

Asks `Delete session <id> and its <n> unapplied changes? [y/N]`. Then it deletes the session's
workspace and data (FR-DIS-001, FR-DIS-002). The audit log is kept (FR-AUD-004).

- `<n>` is counted when the command runs, so it is right for a session that was cut short too. If it
  cannot be counted, the question says so. Items that apply would refuse are not in the count; a
  line before the question gives their number. With `--yes`, nothing is counted or asked.
- It takes the project lock. While a session or an apply runs in that project, it refuses (exit 7):
  an apply may be using this very session.
- If the audit log cannot be written, it warns and goes on: a full disk must not stop what frees it
  (owner decisions 2026-12-20).
- With an explicit ID, it works from any folder. This is how sessions of a missing project are
  removed.
- Exit codes: 0, also when the user declines; 2 without a terminal and without `--yes`; 4 if there
  is no such session; 7 if the session is running, the project is busy, or if its apply was
  interrupted and the project still exists (the backup is needed for `apply --restore`); 8 if deletion was
  incomplete (what is left is named, and the next command tries again).

### 3.8 `logout [--yes]`

Asks for confirmation, then deletes the stored subscription login (FR-AUTH-005). Exit 0.

- It deletes every stored login: `auth/.credentials.json`, and the `.credentials.json` in each
  project's config folder (an empty mount point, or a login made there in an `--api-key-env`
  session). Project settings and history stay (owner decision 2026-12-14, T4.3).
- With nothing stored it asks nothing and prints `not logged in; nothing to delete`.

```
Delete the stored Claude Code login? [y/N] y
logged out: the stored login was deleted
project settings and history stay in ~/.local/share/projectfence/claude/
```

### 3.9 `update`

Prepares what sessions run, and changes nothing else (FR-SBX-010, FR-SBX-014):

1. Copies the Claude Code CLI found on the host (`claude` on PATH, resolved) into ProjectFence's
   data folder as the pinned binary, and prints the old and the new version.
   - Only a native binary is accepted; an npm install (a script) cannot run in the sandbox.
   - The version comes from running the copy with `--version`, with an empty environment and an
     empty throwaway `HOME` (the host's `~/.claude` is never read). It must look like `1.2.3`.
   - `claude-bin/current` records the version; older copies are deleted after success.
2. Builds or refreshes the default sandbox image `localhost/projectfence/default:latest`
   locally, from `ubuntu:24.04` (by tag, `--pull=newer`) with git, Python 3 and CA
   certificates. The build has a 30-minute timeout. Afterwards only ProjectFence's previous
   image is removed (by ID), never other images.

Output (owner decisions 2026-12-14, T4.2):

```
Claude Code: 2.1.300 -> 2.1.319 (pinned)
building the sandbox image (this can take a few minutes)...
sandbox image: localhost/projectfence/default:latest (built)
```

The first time the old version is `none`; with the same version the line is
`Claude Code: 2.1.319 (unchanged)`. If the build fails, podman's last 10 lines are shown on stderr
(escaped, each after `  | `), then the error.

This is the only command in which ProjectFence itself uses the network: it may download the base
image and the packages (NFR-SEC-002). How long `update` takes depends on that download.

Exit codes: 0; 5 if a prerequisite is missing (for example, no `claude` on PATH); 6 if the image
build fails.

### 3.10 `status`

Shows what the running session of the current project has done so far. It is for a second terminal, because
Claude Code's screen fills the first one (F-17, D71, D73).

```
session k3f9qa · running for 12 min
3 changed · 12,342 added · 1 deleted · 2 network attempts blocked

  changed  package.json
  changed  src/app.py
  changed  src/db.py
  added    node_modules/  (12,341 files)
  added    src/new.py
  deleted  old.py

blocked: registry.npmjs.org (2)
This is a snapshot, and it counts files that git ignores too.
After the session, the exact changes: projectfence review k3f9qa
```

- It shows names and counts only: no file contents and no line counts. Names and hosts are escaped.
- A folder that the copy did not have is one line, with the number of files in it. A rename shows as one deleted
  and one added file. Hosts are shown as at the end of `run` (§ 3.3).
- **On a terminal** it refreshes 2 seconds after each look, on the terminal's other screen, and shortens the list and
  the lines to fit (`+N more`). When the session ends, it prints the last list and exits. Ctrl+C ends only `status`
  (exit 130).
- **Anywhere else** (a pipe, a file, or `TERM=dumb`) it prints the full list once.
- **It only reads.** It takes no lock, changes neither the session, the workspace nor the project, and does not recover
  leftover sessions (SESSION_SPEC § 2). Git never reads the workspace: files are compared with ProjectFence's own
  baseline, links are not followed, and special files are named but never opened.
- Files that could not be read are counted in a warning. It looks at most at 200,000 items and 200 levels of folders, and
  says so if there are more.

Exit codes: 0; 4 outside a git repository, if the project has no running session, or if it is still starting; 5 if the
sessions folder or the log cannot be read; 130 on Ctrl+C.

## 4. Examples

```
$ projectfence init
created .projectfence.yaml
Review the file, then commit it so the rules travel with the project.

$ projectfence run
session k3f9qa · project ~/code/shop · runtime podman · image localhost/projectfence/default:latest
Claude Code 2.1.319 · excluded 4 files · read-only 2 paths · allowed domains: Anthropic only
warning: the project has uncommitted changes; the copy includes them as they are
... Claude Code runs here ...
session k3f9qa ended · 7 files changed · 1 network attempt blocked
blocked: registry.npmjs.org (1)
log: ~/.local/state/projectfence/logs/k3f9qa.jsonl
next: projectfence review   then   projectfence apply   (or projectfence discard)

$ projectfence apply
3 added · 4 changed · 0 deleted · +210 -35 lines
highlight: .github/workflows/ci.yml changed (can run code in CI)
Apply 7 changed files to ~/code/shop? [y/N] y
applied 7 files. Changes are uncommitted. Check them with git diff, then commit.
```

The text above shows the shape of the output. The exact wording may change; the information and
the streams it goes to may not.
