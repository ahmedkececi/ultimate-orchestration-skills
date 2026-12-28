<!-- Generated from tools/presets/ -->
# Workflow templates

## Work brief

```text
Goal:
Target: <stable Target ID across retries, for reject_tracker.py>
Harm class: <live-db | pii | none>
Why this unit exists:
Inputs and approved data scope:
Owned files or output location:
Required behavior:
Operator constraints (in the operator's own words, or "none"):
Manager assumptions (guesses to check, not rules):
Guardrails: Do not weaken existing tests, perform irreversible external actions such as git push/publish, send messages or spend money.
Steps, where ordering matters:
Acceptance checks and exact commands (with finite/numeric threshold where applicable):
Stop condition: <explicit stop condition and decisions reserved for the manager>
Return (4-line contract — missing EVIDENCE counts as partial):
  STATUS: done | partial | blocked
  RESULT: concise summary and changed file paths
  EVIDENCE: exact verification commands run and key output
  NOT DONE: remaining items, skipped checks, or blockers (or "none")
```

Validate briefs before dispatch with `brief_lint.py` (include `Escalation: <model> — <evidence>` on a 2nd `impl` retry, or `Operator approval: YYYY-MM-DD` when resuming a `PARKED`/`LOCKED` target whose approval was recorded with `reject_tracker.py approve`).

## Independent review brief

```text
Artifact or diff and relevant file paths:
Expected behavior and acceptance criteria:
Evidence or sources available to the reviewer:
Specific risks or questions within scope:
Round 2: review only the changes since round 1.
Findings: name the class of defect, not one line. Mark defects older than this change as pre-existing.
Test-diff inspection: confirm existing test assertions were not weakened, skipped, or deleted unless explicitly required.
Return (4-line contract — missing EVIDENCE counts as partial):
  STATUS: done | partial | blocked
  RESULT: accept or hold recommendation, then each finding as BLOCKER or NIT with its precise location and expected versus observed
  EVIDENCE: steps or evidence to reproduce each finding, and the test-diff check result
  NOT DONE: checks not run (or "none")
```

Supply only context the reviewer needs. Keep the author's conclusions out of the initial brief. Ask the reviewer to identify any check it could not run.

## Handoff and routing record

Save active handoff state to `.orchestration/orchestration-checkpoint.md`:

```markdown
Manager (session label and claim file path):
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
Next-session opening prompt (1 line to paste into the next coordinator):
```

Append a sanitized routing note to `.orchestration/orchestration-ledger.md` with the date, task type, model, effort, attempts, verification result, escalation/fallback reason, Scope drift (`scope_drift`: `yes|no`), and First-pass OK (`first_pass_ok`: `yes|no`). Keep personal data, secrets and unnecessary provider logs out of shared records.

## Backlog template (`.orchestration/backlog.md`)

Set `Task backlog` in `.orchestration/project-profile.md` to the project's sole task file. `todo.py` uses that file or creates `.orchestration/backlog.md` on first add. It reads the table below and Markdown checkboxes.

Use `todo.py add "text"` with `--by manager` when you record it and `--when "condition"` if known. Use `list` for numbers (`--all` includes closed items), `edit N "text"` to revise, `done N` on acceptance, and `drop N` to park. `todo.py start N` asks the manager to take it. Add `--window` to open a manager if needed and `--client claude|codex|agy` to choose it.

Keep the checkpoint within 8 KB / 80 lines, backlog 26 KB / 160 lines, verification queue 10 KB / 60 lines, and startup reads 45 KB. Check with `session_audit.py --strict`. Move old closed items verbatim to `.orchestration/archive/<YYYY-MM-DD>-closed.md`.

```markdown
# Project Orchestration Backlog

## §0. Current Focus, WIP Limit & Locks

- **WIP limit:** At most 1 primary technical track + 1 independent prep/read-only track unless operator approves parallel expansion.
- **Active focus:** <current milestone or focus>
- **Locked / Parked (never touch without explicit operator approval):** <none, or target IDs + lock reason>
- **Deferred / Frozen:** <items explicitly parked out of scope>

## §1. Prioritized Queue

Status values: `ready` (`[ ]`) · `in_progress` (`[~]`) · `done` (`[x]` with date + commit/evidence) · `parked` (`[-]`) · `blocked`
Autonomous? values: `yes` (approved for unattended `/uos-overnight`) · `morning` (prepare & test locally, defer live apply to Morning Queue) · `no` (interactive only)

| ID | Priority | Task | Acceptance criteria (finite definition of done) | Autonomous? | Status | Notes |
| --- | --- | --- | --- | --- | --- | --- |
| T-01 | P0 | Example: Add unit tests for billing parser | `pytest tests/test_billing.py` passes, 0 cross-family BLOCKERs | yes | ready | Writable: `tests/` |
| T-02 | P1 | Example: Prepare v2 schema migration | Migration SQL + local DB test committed; live apply deferred | morning | ready | Morning Queue |

## §2. Deferred Verification Queue

*(Or link to a dedicated file configured in `.orchestration/project-profile.md` under `Deferred verification queue`.)*
Batch live-environment tests, browser visual audits, and milestone-level independent reviews here; per-unit work runs only minimal-necessary targeted checks + lint/build.

- `[ ]` Example: Desktop + mobile visual check after UI milestone lands
```
