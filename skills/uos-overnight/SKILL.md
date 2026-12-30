---
name: uos-overnight
description: >-
  Unattended overnight overlay for an active manager session (Claude Code, Codex CLI or Antigravity).
  Works through approved goals or the task backlog until a local end time (default 07:00) with a
  backup ref, a Morning Queue for everything that needs the operator, and a closing check. Use only
  when the operator explicitly invokes /uos-overnight or $uos-overnight.
disable-model-invocation: true
argument-hint: "[end time HH:MM] [optional focus; defaults to the configured task backlog]"
---

# Overnight mode

The active manager skill keeps all its rules. This overlay lets it work unattended until the operator returns (`"I'm awake"` / `"Uyandım"`) or the end time comes.

Arguments: `$ARGUMENTS`

**Morning Queue:** the list in the checkpoint and run log of everything that waits for the operator, each with its diff, script or exact command ready.

Read [night details](references/night-details.md) for keep-awake commands, a failed audit, a folder without Git commits, pending burn, named accounts, client timers, time limits, push commands and rejection records.

## 1. Start

1. **End time:** `HH:MM` from the arguments, else `07:00`, in the machine's own timezone. Read the clock and timezone from the machine. If the time has passed today, take tomorrow.
2. **Manager and lock:** keep the active manager and its manager rule: no direct deliverable edits apart from the small edits it allows. If none is active, load the one in the `Manager` row of `.orchestration/project-profile.md`. Claim or renew the lock. Never use another session's claim file.
3. **Approved work,** in this order:
   1. The focus in the arguments. If time remains, go on with the backlog.
   2. Unfinished approved units in `.orchestration/orchestration-checkpoint.md`, then the profile's `Task backlog` (`.orchestration/backlog.md` only if unset, never a second tracker). Take items with `Autonomous? = yes` or explicit approval, `in_progress` before `ready`, then `P0`, `P1`, `P2`, then file order. Prepare and test `morning` items locally and queue the live step. If such an item exists and the push policy is known, start without asking.
   3. Only if there is none: ask **one** message for the goals with a finite definition of done (record them in the backlog), the end time and the push policy. Then ask nothing more.

   Keep the backlog's `§0` WIP limits. Never touch `Autonomous? = no`, `LOCKED`, `PARKED`, `FROZEN`, `done` or `blocked` items. A target locked in `.orchestration/target-rejects.json` needs approval recorded by `reject_tracker.py approve`.
4. **Keep awake:** use the host's tool or the bundled helper, or tell the operator how.
5. **Backup:** record `start_sha`, save `git update-ref refs/backups/autonomous-<YYYYMMDD-HHMM> HEAD` and capture `git status --short` before any change. Files that were already changed belong to the operator: **never modify, stage or commit them**.
6. **Audit:** refresh quota (`read_quota.py --source all --write` if all three readers are authorized, else `--source codex|claude|antigravity --write` per authorized pool or `--source manual`). Check sign-in with `codex login status`, `CI=true claude auth status --text` and `agy --help` for authorized CLIs. A signed-out or unreachable lane is unavailable all night. Then run:

   ```sh
   python3 -I -B <skills>/uos-benchmarks/scripts/session_audit.py --workspace . --autonomous --strict --end-time <ISO-with-offset>
   ```

   Pass the approved plan with `--autonomous-plan <plan.md>`. Start only if the audit passes, the environment is ready and the first unit, if listed, can start. Put blocked units in the Morning Queue, recheck waiting ones after the quota reset and start closing by the time it prints. Keep `.orchestration/autonomous-*.md`, `session-stamp.json` and `closing-times.json` git-ignored.
7. **Marker and log:** put this line at the top of the checkpoint and commit it:

   ```markdown
   - **AUTONOMOUS ACTIVE** · end `<YYYY-MM-DD HH:MM TZ>` · start `<start_sha>` · push `<no-push|branch-only|main>` · skill `<exact_path_to_this_SKILL.md>` · log `.orchestration/autonomous-<YYYY-MM-DD>.md`
   ```

   After a compaction or resume nothing loads this skill by itself. A session that sees the marker reads the checkpoint, Git state and the file at `skill`, then goes on within the recorded scope. In the log, write the start commit, end time, files that were already changed, goals and one line per decision, accepted unit or queued item.
8. **Opening message:** one short message with the end time and timezone, units in order, push policy, unavailable lanes and queued items. Then start.

## 2. What you may decide

- **Within the approved scope** choose lanes and order, accept or reject, have work reviewed, commit and update records without asking. Log each non-trivial decision with its reason.
- **No invented work:** only approved goals and read-only checks. Never fill time or quota with refactors or closed items. If the work ends early, close.
- **Backlog:** update the item (`done` with commit and evidence, `parked` or `blocked`) in the same commit as the accepted unit. Log live, visual and batched checks in the `Deferred verification queue`.
- **Rejections:** record each with `reject_tracker.py`.
  - `env` (path, brief, tool, quota, timeout) does not count. On the second, use the fallback lane.
  - `impl` with failing evidence: the second allows **one** escalation by one step, the next parks the target.
  - `scope` (moving goal, new edge-case class, missing evidence): the second parks the target.
  - A `PARKED` target stops. Save the diff and a note, add it to the Morning Queue, update the backlog and take the next independent unit.
- **The operator's message overrides this skill at once.** Answer `"status"` / `"durum"` in one line (`done N · running N (lane) · remaining N · end HH:MM TZ`) and go on.

## 3. Never at night

Prepare the diff, script or command, put it in the Morning Queue and leave the step to the operator:

- Paid API use beyond the profile's caps, extra credits or plan upgrades.
- Permanent deletion of data, recordings or history, `git push --force` or rewriting shared history.
- Production or live database writes, destructive schema or access changes (`DROP`, `TRUNCATE`, destructive `DELETE`/`UPDATE`, `GRANT`/`REVOKE`, weaker auth or RLS) and live migrations. Test on a local or test database only.
- Messages, emails, posts, package publishes or changes in third-party systems.
- Updating or replacing the installed skills (`/uos-update`). Keep the current version all night and queue a newer release.
- Entering credentials or secrets, or touching restricted paths (`.env*`, `secrets/`, `data/pii/`).

## 4. Push policy

From the profile or the start message. Push only accepted, verified commits, never the operator's changed files or restricted files.

- **`no-push`** (default): commit locally, never run `git push`.
- **`branch-only`:** create `autonomous/<YYYYMMDD-HHMM>` from `HEAD` at the start and push only there. Never touch `main`.
- **`main`:** only if the operator explicitly authorized it. If the remote rejects a push, **never rebase or force-push**: stop pushing and queue it.

## 5. Run

- **Units:** start each with `run.py start` as the manager skill says, with a new ID per attempt. Exit 2 goes to the Morning Queue, exit 3 means another lane or waiting. Accept high-stakes work only with a stored independent review, else queue it.
- **Time:** split or queue a unit that cannot finish before the closing time.
- **Quota:** move at **90%**, stop at **95%**. Every supported window needs a fresh reading before dispatch and after finish. Keep your own turns lean.
- **Waiting:** if all eligible pools are at a limit and one resets before the closing time, wait until 2–3 minutes after the reset. **Never** sleep longer than **20 minutes** at once. On each wake run `manager_lock.py heartbeat --claim-file <path>` (the lock ends after 30 minutes) and check time and quota again. Never end a turn without an active worker or timer while approved work and time remain.
- **No prompts:** never run a command that is known to ask for approval. Nobody is there to answer.
- **Hangs:** give every external command a time limit. After a hang or an empty answer stop it cleanly, retry once, then switch lanes.
- **Commits:** one per accepted unit. Update and commit the checkpoint before compaction or a long wait; past one records-only commit per session, pass `RECORDS_COMMIT_REASON='<reason>'`.

## 6. Close (at the closing time or when the work is done)

1. Let workers that are nearly done finish. Stop those you started that will not finish, and save partial work as a patch or note in the Morning Queue.
2. If code changed, have a worker run the project's full test, lint and build suite. If it is red, find the commit and send a fix brief to its lane. If time is short, `git revert --no-edit <bad_sha>` (never rewrite history) and queue the reverted unit.
3. Remove the `AUTONOMOUS ACTIVE` line. Record `git log --oneline <start_sha>..HEAD`, finished and parked items, deferred checks, decisions with reasons, the Morning Queue, open risks and a one-line opening prompt for the next session.
4. Run `session_audit.py --workspace . --strict`. If over budget, archive closed records word for word in `.orchestration/archive/`. Commit the records, push only if the policy allows it and release the lock with `manager_lock.py release --claim-file <path>`.
5. **Morning summary,** with a host notification if there is one: finished units, `ready` items left, number of commits, backup ref, a waiting skill update and the size of the Morning Queue.

## 7. When the operator returns

1. Leave overnight mode at once: finish or pause the running unit cleanly and clear the marker.
2. Give a short briefing: run log path, commits (`<start_sha>..HEAD`), decisions and backup ref.
3. Present the Morning Queue **one item at a time** and get explicit approval before each step.
