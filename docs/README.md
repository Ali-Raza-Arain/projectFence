# ProjectFence: Documentation Index

> **To use ProjectFence, read the [user guide](USER_GUIDE.md).** The other documents are its
> specifications; [FEATURES](FEATURES.md) says what exists.

## Start here

| Document | Purpose |
|---|---|
| [USER_GUIDE.md](USER_GUIDE.md) | For users: the policy, every command, files, recovery, troubleshooting |
| [PRD.md](PRD.md) | Problem, users, goals, non-goals, scope, user flows, success criteria |
| [visual/index.html](visual/index.html) | The design in eleven pictures, each with a short and a detailed explanation. SVGs in `visual/img/`. Explains the specs; does not replace them |
| [FEATURES.md](FEATURES.md) | Features with MoSCoW priority, milestone and status |
| [ROADMAP.md](ROADMAP.md) | Milestones M0–M6, exit criteria, release plan, scope rule |
| [planning/TASKS.md](planning/TASKS.md) | The ordered backlog. Work comes from here |

## Requirements

| Document | Purpose |
|---|---|
| [requirements/FUNCTIONAL_REQUIREMENTS.md](requirements/FUNCTIONAL_REQUIREMENTS.md) | What the system must do (FR-* IDs) |
| [requirements/NON_FUNCTIONAL_REQUIREMENTS.md](requirements/NON_FUNCTIONAL_REQUIREMENTS.md) | Quality targets, each with a check (NFR-* IDs) |

## Architecture and design

| Document | Purpose |
|---|---|
| [architecture/ARCHITECTURE.md](architecture/ARCHITECTURE.md) | Principles, trust boundaries, components, storage, copy, change set and apply flows, layout |
| [design/CLI_SPEC.md](design/CLI_SPEC.md) | Commands, options, output, prompts, **exit codes** |
| [design/POLICY_SPEC.md](design/POLICY_SPEC.md) | The `.projectfence.yaml` format, patterns, defaults, domains |
| [design/SESSION_SPEC.md](design/SESSION_SPEC.md) | Session IDs and states, the steps of `run`, special items, host-code files, the audit log format |

## Security, risks, decisions

| Document | Purpose |
|---|---|
| [security/SECURITY_MODEL.md](security/SECURITY_MODEL.md) | Assets, attackers, threats TH-01 – TH-25 with controls and tests, what is not protected |
| [planning/RISKS.md](planning/RISKS.md) | Project risks and mitigations |
| [adr/README.md](adr/README.md) | Architecture Decision Records |

## Engineering

| Document | Purpose |
|---|---|
| [engineering/CODING_STANDARDS.md](engineering/CODING_STANDARDS.md) | Tools, structure, errors, security rules in code, the dependency table |
| [engineering/TESTING_STRATEGY.md](engineering/TESTING_STRATEGY.md) | Test layers, approach by kind of work, fixtures, traceability, coverage, the escape suite map |
| [engineering/RELEASE_CHECKLIST.md](engineering/RELEASE_CHECKLIST.md) | Steps before, during and after a release |

## Reference

| Document | Purpose |
|---|---|
| [GLOSSARY.md](GLOSSARY.md) | Terms used across these documents |

## Documentation rules

1. Specs describe the **target**, and each one has a `Status` line.
2. When code changes behavior, the spec changes in the same commit. A change of direction needs an
   ADR.
3. IDs are stable: `F-xx`, `FR-*`, `NFR-*`, `TH-xx`, `R-xx`, `Tx.y`, `ADR-NNNN`, `Dxx`. A retired
   ID is never reused.
4. A planned feature is never presented as implemented.
