# Night details

The rules are in [SKILL.md](../SKILL.md). This file holds commands and rare cases.

## Keep the machine awake

- If the host has a keep-awake tool (for example `mcp__ccd_host__request_keep_awake`), use it.
- Windows: start the bundled helper in another terminal or in the background. It ends at the timeout or when the sentinel file is removed.

  ```powershell
  pwsh -NoProfile -File <skills>/uos-overnight/scripts/keep_awake.ps1 -SentinelFile .orchestration/manager-lock.json -TimeoutMinutes 480
  ```

- macOS and Linux: tell the operator in the opening message that `caffeinate -dimsu` (macOS) or `systemd-inhibit` (Linux) in another terminal keeps the machine awake. A closed laptop lid still sleeps.

## When the audit does not pass

- `--autonomous` implies `--require-ready`. It fails if the quota state, the manager lock or `target-rejects.json` is unreadable, or if no authorized lane could take even an `xs` unit. `--strict` also checks budget and structure.
- Readiness `setup_required`: finish the first-run setup and record quota readings. `invalid`: recover a valid local provider-state file. Then run the audit again.
- `HEALTH` level `UNKNOWN` means that there is no usable Git sample.
- `--dry-run` gives a read-only preview with the cached update status. `--format json` is for automation.
- List the units of the plan as [planner JSON](../../uos-benchmarks/references/planning.md) in a fenced block after `<!-- orchestration-units:v1 -->`.

## Without a Git commit

If `git rev-parse --verify HEAD` fails, skip the backup ref, write `start_sha: none (no git HEAD)` in the run log and continue.

## Quota that does not settle

- If burn stays pending (`pending_cleared: false`), refresh `pending_windows` and each shared counter in `pending_scopes`, then retry with the same unit ID. Pass the UTC finish time with `--finished-at` if you have it.
- Named Codex homes: refresh and resolve the selected `--account`, pin it with `run --home` and keep that account for a retry.
- Use `--candidate-pool` if a model and effort match more than one pool.
- See the [quota and account workflow](../../uos-benchmarks/references/quota-routing.md).

## Waiting with the client's own timer

- Antigravity: a one-shot `schedule` timer.
- Claude Code: a `scheduled-tasks` wake-up or `/loop`.
- Codex: `/goal` with a background `sleep 1200`. The answers of the start interview can also become the `/goal` text.

## Commands you start without `run.py`

Give each a time limit, with GNU `timeout` or:

```sh
python3 -I -c "import subprocess, sys; subprocess.run(sys.argv[2:], timeout=int(sys.argv[1]), check=True)" 1200 <cmd...>
```

## Push with the safety hook

`orchestration_hook.py` blocks `git push` by default. The operator chooses the push policy before the night starts, and the default is `no-push`. That choice is the approval for the pushes of this run.

- `branch-only`: `ORCHESTRATION_ALLOW_PUSH=1 git push -u origin autonomous/<YYYYMMDD-HHMM>`. This form does not switch the hook off. The hook still checks the command and lets it pass only while the `AUTONOMOUS ACTIVE` line in the checkpoint says push `branch-only`, and only to `autonomous/<YYYYMMDD-HHMM>` without force or delete.
- `main`: the operator must start the client with `ORCHESTRATION_ALLOW_PUSH=1` in its environment.

## Rejections

`reject_tracker.py --workspace . record --target <id> --unit <u_id> --type <env|impl|scope> --reason "..." --evidence "..." --event-id <event> --attempt <attempt>`

Retry with the same payload and event ID to avoid double counting. With only `--attempt`, identical rejections for that attempt count once.
