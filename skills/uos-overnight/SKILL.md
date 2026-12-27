---
name: uos-overnight
description: >-
  Autonomous overnight/unattended overlay for an active orchestration coordinator
  session (Claude Code, Codex CLI, or Antigravity). Runs explicit goals or queued
  items from the configured task backlog (default .orchestration/backlog.md) until
  a local end time (default 07:00 system local timezone) with backup refs, morning
  queue safety gates, segmented lock heartbeats, quota handoffs, and full closing
  verification. Use only when the operator explicitly invokes
  /uos-overnight or $uos-overnight.
disable-model-invocation: true
argument-hint: "[end time HH:MM] [optional focus; defaults to configured task backlog (default .orchestration/backlog.md)]"
---

# Autonomous Orchestration Mode (Coordinator Overlay)

This skill is an **overlay** invoked while an orchestration coordinator session (`opus`, `fable`, `sol`, `astra`, or `neon`) is active — or to start one cleanly — so the coordinator switches into unattended, bounded autonomous execution until the operator returns (`"I'm awake"` / `"Uyandım"`) or the end time arrives.

Arguments: `$ARGUMENTS`

## 1. Startup (single turn when a measurable goal is already approved)

1. **Detect local timezone & compute end time (never hardcode a timezone):**
   Read the machine's current local time and timezone via:
   ```sh
   python3 -I -c "import datetime; print(datetime.datetime.now().astimezone().strftime('%Y-%m-%d %H:%M %Z (%z)'))"
   ```
   Parse `HH:MM` from `$ARGUMENTS` if given; otherwise default to **`07:00` in the machine's local timezone**. If that time has already passed today, target tomorrow.
2. **Ensure an active coordinator & single-manager lock:**
   - If a coordinator preset is already active in this session, keep using it (the manager rule — direct, delegate, review, no direct deliverable edits apart from a small fix during review — remains strictly enforced in autonomous mode).
   - Otherwise, read `.orchestration/project-profile.md` (`Manager` row) and load the configured coordinator skill first.
   - Acquire or renew the single-manager lock (`python3 -I <skills>/uos-benchmarks/scripts/manager_lock.py claim --who "<coordinator-label>"`, recording the printed `claim file: <path>`; add `--claim-file <path>` to renew). Never use another session's claim file.
3. **Goal resolution order (single-source backlog-first when no focus is given) & dual-mode startup:**
   Resolve the project's configured `Task backlog` (and optional `Deferred verification queue`) from `.orchestration/project-profile.md`, falling back to `.orchestration/backlog.md` only when unset — never create a duplicate tracker if the repo already maintains one (e.g., `docs/TODO.md` or `docs/backlog.md`). Always honor `§0` WIP limits, locked/frozen/parked sections, and `.orchestration/target-rejects.json` (`PARKED` / `LOCKED` targets are never reopened without recorded operator approval; `--autonomous-plan` accepts a locked target only when `reject_tracker.py approve` recorded it). Resolve approved work in strict order:
   1. **Explicit `$ARGUMENTS` focus/goal:** If the operator passed a focus/goal, run it first. When it finishes and time remains, continue sequentially through the configured task backlog if approved items exist.
   2. **In-flight checkpoint & configured task backlog (zero-argument fast start):** If no focus was passed in `$ARGUMENTS`, read `.orchestration/orchestration-checkpoint.md` (unfinished approved units / "Next" list) and the configured task backlog. Select items approved for autonomous work (`Autonomous? = yes` in the standard template, or explicitly approved active items within the `§0` WIP limit) with `Status = in_progress` (resume first) or `ready`, ordered by priority (`P0` -> `P1` -> `P2`, then file order). Items marked `Autonomous? = morning` may be prepared (diff/script/local test) and deferred to the **Morning Queue**; never touch `Autonomous? = no`, `LOCKED`, `PARKED`, `FROZEN`, `done`, or `blocked` items. If at least one actionable approved item exists and the push policy is known (`project-profile.md` or default `no-push`), start immediately in one turn without asking.
   3. **1-turn pre-flight interview (only if no source has an approved actionable item):** If neither `$ARGUMENTS`, `.orchestration/orchestration-checkpoint.md`, nor the configured task backlog contains a clear, finite approved item, ask **one** compact message confirming: (a) the exact approved goal(s) and finite definition of done (and record them into the configured task backlog), (b) end time, and (c) push policy (`no-push` default, `branch-only` to `autonomous/<YYYYMMDD-HHMM>`, or explicitly approved `main`). Once confirmed, start and do not ask further questions. *(If pairing with native `/goal`, you can also generate the exact `/goal` text from these answers.)*
4. **Keep-awake (best-effort across clients & OS):**
   - If the host exposes a keep-awake tool (e.g., `mcp__ccd_host__request_keep_awake`), enable it.
   - On **Windows**, start the bundled PowerShell keep-awake helper in another terminal or background process (releases automatically on timeout or when the sentinel file is removed):
     ```powershell
     pwsh -NoProfile -File <skills>/uos-overnight/scripts/keep_awake.ps1 -SentinelFile .orchestration/manager-lock.json -TimeoutMinutes 480
     ```
   - On **macOS / Linux**, note in the opening message that the operator can keep the machine awake in another terminal tab (`caffeinate -dimsu` on macOS; `systemd-inhibit` on Linux — closing a laptop lid still sleeps).
5. **Create a non-destructive backup ref & snapshot pre-existing dirty files:**
   - First check whether the workspace is a git repository with at least one commit: `git rev-parse --verify HEAD >/dev/null 2>&1`. If the workspace is not a git repo or has 0 commits, skip the backup ref gracefully, record `start_sha: none (no git HEAD)` in the run log, and continue.
   - Otherwise, record start commit (`start_sha=$(git rev-parse HEAD)`), save a recovery ref without rewriting history (`git update-ref refs/backups/autonomous-<YYYYMMDD-HHMM> HEAD`), and capture `git status --short` before making any changes. Any pre-existing dirty files belong to the operator: **never modify, stage, or commit them**.
6. **Run one-command startup audit, live quota & lane readiness:**
   - First refresh authorized pools (`python3 -I -B <skills>/uos-benchmarks/scripts/read_quota.py --source all --write` when all three readers — Codex, Claude, Antigravity — are authorized; otherwise `--source codex|claude|antigravity --write` per authorized pool, or `--source manual ... --write` for manual updates), then run read-only auth checks for authorized CLIs (`codex login status`, `CI=true claude auth status --text`, `agy --help`).
   - Then run `python3 -I -B <skills>/uos-benchmarks/scripts/session_audit.py --workspace . --autonomous --strict --end-time <ISO-with-offset>`. `--autonomous` implies `--require-ready` for quota state and fails if the manager lock or `target-rejects.json` is unreadable or the resolver would not dispatch even an `xs` unit on any authorized lane. `--strict` enforces budget and structure. Pass the approved plan with `--autonomous-plan <plan.md>` and list known units as [planner JSON](../uos-benchmarks/references/planning.md) in a fenced block after `<!-- orchestration-units:v1 -->`. Add `--format json` for automation. Use `--dry-run` for a read-only preview with cached update status and no network fetch. A `HEALTH` level of `UNKNOWN` means there is no usable Git sample.
   - Start only if the audit passes, `environment` is ready and `first_unit` can start when listed. Send `plan_complete.blocked` to the **Morning Queue**, recheck `plan_complete.waiting` after the quota reset and start closing by the time the audit prints. For quota readiness `setup_required`, complete first-run setup and record quota readings. For `invalid`, recover a valid local provider-state file and rerun the audit. Keep `.orchestration/autonomous-*.md`, `.orchestration/session-stamp.json` and `.orchestration/closing-times.json` git-ignored. If a newer release is detected, add it to the **Morning Queue** for operator decision.
   - Treat any signed-out or unreachable lane as unavailable for the session and mention it in the opening message.
7. **Write persistent compaction marker & autonomous log:**
   - Prepend to `.orchestration/orchestration-checkpoint.md` (and commit it):
     ```markdown
     - **AUTONOMOUS ACTIVE** · end `<YYYY-MM-DD HH:MM TZ>` · start `<start_sha>` · push `<no-push|branch-only|main>` · skill `<exact_path_to_this_SKILL.md>` · log `.orchestration/autonomous-<YYYY-MM-DD>.md`
     ```
     Because `disable-model-invocation: true` prevents auto-invoking this skill after context compaction or session resume, seeing `AUTONOMOUS ACTIVE` instructs the resumed session to **read the exact `skill` file path directly** and continue. Remove this marker line at closing.
   - Open a local, git-ignored run log (`.orchestration/autonomous-<YYYY-MM-DD>.md`) recording start commit, end time, pre-existing dirty files, approved goal(s), and one concise line per decision, accepted unit, or deferred Morning Queue item.
8. **Send one concise opening message** (end time + local timezone, ordered approved units, push policy, and any items already deferred to the Morning Queue), then start immediately.

## 2. Delegated Authority & Scope Discipline

- **Autonomous decisions within approved scope:** Once started, choose lanes/efforts via `resolve_lanes.py --unit-size <size> --unit <id>`, order units, accept/reject deliverables, run cross-family reviews, commit accepted work, and update checkpoints without calling `AskUserQuestion` or pausing on routine decisions. Record every non-trivial decision and its rationale in the run log and checkpoint.
- **No invented work & single-source backlog tracking:** Execute only (1) operator-approved finite goal(s) from `$ARGUMENTS`, `.orchestration/orchestration-checkpoint.md`, or the configured `Task backlog` (`Autonomous? = yes`, or prepare-only for `morning`, respecting `§0` WIP limits) and (2) read-only verification/measurements. Never invent speculative refactors or reopen `Autonomous? = no` / `LOCKED` / `PARKED` / `FROZEN` / `blocked` items just to fill remaining time or quota. Update the configured task backlog (`in_progress` -> `done` with commit SHA/evidence, or `parked`/`blocked`) in the same commit as the accepted unit; log live/visual/batched checks in the configured `Deferred verification queue` (or `§2`). If all approved work finishes early, proceed straight to Closing (`§6`).
- **Classified rejection circuit breaker (`reject_tracker.py`):** Record rejections with `reject_tracker.py --workspace . record --target <id> --unit <u_id> --type <env|impl|scope> --reason "..." --evidence "..." --event-id <event> --attempt <attempt>`. Retry with the same payload and event ID to avoid double counting. With only `--attempt`, identical rejections for that attempt are deduplicated.
  - `env` glitches (path/brief/tool/quota/timeout) do not count against the target; switch to fallback lane on the 2nd `env` failure.
  - `impl` rejections with failing test/build evidence permit **one** single-step escalation on the 2nd counted rejection; the next counted rejection parks the target (`PARKED`).
  - `scope` rejections (moving goalposts / new edge-case class / missing evidence) park immediately on the 2nd counted rejection. On `PARKED`, save the diagnostic diff/note, add it to the **Morning Queue**, update the task backlog, and move to the next independent unit (or close).
- **Operator override:** If the operator messages during autonomous mode, their message immediately overrides this skill. If they ask `"status"` / `"durum"`, reply with a one-line status (`done N · running N (lane) · remaining N · end HH:MM TZ`) and continue.

## 3. Hard Boundaries: Prepare Only, Defer to Morning Queue

Autonomous authority **never** covers the actions below. Prepare the diff, script, or exact command, record it under **Morning Queue** in the checkpoint and run log, and leave execution for the operator:
- Paid API spending beyond `project-profile.md` caps, buying extra credits, or upgrading plans.
- Permanent deletion of data/recordings/history, `git push --force`, or rewriting shared git history.
- Production/live database writes or destructive schema/access changes (`DROP`, `TRUNCATE`, destructive `DELETE`/`UPDATE`, `GRANT`/`REVOKE`, auth/RLS weakening, live migrations — prepare & test against local/test DB only).
- External messages, emails, social posts, package publishes, or third-party mutations.
- Upgrading or replacing installed orchestration skills (`/uos-update`): never mutate your own active policy/scripts during an unattended run; if `session_audit.py --autonomous` or `check_updates.py --autonomous` reports a newer release, add it to the **Morning Queue** and ask the operator in the morning briefing.
- Entering credentials, secrets, or touching restricted paths (`.env*`, `secrets/`, `data/pii/`).

## 4. Push Policy & Safety Hook Compatibility

Read the push policy from `.orchestration/project-profile.md` or the startup confirmation:
- **`no-push` (default — safest):** Commit each accepted unit locally on the working branch; never run `git push`. Works seamlessly with `orchestration_hook.py` (which blocks `git push` by default).
- **`branch-only` (recommended when off-machine backup is desired):** At startup, create `autonomous/<YYYYMMDD-HHMM>` from `HEAD`. Push only accepted, verified commits to `origin autonomous/<YYYYMMDD-HHMM>` as `ORCHESTRATION_ALLOW_PUSH=1 git push -u origin autonomous/<YYYYMMDD-HHMM>`. With `orchestration_hook.py` active, that inline form passes only while the checkpoint's `AUTONOMOUS ACTIVE` line says push `branch-only`, and only for `autonomous/<YYYYMMDD-HHMM>` targets without force or delete. Never touch `main`.
- **`main` (only if explicitly authorized by the operator):** Push only accepted, verified commits to `origin main`. With `orchestration_hook.py` active, the operator must start the client with `ORCHESTRATION_ALLOW_PUSH=1` in its environment. Never include pre-existing dirty files or restricted files. On any remote conflict/non-fast-forward rejection, **never rebase or force-push** — stop pushing and log it in the Morning Queue.

## 5. Execution Loop, Quotas, Locks & Recovery

- **Time budget:** Split any large unit that cannot finish before the audit's closing time or defer it to the Morning Queue.
- **Quota & lane gating:** Follow the active coordinator's unified **90% move / 95% stop** thresholds and `dispatch_ok: true|false` gate. Refresh quota and reserve supported windows with `resolve_lanes.py --unit-size ... --unit <id>` using a unique ID per attempt. Capture the UTC finish time for the optional `--finished-at` flag. Refresh again after completion and run `--record-burn --unit <id> --format json`. If `pending_cleared` is `false`, refresh `pending_windows` and each shared counter in `pending_scopes`, then retry with that ID. Protect the main loop's own pool by keeping its turns lean and delegating execution to separate pools.
- Require a fresh measurement of every supported window before autonomous dispatch. For named Codex homes, refresh and resolve the selected `--account`, then pin it with `run --home`. Carry that account into any retry evaluation. Use `--candidate-pool` for ambiguous model and effort matches. Verify reviewer independence by model family. Follow the [quota and account workflow](../uos-benchmarks/references/quota-routing.md).
- **Segmented waiting + lock heartbeats (never exceed lock TTL):**
  - If all eligible pools hit `90%`/`95%` and a window resets before the audit's closing time, wait for reset + 2–3 minutes.
  - **Never** run a single uninterrupted `sleep` longer than **20 minutes (`1200s`)**: break longer waits into 20-minute slices so every wake cycle renews `manager_lock.py heartbeat --claim-file <path>` before the 30-minute TTL expires and re-checks time/quota.
  - Use client-native schedulers when available (Antigravity `schedule` one-shot timer; Claude Code `scheduled-tasks` wake-up or `/loop`; Codex `/goal` + background `sleep 1200`). Never end a turn with zero active workers or timers while approved work and time remain, or the session will sit idle.
- **Avoid permission-prompt deadlocks:** Never issue commands known to trigger interactive approval prompts during unattended hours; stick to approved, non-interactive command shapes.
- **Portable timeouts:** Wrap external runner/worker commands with a portable timeout (GNU `timeout` or `python3 -I -c "import subprocess, sys; subprocess.run(sys.argv[2:], timeout=int(sys.argv[1]), check=True)" 1200 <cmd...>`). On a hang or empty return, terminate cleanly, retry once, then switch lanes.
- **Per-unit commits & compaction safety:** Commit each accepted unit separately (preserving pre-existing operator files). Before heavy context compaction (~300K tokens or before long waits), update and commit `.orchestration/orchestration-checkpoint.md`.

## 6. Closing (at the audit's closing time or when approved work is complete)

1. **Finish or cleanly halt running workers:** Let near-complete workers finish; terminate any worker you launched that will not finish in time and save partial work as a patch/note in the Morning Queue.
2. **Full verification pass:** If code changed during the autonomous run, have a worker run the project's full test/lint/build suite from `.orchestration/project-profile.md`.
   - If red, identify the offending commit (e.g., `git bisect run` or commit-by-commit check) and send a fix brief to the owning lane.
   - If time does not allow fixing, cleanly `git revert --no-edit <bad_sha>` (never rewrite history) so the branch stays green, and record the reverted unit in the Morning Queue.
3. **Clear marker, finalize records & release lock:**
   - Remove the `AUTONOMOUS ACTIVE` line from `.orchestration/orchestration-checkpoint.md`.
   - Record: `git log --oneline <start_sha>..HEAD`, completed/parked task backlog IDs, any items added to the `Deferred verification queue`, key decisions + rationale, **Morning Queue** (exact commands/diffs ready for operator approval), open risks, and a 1-line ready-to-paste **Next-session opening prompt**.
   - Run `python3 -I -B <skills>/uos-benchmarks/scripts/session_audit.py --workspace . --strict` (archiving closed records verbatim into `.orchestration/archive/` if over budget), commit the updated checkpoint/backlog/rejects/ledger (and push only if permitted by the active push policy), then release the manager lock (`manager_lock.py release --claim-file <path>`).
4. **Morning summary:** Post a concise summary (and trigger a host notification tool such as `PushNotification` if available) showing completed units/backlog IDs, remaining `ready` count, commit count, recovery ref (`refs/backups/autonomous-...`), any available `ultimate-orchestration-skills` update deferred for decision, and Morning Queue item count.

## 7. Operator Return (`"I'm awake"` / `"Uyandım"`)

When the operator returns:
1. Immediately exit autonomous mode (finish or pause any in-flight unit cleanly and clear `AUTONOMOUS ACTIVE` if still set).
2. Present a compact briefing: run log path, commit list (`<start_sha>..HEAD`), decisions taken, and the recovery ref (`refs/backups/autonomous-...`).
3. Present each **Morning Queue** item one by one for explicit operator approval before executing any deferred action.
