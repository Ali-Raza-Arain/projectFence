# Project Risks

Status: Approved by the owner 2026-11-07 · Date: 2026-11-07

These are risks to the project: schedule, feasibility, adoption and quality. Security threats to
users are in [SECURITY_MODEL.md](../security/SECURITY_MODEL.md).

Likelihood (L) and impact (I) are estimates: H = high, M = medium, L = low.

| ID | Risk | L | I | Mitigation | Owner of the next step |
|---|---|---|---|---|---|
| R-01 | **Differentiation is unproven.** Mudroom has the same core idea, with more platforms and agents; Claude Code's own sandbox and Eclipse Enclave cover much of it (PRD § 13) | H | M | The owner's daily use after the release (T6.5, optional; D65). Publish the escape tests. Check the landscape again at every release (done 2026-12-23 and 2027-01-02) | Owner, before planning the version after 0.2.0 |
| R-02 | **The runtime will not run rootless on Ubuntu 24.04.** AppArmor restricts unprivileged user namespaces | M | H | **Closed 2026-11-12:** rootless Podman works with no root setup (T0.2, confirmed unconfined). bwrap is blocked (T0.3), so it is not used (ADR-0010) | Spike |
| R-03 | **Claude Code does not work in the sandbox:** its login, the terminal, the proxy, or running with its own sandbox turned off (D52) | M | H | **Closed 2026-11-12:** login, terminal, proxy and token refresh all work (T0.4, T0.7). Claude Code's own sandbox stays off (D52) | Spike |
| R-04 | **Claude Code changes and breaks the integration:** new domains, config paths or proxy behavior | M | M | Updates only on request (FR-SBX-010). Record the tested version (NFR-COMP-002). An integration test on each update | Ongoing |
| R-05 | **Copying is too slow on large repositories** | M | M | **Closed 2026-11-12:** 1.6 s at 5,000 files, 12.0 s at 50,000 (T0.6) | Spike |
| R-06 | **Part-time work, with NetBench CI first.** Progress is slow and context is lost between sessions | H | M | Small milestones. Notes always current. A scope rule in the roadmap | Owner |
| R-07 | **A security bug in ProjectFence gives false confidence** | M | H | Threat model, the escape suite (`make escape`, 25 threats, T6.2), a security-review checklist and mutation runs at the end of every milestone, honest docs (§ 4 of the security model) | Every milestone |
| R-08 | **Name conflict.** "Fence" is used by other tools in this space | M | L | On 2026-11-07 and again on 2026-12-30, `projectfence` was free on PyPI, and GitHub had no conflicting project (D53). The trademark registers were not searched (D66) | Accepted by the owner, 2026-12-30. The PyPI name is ours since 0.1.0 |
| R-09 | **Review fatigue.** Users approve without reading | H | M | Summary first, highlights, and short sessions recommended in the docs. Residual risk (security model § 4) | Design |
| R-10 | **Patch edge cases:** modes, renames, binary files, line endings, LFS | M | M | Fixture-based tests for each case. SESSION_SPEC § 4. **Mitigated 2026-12-20:** tests for modes, renames, binary files, CRLF and symlinks in the change set, review and apply (T5.1 – T5.6). LFS files stay pointer files; `run` warns (T2.5) | New cases as they appear |
| R-11 | **Neutralizing workspace git attributes is not possible with the host git (2.43)** | L | M | **Closed 2026-11-12:** `GIT_ATTR_SOURCE` works on git 2.43 for the change set; it must not be used with `apply` (T0.6) | Spike |
| R-12 | **Tests that need excluded files cannot run**, which makes the tool less useful | H | M | **Mitigated 2027-01-02:** a stand-in such as `.env.example` takes the place of an excluded file (F-15, 0.2.0). Tests that need the real content still cannot run (documented, D21) | New cases as they appear |
| R-13 | **The shared login folder lets sessions affect each other** | L | M | **Mitigated 2026-11-12:** only the credentials file is shared; each project has its own Claude config (D57, FR-AUTH-006) | Spike |
| R-14 | **Sandbox images:** the default image grows, needs updates, and projects need other toolchains | M | M | A small default (ubuntu, git, Python 3). Users name their own image (D56). `update` rebuilds the default only when asked | Owner |
| R-15 | **A hijacked release.** Whoever takes over the GitHub or PyPI account, or a tool that builds the package, can reach every user | L | H | No stored PyPI token (Trusted Publishing), a manual approval for each upload, actions and build tools pinned by hash, tests that guard the workflow (`tests/unit/test_workflows.py`). The accounts themselves depend on the owner's login security | Every release |

Review this list at the end of every milestone. Close risks with evidence, and add new ones as
they appear.
