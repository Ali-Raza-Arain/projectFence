# Security Policy

## Supported versions

There is no release yet. Once 0.1.0 ships, only the latest release gets security fixes.

## Reporting a vulnerability

Please **do not open a public issue.**

- Report it through GitHub's **private vulnerability reporting**: the repository's **Security**
  tab → **Report a vulnerability** (D48).
- While the repository is private, contact the owner directly through GitHub.

Please include:
- what you did, step by step;
- what you expected, and what happened;
- the ProjectFence version, the Claude Code version, the OS version, and the sandbox runtime;
- whether the issue breaks one of the two promises: the original project changed without
  approval, or a secret reached the sandbox.

This is a part-time project. Reports are handled as fast as possible. Critical issues come first.

## What counts as a vulnerability

- Anything inside the sandbox reading a file that the policy excludes, or a host file outside the
  workspace.
- The original project changing without an approved apply, or an apply writing outside the
  project.
- Code or settings from a workspace running on the host.
- Network traffic from the sandbox that skips the gateway or the allowlist.
- A change hidden from review.
- A session starting when a boundary failed to set up.
- Secret values written to logs.

## Known limits (not vulnerabilities)

These are documented in [docs/security/SECURITY_MODEL.md § 4](docs/security/SECURITY_MODEL.md#4-what-is-not-protected-residual-risks):
- the shared kernel;
- secrets in files that no exclude pattern matches;
- code sent to the Anthropic API;
- the agent can read its own login;
- hostile code in a change set the user approved;
- data sent to domains the user allowed.

A way around one of these that is new and practical is still worth reporting.
