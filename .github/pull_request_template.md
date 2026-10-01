## What and why

<!-- One or two sentences. Link the task, for example "Implements T2.6". -->

Task: T
Requirements and threats covered: FR- , TH-

## How it was tested

- [ ] `make check` passes (no root, no network)
- [ ] `make trace` shows no new gap
- [ ] Sandbox or escape tests run locally (say which, and on what OS and runtime), or "not
      applicable"

## Definition of Done

- [ ] Acceptance criteria met, with evidence in this pull request
- [ ] Tests carry `# Covers:` tags
- [ ] Security-sensitive code reviewed against `SECURITY_MODEL.md`; findings fixed or answered
- [ ] Matches the task entry, its specs and requirement IDs; the docs do not over-claim
- [ ] Spec updated if behavior changed (an ADR if direction changed)
- [ ] `docs/FEATURES.md` status, `docs/planning/TASKS.md` checkbox, `CHANGELOG.md` updated

## Security checklist

- [ ] Nothing new is exposed to the sandbox, or `SECURITY_MODEL.md` and an escape test are
      updated in this pull request
- [ ] Nothing from a workspace is run, trusted or followed on the host
- [ ] The original project is written only by an approved apply
- [ ] No `shell=True`, no `os.system`, no command strings
- [ ] Fails closed: no weaker fallback when setup fails
- [ ] No secrets, host names or personal paths in code, fixtures, logs or commits
