# Open and close a unit

Work from the Git root with a project profile and fresh quota readings.
Units can share a worktree. Give each unit separate paths with `--owns`.
Set `scripts=skills/uos-benchmarks/scripts` or use the installed scripts directory.

```sh
python3 -I -B "$scripts/unit.py" start --unit api-1 --role coding --unit-size s \
  --target api --owns src/api tests/test_api.py --brief .orchestration/brief.md
```

Start checks the brief, target and paths before reserving quota. The target defaults to the brief target, then the unit ID.
For a locked target, record approval with `reject_tracker.py approve` and date it in the brief.
Use `--candidate MODEL:EFFORT` to select a lane. Add `--account codex-NAME` for a named Codex home.
Use a new ID for each attempt. Repeating a start shows the saved answer.
Start counts files that already have changes. Outside the owned paths, finish skips those files
only if their contents and modes stay the same. Restoring a file or deleting a draft counts as a change.
Run the printed profile template once. Start does not launch a worker.
To let the computer sleep, use a [cloud worker](cloud-units.md) in place of the printed runner.

```sh
python3 -I -B "$scripts/unit.py" finish --unit api-1 --result accepted \
  --check "python3 -B -m unittest tests.test_api"
```

Repeat `--check` for more commands. Each runs without a shell for up to `--timeout SECONDS` (default 300).
Checks reject separate words like `&&`, `||`, `|`, `;`, `&`, `>`, `>>` and `<`, and words ending in `;`.
They cannot catch every shell expression. For shell syntax, use `--check "sh -c 'cd frontend && make test'"`.
For a failed check, finish and `receipt.py show` print up to 15 lines from the end of its output.
Known credential patterns are hidden. Other secrets may still appear.
Finish lists other units' files under `other_units`. It skips them in stale checks unless the runner
saw this worker change them while their owner was idle.
This covers recorded units that overlapped in time or started from the same commit or an ancestor.
Only an overlapping unit can account for a further edit to a file that was already changed at start.
Unowned changes and failed checks block acceptance. Review flags before retrying with `--accept-flag ID --reason "..."`.
Without `--owns`, a unit owns no paths. Standalone `receipt.py run` only checks ownership with `--owned`.
The scanner compares assertions in Python test functions and common JS and TS `it` and `test` blocks.
It can flag an early return or an equality check reduced to a truth check. Custom helpers and complex
control flow can escape these checks.
For work with no changed files, use `--no-receipt "read-only review"` instead.
For rejection use `--result rejected --reject-type env|impl|scope --reason "..."`.
Use `--result cancelled` to drop the reservation without scoring the lane.

Finish uses the pool reader. Claude can query its usage API and Gemini can query local Antigravity.
Supply `--finished-at ISO` for an earlier worker exit. Retry the same command after interruption.
If burn stays pending, refresh the missing reading and retry. The result stands.
After 48 hours or standalone settlement, finish still checks the delivery and closes the unit.
It reports the skipped burn and releases any remaining reservation.

```sh
python3 -I -B "$scripts/unit.py" resume
python3 -I -B "$scripts/unit.py" list --format json
python3 -I -B "$scripts/unit.py" show api-1
```

These commands only read state. Each unit shows one next command to run from the project root.
Inspect stale files before relying on a receipt. Do not repeat accepted work to settle pending burn.
Keep `.orchestration/units.jsonl` and receipts local. The log omits briefs and check output.

Several units: [plan them](planning.md) against the quota that is left before the first start.
To watch the work in a second terminal, run `panel.py --workspace .` (`--lang tr` for Turkish).
To see what the tokens would cost as API calls, run `spend.py --workspace .`.
