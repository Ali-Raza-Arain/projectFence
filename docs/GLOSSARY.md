# Glossary

| Term | Meaning |
|---|---|
| **Agent** | The AI coding tool that ProjectFence runs. In the MVP, only Claude Code |
| **Allowlist** | The domains the sandbox may reach: the Anthropic API plus the policy's `network.allow` |
| **Apply** | Writing an approved change set into the original project's working tree. It never commits (FR-APP-008) |
| **Approval (policy)** | The user's confirmation that a new or changed policy file may be used (FR-POL-011) |
| **Audit log** | A per-session JSON Lines file of events, kept in the XDG state folder (SESSION_SPEC § 6) |
| **Backup and journal** | Copies of the original files an apply touches, plus a record of the apply in progress. Used to restore after a failure or crash (FR-APP-006, FR-APP-007) |
| **Baseline (trusted)** | ProjectFence's own record of the copied tree, kept outside the sandbox. The change set is built against it (ADR-0004) |
| **Change set** | Every difference between the trusted baseline and the workspace at the end of a session |
| **Default exclusions** | `.env`, `.env.*`, `*.pem`, `*.key` and `secrets/`. They are used when the policy has no `exclude` key (D37) |
| **Discard** | Deleting a session's workspace without applying it |
| **Escape suite** | Tests that try to break each boundary from inside the sandbox (FR-VER-*) |
| **Exclude** | Policy list of paths that are never copied into the workspace |
| **Fail closed** | If a boundary cannot be set up, nothing starts (NFR-SEC-003) |
| **Fingerprint** | A SHA-256 hash, plus the mode and type, of an original file at copy time. Used to detect stale change sets |
| **Gateway** | The allowlist forward proxy, outside the sandbox. It is the only network path out (ADR-0006) |
| **Host** | The developer's machine outside the sandbox |
| **Host-code file** | A file that can run code on the host later, or steer future agent sessions. Review highlights changes to these (SESSION_SPEC § 5) |
| **Include** | Policy list of gitignored paths to copy anyway, unless excluded |
| **Login folder** | ProjectFence's own folder for Claude Code's login, mounted into the sandbox. It is never the host's `~/.claude` |
| **Original (project)** | The developer's real repository. It changes only through an approved apply |
| **Policy** | The rules in `.projectfence.yaml`: exclude, read-only, include, allowed domains, limits |
| **Read-only path** | Visible in the sandbox, but changes to it are blocked and refused at apply |
| **Rootless** | Running without root privileges on the host |
| **Runtime** | The technology that builds the sandbox (Podman, bubblewrap, or another, chosen by ADR-0010) |
| **Sandbox** | The isolated environment where Claude Code runs. It sees only the workspace and the login folder |
| **Session** | One run of Claude Code in a fresh workspace, from `run` to apply or discard |
| **Spike** | A short, throwaway experiment whose output is evidence and an ADR, not product code |
| **Stale (change set)** | A change set whose touched files changed in the original during the session. Apply refuses it (D17) |
| **Stale (session)** | A session recorded as running whose ProjectFence process died. It is cleaned up by the next command other than `check` |
| **Workspace** | The copy of the allowed project files that the agent works in. It is untrusted once the agent has run (ADR-0004) |
| **XDG folders** | The per-user data folder (`~/.local/share`) and state folder (`~/.local/state`) defined by the XDG Base Directory specification |
