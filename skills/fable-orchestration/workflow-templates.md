# Workflow templates

## Work brief

```text
Goal:
Why this unit exists:
Inputs and approved data scope:
Owned files or output location:
Required behavior and constraints:
Guardrails: Do not weaken existing tests or perform irreversible external actions such as git push/publish.
Steps, where ordering matters:
Acceptance checks and exact commands:
Stop conditions or decisions reserved for the manager:
Return (4-line contract — missing EVIDENCE counts as partial):
  STATUS: done | partial | blocked
  RESULT: concise summary and changed file paths
  EVIDENCE: exact verification commands run and key output
  NOT DONE: remaining items, skipped checks, or blockers (or "none")
```

## Independent review brief

```text
Artifact or diff and relevant file paths:
Expected behavior and acceptance criteria:
Evidence or sources available to the reviewer:
Specific risks or questions within scope:
Test-diff inspection: confirm existing test assertions were not weakened, skipped, or deleted unless explicitly required.
Return: BLOCKER vs NIT classification for each finding, precise location, expected versus observed,
steps or evidence to reproduce, test-diff check result, checks not run, and an accept or hold recommendation.
```

Supply only context the reviewer needs. Keep the author's conclusions out of the initial brief. Ask the reviewer to identify any check it could not run.

## Handoff and routing record

Save active handoff state to `.orchestration/orchestration-checkpoint.md`:

```markdown
Manager (session label and lock token):
Goal and current baseline:
Accepted decisions and unresolved decisions:

| Unit | Owner or lane | Depends on | State | Path or evidence | Next check |
| --- | --- | --- | --- | --- | --- |
| | | | | | |

| Pool | Current status | Reset time with timezone | Fallback |
| --- | --- | --- | --- |
| | | | |

Manager verification already run:
Independent review status:
Exact next action and completion condition:
```

Append a sanitized routing note to `.orchestration/orchestration-ledger.md` with the date, task type, model, effort, attempts, verification result, escalation/fallback reason, Scope drift (`scope_drift`: `yes|no`), and First-pass OK (`first_pass_ok`: `yes|no`). Keep personal data, secrets and unnecessary provider logs out of shared records.

## Backlog template (`.orchestration/backlog.md`)

Keep approved upcoming tasks in `.orchestration/backlog.md` (commit with the repository). Coordinators add/update items during normal work, and `/autonomous-orchestration` picks `Autonomous? = yes` items in priority order (`P0` -> `P1` -> `P2`) automatically when no `[focus]` argument is passed.

```markdown
# Project Orchestration Backlog

Status values: `ready` · `in_progress` · `done` · `parked` · `blocked`
Autonomous? values: `yes` (approved for unattended `/autonomous-orchestration`) · `morning` (prepare only, apply with operator) · `no` (interactive only)

| ID | Priority | Task | Acceptance criteria (definition of done) | Autonomous? | Status | Notes |
| --- | --- | --- | --- | --- | --- | --- |
| T-01 | P0 | Example: Add unit tests for billing parser | `pytest tests/test_billing.py` passes, 0 cross-family BLOCKERs | yes | ready | Writable: `tests/` |
| T-02 | P1 | Example: Prepare v2 schema migration | Migration SQL + local DB test committed; live apply deferred | morning | ready | Morning Queue |
```
