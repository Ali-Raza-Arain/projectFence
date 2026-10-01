# ADR-0004: The workspace is untrusted; the baseline stays outside the sandbox

- **Status:** Accepted (2026-11-07)
- **Date:** 2026-11-07
- **Deciders:** owner
- **Related:** D32, NFR-SEC-005, NFR-SEC-008, FR-APP-012, FR-REV-007, FR-VER-003, architecture § 7

## Context
After a session, ProjectFence reads the workspace on the host to build the change set. The agent
controls everything in the workspace, including:

- **its `.git` folder.** Git settings such as `core.fsmonitor`, hooks, a pager or an external
  diff run programs when git runs there. Running git in that repository on the host would let the
  agent run code outside the sandbox.
- **`.gitattributes`.** It can mark files as binary or hide their diff, so a change escapes
  review.
- **symlinks.** A link to `~/.ssh/id_rsa` points nowhere inside the sandbox, but on the host,
  following it would read the real key.
- **file names and contents.** Terminal control characters can hide or fake lines in review.

## Options considered
1. **Trust the workspace's git repository and run `git diff` there.**
   - Con: allows the attacks above.
2. **Keep a trusted baseline outside the sandbox, and build the change set from file contents
   against it, ignoring every setting from the workspace.**
   - Pro: nothing the agent writes is ever run or trusted.
   - Con: more care in the change set builder.

## Decision
Use option 2.
- ProjectFence never uses the workspace's `.git`, git settings, hooks or `.gitattributes`.
- It never follows workspace links.
- It reads only regular files, folders and symlinks (as links).
- It escapes control characters when printing.
- A change set that adds a symlink pointing outside the project is refused.
- Git is always run hardened, with its own git folder for the baseline (architecture § 7, § 9).

## Consequences
- The agent can still use git inside the sandbox for its own commits. ProjectFence just ignores
  that repository.
- The spike checks that git attributes from the workspace can be neutralized (for example with
  `GIT_ATTR_SOURCE`). If they cannot, the comparison is written without git.
- The escape suite includes these attacks (FR-VER-003).
