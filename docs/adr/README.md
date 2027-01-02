# Architecture Decision Records

An ADR records one significant decision: its context, the options, the decision and the
consequences (ADR-0001).

**Statuses:**
- **Proposed:** recommended, waiting for the owner.
- **Accepted:** the owner agreed. It is never edited afterwards.
- **Superseded by NNNN:** replaced by a later ADR.
- **Rejected.**

Work may build against a Proposed ADR, but must not change its decision without the owner.

| ADR | Title | Status |
|---|---|---|
| [0001](0001-record-architecture-decisions.md) | Record architecture decisions | Accepted |
| [0002](0002-python-implementation-language.md) | Python as the implementation language | Accepted |
| [0003](0003-copy-based-workspace.md) | A copy-based workspace with its own baseline | Accepted |
| [0004](0004-untrusted-workspace-trusted-baseline.md) | The workspace is untrusted; the baseline stays outside the sandbox | Accepted |
| [0005](0005-approved-fresh-patch-promotion.md) | Changes reach the original only as an approved, fresh patch | Accepted |
| [0006](0006-network-allowlist-gateway.md) | Network through one allowlist gateway outside the sandbox | Accepted |
| [0007](0007-policy-file-format.md) | Policy file is `.projectfence.yaml` with a small pattern language | Accepted |
| [0008](0008-cli-design.md) | CLI with simple verbs, stable exit codes and a human approval for apply | Accepted |
| [0009](0009-secrets-and-login-handling.md) | Secrets never enter; the login is separate and the API key is never stored | Accepted |
| [0010](0010-sandbox-runtime-rootless-podman.md) | Sandbox runtime: rootless Podman | Accepted |
| [0011](0011-gateway-wiring-and-claude-settings.md) | Gateway wiring over a Unix socket; Claude Code settings in the sandbox | Accepted |
| [0012](0012-development-tooling.md) | Development tooling: argparse, pytest, ruff, mypy, venv + pip, hatchling | Accepted |
| [0013](0013-credential-proxy.md) | Credential proxy for API keys only, built on request | Accepted |

ADR-0012 was written before ADR-0010 and ADR-0011, because those two numbers were held for the M0
spike.

New ADR: copy [0000-template.md](0000-template.md) to `NNNN-short-title.md` and add a row here.
