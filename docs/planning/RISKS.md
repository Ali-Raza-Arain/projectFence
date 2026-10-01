# Project Risks

Status: Approved by the owner 2026-11-07 · Date: 2026-11-07

These are risks to the project: schedule, feasibility, adoption and quality. Security threats to
users are in [SECURITY_MODEL.md](../security/SECURITY_MODEL.md).

Likelihood (L) and impact (I) are estimates: H = high, M = medium, L = low.

| ID | Risk | L | I | Mitigation | Owner of the next step |
|---|---|---|---|---|---|
| R-01 | **Differentiation is unproven.** Claude Code's own sandbox, h5i and Eclipse Enclave already cover much of the idea (PRD § 13) | H | M | The MVP's first test is the owner's daily use (D5). Publish the escape tests. Check the landscape again before going public | Owner, before the release |
| R-02 | **The runtime will not run rootless on Ubuntu 24.04.** AppArmor restricts unprivileged user namespaces | M | H | The spike runs first (K6). Three options are compared. The fix steps are documented in `check` | Spike |
| R-03 | **Claude Code does not work in the sandbox:** its login, the terminal, the proxy, or running with its own sandbox turned off (D52) | M | H | The spike tests each one. ADR-0010 and ADR-0011 record the results | Spike |
| R-04 | **Claude Code changes and breaks the integration:** new domains, config paths or proxy behavior | M | M | Updates only on request (FR-SBX-010). Record the tested version (NFR-COMP-002). An integration test on each update | Ongoing |
| R-05 | **Copying is too slow on large repositories** | M | M | The spike measures it (NFR-PERF-001, NFR-PERF-002). Ignored folders are not copied (D19) | Spike |
| R-06 | **Part-time work, with NetBench CI first.** Progress is slow and context is lost between sessions | H | M | Small milestones. Notes always current. A scope rule in the roadmap | Owner |
| R-07 | **A security bug in ProjectFence gives false confidence** | M | H | Threat model, escape suite, a security review of security-sensitive code, honest docs (§ 4 of the security model) | Every task |
| R-08 | **Name conflict.** "Fence" is used by other tools in this space | M | L | On 2026-11-07, `projectfence` was free on PyPI, and GitHub had no conflicting project (D53). A trademark check is done before going public | Owner, before the release |
| R-09 | **Review fatigue.** Users approve without reading | H | M | Summary first, highlights, and short sessions recommended in the docs. Residual risk (security model § 4) | Design |
| R-10 | **Patch edge cases:** modes, renames, binary files, line endings, LFS | M | M | Fixture-based tests for each case. SESSION_SPEC § 4 | M-apply tasks |
| R-11 | **Neutralizing workspace git attributes is not possible with the host git (2.43)** | L | M | The spike confirms it. Fallback: compare without git (ADR-0004) | Spike |
| R-12 | **Tests that need excluded files cannot run**, which makes the tool less useful | H | M | Documented (D21). Dummy replacements are the first Should feature (F-15) | After the MVP |
| R-13 | **The shared login folder lets sessions affect each other** | L | M | The spike tests a narrower mount. The credential proxy comes later (F-16) | Spike |

Review this list at the end of every milestone. Close risks with evidence, and add new ones as
they appear.
