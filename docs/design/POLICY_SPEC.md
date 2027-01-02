# Policy File Specification (version 1)

Status: Approved by the owner 2026-11-07 · Date: 2026-11-07 ·
Sources: [functional requirements § 2](../requirements/FUNCTIONAL_REQUIREMENTS.md#2-policy-fr-pol),
owner decisions D18, D19, D26, D35, D37

> Implemented (M2 – M5).

## 1. File

- **Name and place:** `.projectfence.yaml` in the project root (D35). Commit it, so the rules
  travel with the project.
- **Encoding and size:** UTF-8, at most 64 KiB.
- **Parsing:** YAML is parsed with a safe loader. Only mappings, lists, strings, integers and
  numbers are accepted. Tags and custom types are rejected, and so are booleans, nulls, dates,
  anchors and aliases, merge keys, keys that are not text, and duplicate keys (T2.1).
- **It must be a regular file.** A symlink, a folder or a special file in its place is an error,
  so a cloned project cannot point the policy at another file (T2.1).
- **The file is never copied** into a workspace, and a change set that touches it is refused
  (FR-POL-010).
- **If the file does not exist**, the defaults in § 4 apply.

## 2. Schema

```yaml
version: 1                  # required; must be 1

exclude:                    # never copied into the workspace (FR-POL-003, FR-WS-011)
  - ".env"
  - ".env.*"
  - "*.pem"
  - "*.key"
  - "secrets/"

read_only:                  # copied, visible, cannot be changed (FR-SBX-007, FR-APP-002)
  - "docs/adr/"
  - "config/production.json"

include:                    # gitignored files to copy anyway, unless excluded (D19, D26)
  - "vendor/generated/"

replace:                    # excluded path: the file that stands in for it (§ 5.1, D68)
  ".env": ".env.example"

network:
  allow:                    # domains reachable besides the Anthropic API (FR-NET-003)
    - "pypi.org"
    - "files.pythonhosted.org"
  on_block: "end"           # end the session at a forbidden attempt (§ 6.1, D70); default "log"

limits:                     # optional (FR-SBX-006)
  memory_mib: 4096
  cpus: 2
  pids: 1024

sandbox:                    # optional (FR-SBX-014)
  image: "docker.io/library/python:3.12"   # the default is ProjectFence's local image
```

| Key | Type | Required | Default |
|---|---|---|---|
| `version` | integer, must be `1` | yes | — |
| `exclude` | list of patterns | no | the default list (§ 4) whenever the key is absent, even if the file exists. When the key is present, exactly that list applies (D37) |
| `read_only` | list of patterns | no | `[]` |
| `include` | list of patterns | no | `[]` |
| `replace` | mapping of paths: an excluded path to the file that stands in for it (§ 5.1) | no | none |
| `network.allow` | list of domain names | no | `[]` |
| `network.on_block` | `"log"` or `"end"` | no | `"log"`: a blocked attempt is logged and the session goes on (§ 6.1) |
| `limits.memory_mib` | integer ≥ 512 | no | 4096 (D58) |
| `limits.cpus` | number > 0, at most the host's CPU count | no | 2 (D58) |
| `limits.pids` | integer ≥ 64 | no | 1024 (D58) |
| `sandbox.image` | an OCI image reference | no | ProjectFence's local default image, built by `update` (D56). Another image must already be present locally: `run` never downloads one (FR-SBX-014) |

- **Unknown keys are errors**, not warnings (FR-POL-005). There is no `writable` key (D26).
- **The Anthropic API is always allowed** and is not listed (FR-NET-002).

## 3. Patterns

Patterns select paths relative to the project root, with `/` as the separator. Matching is
case-sensitive.

| Form | Meaning | Example |
|---|---|---|
| No `/` (apart from a trailing one) | Matches that name at any depth | `.env` matches `.env` and `api/.env` |
| Contains `/` | Anchored to the project root | `config/production.json` |
| Leading `/` | Anchored to the root (explicit) | `/Makefile` |
| Trailing `/` | A folder and everything inside it, and also a file or symlink with that name | `secrets/` matches `secrets/a`, `x/secrets/b/c` and a file `secrets` |
| `*` | Any characters except `/`, including none and a leading dot | `*.pem` matches `.server.pem` |
| `?` | One character except `/` | `key?.txt` |
| `**` | Any number (zero or more) of whole path segments | `docs/**/private.md` matches `docs/private.md` |

Every other character is literal. A trailing `/` matches a file or symlink with that name too
(owner decision, 2026-11-19): it fails closed, and the agent cannot put a file where an excluded
folder is.

Rejected patterns (FR-POL-009):
- empty patterns;
- absolute host paths, such as `/home/...` (a leading `/` means the project root, and such a
  path does not exist there). Rule (owner decision, 2026-11-19): a pattern with a leading `/` is
  rejected when its first segment is the first segment of the project's real location, such as
  `home` for a project under `/home/...`. So is `~` or a pattern that starts with `~/`. A
  project folder with that name can still be selected without the leading `/`, as `home/**`;
- any `..` segment, any `.` segment, and empty segments (`a//b`);
- `!` negation (a leading `!`);
- character classes `[...]` (any `[`);
- backslashes;
- `**` that is not a whole segment, such as `a**`.

Paths are matched after `.` and `..` are resolved: the matcher accepts only normal paths
relative to the project root and refuses anything else.

**A folder matches when any of its parent folders matches.** If `secrets/` is excluded, nothing
under it is ever copied, whatever other lists say.

## 4. Defaults

When no policy file exists, ProjectFence uses this policy. `projectfence init` writes the same
values, with comments:

```yaml
version: 1
exclude:
  - ".env"
  - ".env.*"
  - "*.pem"
  - "*.key"
  - "secrets/"
read_only: []
include: []
network:
  allow: []
```

`.env.*` also matches files such as `.env.example`. To copy such a file, remove the pattern or
replace it with narrower ones.

## 5. How a path is decided (FR-POL-008)

For each file in the project:

1. **The policy file:** never copied.
2. **Candidate set:** tracked files, plus untracked files that git does not ignore. A gitignored
   file is a candidate only if it matches `include`.
3. **Matches `exclude`** (the file or any parent folder): not copied. This rule wins over
   everything else.
   Then the items SESSION_SPEC § 4 does not copy are skipped: deleted files, special files, and
   symlinks that point outside, into `.git`, or to an excluded path (T2.6).
4. **Matches `read_only`:** copied, and read-only inside the sandbox. Submodule content is
   read-only too (D38).
5. **Otherwise:** copied, and writable (D18).

**At apply time, the same patterns are used against the change set.** A change to any path that
matches `exclude` or `read_only` is refused, including a new file that did not exist before
(FR-APP-002). This also covers paths the sandbox could not protect, such as a new file matching
a read-only pattern. Submodule content counts as read-only (D38).

### 5.1 Replacements (`replace`, D68, since 0.2.0)

`replace` names, for an excluded path, another file of the project that stands in for it. With
`".env": ".env.example"`, the sandbox has a `.env` with the content of `.env.example`. The real `.env` is
never read.

- **Nothing is found automatically.** Only what the policy names is replaced.
- **Both sides are plain paths** relative to the project root, not patterns. Refused: patterns (`*`, `?`, `[`,
  a leading `!`), a leading `/` or `~`, a trailing `/`, backslashes, empty, `.` and `..` segments, control
  characters, and any path into `.git`.
- **The replaced path must be excluded** by the `exclude` list in force, and it may not be inside another
  replaced path. A file cannot stand in for itself, and the policy file can be on neither side.
- **The stand-in must be a regular file that git tracks in the project itself.** An untracked or ignored
  file, a symlink, a missing file and a file in a submodule are refused as a policy problem (exit 3), by
  `check` and by `run`. So a policy cannot name an ignored `.env` as the stand-in.
- **The stand-in may itself be excluded:** the default list matches `.env.example` through `.env.*`.
- **It is made in every session,** also when the project has no file at the excluded path, as in a fresh clone
  (owner decision 2026-12-31). Folders on the way are created. A path below a file or a symlink of the
  project is refused (exit 3).
- **The agent cannot change it:** it is read-only in the sandbox (D69). It is part of the baseline, so it is not
  a change, and `apply` never writes to its path.
- **A stand-in with a second name (a hard link) is refused** when the session starts: the other name can be
  the excluded file itself. `check` does not look for this.
- **What is left:** a secret that is committed to git can be named as a stand-in. The approval screen shows
  every entry (CLI_SPEC § 3.3).

## 6. Domain names (`network.allow`)

- **Accepted forms:**
  - a host name, such as `pypi.org`;
  - `*.` followed by a domain, such as `*.githubusercontent.com`, which matches any subdomain
    but not the bare domain.
- **Rejected forms:**
  - a scheme, port or path;
  - IP addresses, because direct IP connections are always blocked (FR-NET-004). This includes
    bracketed IPv6 and short or hex IPv4 forms such as `127.1` and `0x7f000001`: the last label
    must start with a letter, as every top-level domain does;
  - `*` anywhere other than the leading `*.`;
  - names that are not valid DNS labels: each label has 1 to 63 characters from `a-z`, `0-9` and
    `-`, and does not start or end with `-`; the whole name has at most 253 characters;
  - non-ASCII names. Write an international name in its ASCII form (`xn--…`).
- **Normalization:** names are lowercased, and a trailing dot is removed.

### 6.1 Ending the session (`network.on_block`, D70, since 0.2.0)

With `on_block: "end"`, the first attempt to reach something that is not allowed ends the session. The
sandbox is removed, the work is kept for review, and `run` names the host and exits with 7.

- **It ends the session:** a domain that is not allowed, an IP address, a port other than 443, a name that
  resolves to a non-public address, an invalid name, plain HTTP, and a malformed request.
- **It does not,** because these are technical failures (owner decision 2027-01-02): an allowed name that does
  not resolve, more than 64 tunnels at once, and a request that does not arrive in time.
- **Nor do two hosts that Claude Code tries by itself:** `mcp-proxy.anthropic.com` and `downloads.claude.ai`, by
  exact name and on port 443.
- All of these are still blocked, logged and counted.
- **What it does not see:** an attempt that does not use the proxy, such as a direct connection to an IP
  address or a DNS query. The sandbox has no route for it, so it fails, but it reaches nothing that could
  report it (ADR-0011).
- The agent can still act in the moment between the attempt and the end of the sandbox.
- On a network whose DNS gives private addresses for every name, such as a login page of a public Wi-Fi,
  Claude Code's own request counts as a forbidden attempt.

## 7. Validation messages (FR-POL-005)

Each problem is reported with its location: the key path, plus the line number when the parser
knows it.

```
error: .projectfence.yaml:9: read_only[1]: pattern may not contain '..'
  fix: use a path inside the project, relative to its root
error: .projectfence.yaml:4: unknown key 'writable'
  fix: remove it; every path that is not excluded or read-only is writable
```

All problems are reported together, not just the first one.

## 8. Versioning

- `version: 1` is this document.
- A new optional key does not change the version (owner decision 2026-12-31): an older ProjectFence refuses
  the file with `unknown key`, and never ignores the key.
- A change in what an existing file means uses `version: 2`. ProjectFence then either reads both versions or
  explains how to migrate.
- A file with an unknown version is an error.
