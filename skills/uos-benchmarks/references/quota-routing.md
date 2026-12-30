# Quota readings and Codex accounts

## Use current readings

Refresh quota before dispatch and after work finishes. A fresh reading of `0` is measured zero usage. A missing, reset, or stale required window blocks normal dispatch. Either a live percentage or a guarded projection at 90% moves new work to another lane. At 95%, the lane is stopped.

`observed_at` records the read time. `source_time` and the per-window source metadata record the measurement's age and validity. A recent read of a Codex session log can use a counter from an idle session while its quota period is active. Rereading a Claude cache preserves the original measurement time and validity. A manual update can include only the window that was measured. On write, the reader reports `ignored_windows` for older or conflicting observations and `write_skipped` if all incoming windows were ignored. For example, `read_quota.py --source manual --provider claude --five-hour 11 --write` preserves the previous weekly percentage, reset and observation time.

`read_quota.py --source all --write` continues processing independent sources after a write rejection. For each rejected source, JSON reports `ok: false`, `write_ok: false`, `error` and `error_kind`. For example, a Codex account change with outstanding reservations reports `error_kind: "error"` and `read_quota: write failed for codex.` on stderr. The sweep exits `1` for any rejected write or if every read fails. Partial read unavailability exits `0` when all readable sources write cleanly.

`resolve_lanes.py` rejects malformed `session_log` `source_time` and timestamps under `_pending`, including `observations`, `window_endpoints`, `reservations` (including `baseline` timestamps and `auto_credits` keys), and `window_overlaps`. Legacy missing or `None` timestamp fields are accepted. `session_audit.py` reports these errors as `readiness.status: invalid` and exits `1` with `--require-ready` or `--autonomous`.

For Gemini, `read_quota.py` first asks `agy usage --json`, which reports the five-hour and weekly quota and asks no model. Antigravity can stay closed. Without the `agy` client, or with `--antigravity-daemon-dir` or `GEMINI_DAEMON_DIR`, it reads the local app. That reader declares `supported_windows: ["five_hour"]`. It prefers provider-reported pool IDs, then uses the Python reader's optional `pool_map` from exact model IDs to verified pool IDs. The built-in fallback groups `gemini-` and `hydrogen-` models under `gemini` and `claude-` models under `claude-agy`. Other models get their own `unmapped:` bucket in the pool report. Only the `gemini` bucket supplies the top-level Gemini quota reading. An unsupported weekly window produces no quota projection. A legacy weekly value may remain on disk with its original timestamp.

## Scores and outcomes

The resolver ignores workspace scores dated after the evaluation day and warns once. With bundled scores, the shared defaults prefer Gemini for knowledge work among equivalent healthy lanes. If Gemini is closed, Claude Opus at high effort can take accuracy and knowledge work.

Add `--pool codex`, `--corrected`, `--size s`, `--seconds 30` or `--quota-pct 1.5` to `outcomes.py --workspace . record` when known. Skip environment failures. `report` or `report --format json` shows first-delivery acceptance, medians for accepted units and a read-only ranking preview. The report uses the latest 40 units per lane, pool, role and size. Older records without a pool count in each matching pool. A pass after a correction counts as an acceptance but misses the first delivery. The lane verdict uses the latest 40 for that role across all sizes, including unknown sizes. Missing roles or sizes stay `unknown`. Case-sensitive unit IDs break UTC time ties. Date-only rows start at midnight UTC. Repeats count once at their earliest time. The report warns and skips units with conflicting lanes, classes or results. With `--difficulty easy` and `--unit-size`, lanes that meet the floor and share a headroom band compare a weighted Wilson lower bound before speed. Ranking gives a corrected pass 90% credit. The reported first-delivery interval uses the actual first-delivery count. Each needs eight units for that role and size. Set `"easy_learning": false` in the routing block to turn this off.

## Read the decision

The JSON report has one `decision` object, and Markdown and `--compact` print it as one `Decision` line. Start a worker only when `decision.can_start` is true. With `--unit`, `reserved` is then true as well. `dispatch_ok` describes the recommended lane and `candidate.dispatch_ok` the requested one, so they can differ.

| Field | Meaning |
| --- | --- |
| `selected`, `requested` | The lane that this request is about. With `--candidate` it is always that lane and `requested` is true. |
| `can_start`, `reserved` | The worker may start now. The unit holds a reservation. A replay is reserved but cannot start again. |
| `reason_codes` | `ready`, or everything that blocks the lane, such as `stale`, `deprioritized`, `protected`, `pool_closed`, `replay` or `independence_required`. Easy requests add `good_enough`, `below_easy_floor` or `easy_floor_off`. |
| `best_scored`, `next_startable` | The ranked lane with the highest score, and the next lane that could start instead. A replay names no next lane, because it would do the same work twice. |
| `required_verification` | `normal`, `one step higher` for a lane below the top scores, or `independent review` for high stakes. An easy lane that reaches the floor needs only `normal`, however far below the top score it is. |

`--difficulty normal` (the default) and `hard` rank by score. With `--difficulty easy`, every lane with a score of 75 or more is good enough. These lanes come first, in this order: can start now, outside the manager's own pool, more projected headroom (50 and more, 25 to 50, below 25), shorter measured task time, smaller estimated burn, name. Times count only when they come from the same benchmark. Permissions, protected and closed pools and weak local results apply as usual. If no lane reaches the floor, the ranking is the normal one and a warning says so. Role `review` ignores `easy` with a warning.

In `project-profile.md`, a project can change the floor, turn it off with `null`, and name the pool of the coordinator's own session. Both fields are optional. `--manager-pool` overrides the profile.

````md
<!-- orchestration-routing:v1 -->

```json
{"easy_floor": 75, "manager_pool": "claude"}
```
````

`--high-stakes` cannot be combined with `easy`. For role `review` it needs an `--author-family` that is built in or belongs to a known lane, and neither recommends nor reserves a lane of the same or an unknown family: the operator decides. For other roles it warns when no independent reviewer could start now, judged like a review request with the same options: `--cohort` scores, current readings, open reservations and, with `--unit-size`, the projected burn of a review of the same size.

`difficulty` and `high_stakes` belong to the saved request. A replay with another value conflicts, and older records count as normal. `--list-lanes`, `--record-burn`, `--cancel-unit` and `--finish-unit` refuse `--difficulty`, `--high-stakes` and `--manager-pool`.

The evidence grade uses only the benchmark rows behind the recommended score. `sources disagree` means that two sources put different lanes first. For a review score mixed from several metrics, it is enough that two sources order two lanes differently on one of them. It lowers the grade by one point.

## Reserve capacity and record burn

Run `shared_quota.py enable` to count reservations from other projects on this computer. A local lock covers the account check and reservation. An unreadable private quota file blocks dispatch. Use `shared_quota.py link --folder DIR --name laptop` to share through an existing synced folder. If that folder is unavailable, dispatch continues with local data and a warning. Late sync can allow two starts. Use `shared_quota.py status` to see totals and file ages. See [shared work](shared-work.md) for login keys and team ownership. See the [unit workflow](unit-workflow.md) to open and close work.

Gate each attempt with `resolve_lanes.py --unit-size <size> --unit <id>`. A successful gate saves the request, resolved lane and pre-dispatch observations under `_pending`. The projection adds outstanding reservations to current usage and the new attempt's estimated burn with its safety margin. Reservations apply per supported window and quota constraint, including a named account and its shared Codex pool when configured.

An identical pending replay reports `pending_unit.reused: true` and sets `dispatch_ok: false`. A changed request for the same ID conflicts. Use a new ID for a different attempt or after completion, cancellation or expiry. Run `resolve_lanes.py --cancel-unit <id>` to release an abandoned attempt's reservations. Add `--unstarted` if its worker never started.

Refresh quota after the worker finishes, then run `resolve_lanes.py --record-burn --unit <id> --format json`. A confirmed post-unit window releases remaining reserved capacity. If another window still needs a fresh post-unit reading, `pending_cleared` is `false`. Read `window_status` and refresh `pending_windows` for the chosen account. Refresh each shared pool or model listed in `pending_scopes` with its own measurements, then rerun the burn command with the same ID. The account can finish calibration while a shared reservation remains open. Overlap is tracked separately for each window. A late weekly counter can be shared even after the five-hour counter has closed. Each resolved window is processed once. A reset excludes that window from EWMA. Valid overlapping measurements update pool-level calibration only. Use `session_audit.py --prune-pending --dry-run` to preview cleanup when attempts reach 48 hours by `created_at`. Applying the cleanup also releases their shared reservations. Quota `source_time` measures reading freshness, and entries of unknown creation age are retained.

Record worker exit before refreshing quota with `resolve_lanes.py --finish-unit <id>` (`mark_unit_finished` in Python), or pass the actual UTC exit time on the first `--record-burn` call with `--finished-at <ISO-8601>`. If no completion time is supplied or saved, `record_burn` stores the first call's time even while measurements are pending. The JSON report includes `finished_at`, and retries reuse it. Earlier measurements can reduce the outstanding amount while shared reservations stay open. With no completion time supplied or saved, an unchanged primary counter whose `source_time` is older than the burn call also leaves the remaining reservation open, even if `resets_at` drifts slightly before the real reset. The burn report warns `Awaiting a post-completion observation for five_hour_pct` for an affected five-hour counter. Refresh the pending counters after the saved boundary and retry the same unit. A valid reading between worker exit and the next dispatch stays attached to the completed job. Codex logs its last quota event shortly before the worker exits: a `session_log` reading of the unit's own account, taken after the saved completion time, closes the unit when that event falls within the run.

Confirming a window while a peer in its overlap group is still active saves the measurement endpoint and completed weight on the surviving peers. The pool sample is counted once whether the last peer is cancelled before or after confirmation. When cancellation finalizes a deferred sample, it updates only the pool estimate. Reset and account-unverified groups are excluded.

Calibration keeps a sample count, a max ratio and a last sample time for each window under `windows`. Each projection uses its own window's margin: `safety_margin_5h` or `safety_margin_weekly`. `safety_margin` is the larger of the two. A window without samples keeps the cold-start margin of 1.40. Counters are whole percent and can lag, so a zero delta lowers an estimate to half a point for that unit at most and adds no sample. From 30 days after a window's last sample its estimate moves towards the cold-start value, half way at 90 days. From 90 days its margin is at least 1.25, and the next sample starts a new count. A window without a date uses the latest one known for its pool, or counts as 90 days old. In files from v3.1.0 or earlier, a window with a learned value takes over the shared count, ratio and date. A window without one starts at zero.

## Route a named Codex account

In scanned Codex session logs, a verified matching `account_id` takes precedence over newer unlabelled readings. Conflicting explicit account evidence rules out unlabelled fallback. A legacy single-account home with only unlabelled logs can still use inferred attribution. If the reader reports `multiple_accounts`, use `--codex-account <id>`. A missing match with conflicting evidence reports `account_not_found` and `unscoped session fallback refused`.

When changing an already bound account on a home, finish existing reservations under the original account or choose a separate home. Use a reading that identifies the new account. A successful account change resets only that home's calibration. When a pool with `account: null` first binds to an explicit account, the new reading is saved and can block dispatch if usage is high. Existing open units for the pool are marked `account_unverified: true`. Their burn can release reservations while skipping calibration. Refresh and rerun the gate if the launcher reports a changed or unverified identity.

Set up the workspace profile and provider state before using `--write`. `logins.py` lists the signed-in homes `~/.codex` and `~/.codex-*`, and `logins.py --workspace . --add` writes them to `.orchestration/codex-pool.json`. An existing file stays as it is. You can also write it by hand.

```json
{
  "thresholds": {"five_hour": 90, "weekly": 90},
  "homes": [
    {"name": "work1", "path": "~/.codex-work1", "tier": "business", "expires": null}
  ]
}
```

Keep `pool: "codex"` in the profile's Codex model entries. `select --json` returns `name`, `path` and a state key in `account`, such as `codex-work1`. The selected account's measurement is required. If a `codex` state entry exists, its quotas also constrain the route. An independent set of homes can use only named state entries. A single-account profile with just a `codex` state entry still uses the default reader and resolver without account flags. The reader's `--codex-account` option takes a provider account ID for log selection, while `--codex-pool` writes the reading under the selected workspace key.

Run the following from the project root with a profile that authorizes `gpt-6.2-sol:high`. Set `scripts` to the bundled or installed updater script directory and use a unique unit ID for this attempt.

```sh
scripts=skills/uos-benchmarks/scripts
unit=inspect-readme-001
seat=$(python3 -I -B "$scripts/codex_pool.py" --workspace . select --json) || exit $?
name=$(printf '%s\n' "$seat" | python3 -c 'import json, sys; print(json.load(sys.stdin)["name"])') || exit $?
home_path=$(printf '%s\n' "$seat" | python3 -c 'import json, sys; print(json.load(sys.stdin)["path"])') || exit $?
account=$(printf '%s\n' "$seat" | python3 -c 'import json, sys; print(json.load(sys.stdin)["account"])') || exit $?

python3 -I -B "$scripts/read_quota.py" --workspace . --source codex \
  --codex-home "$home_path" --codex-pool "$account" --write || exit $?
gate=$(python3 -I -B "$scripts/resolve_lanes.py" --workspace . --role coding \
  --candidate gpt-6.2-sol:high --candidate-pool codex --account "$account" \
  --unit-size xs --unit "$unit" --format json) || exit $?
printf '%s\n' "$gate" | python3 -c 'import json, sys; r = json.load(sys.stdin); sys.exit(0 if r["decision"]["can_start"] and r["decision"]["reserved"] else 5)' || exit $?

python3 -I -B "$scripts/codex_pool.py" --workspace . run --home "$name" --unit "$unit" -- \
  exec -m gpt-6.2-sol -c model_reasoning_effort=high -s read-only -- \
  'Read README.md and list the supported quota windows.' < /dev/null
```

With `--unit`, the launch must name the model and the reasoning effort. `run` marks the unit as started before the worker begins, and a started unit cannot run again: finish or cancel it, then gate a new unit ID. `select` identifies a home with available measured quota. It takes Business homes before the personal one, then an account whose weekly quota restarts within 24 hours, because the rest of that quota is lost, and then the least used account. It rejects future-dated `session_log` measurements. The resolver applies project authorization and projects burn for the chosen unit. Under the home lock, `run` applies the resolver's rules to the home, plus shared `codex` usage and the model's own quota entry where configured. A recorded outage blocks launch, the newest of the log and stored readings counts, and a reserved unit needs a profile that still authorizes its lane. After a cooldown expires, `run` stays blocked until a successful `probe` marks the home and the shared `codex` entry up. A probe under another account does not end an outage recorded for the previous one while its units are open. A model's own entry is marked up by the coordinator after its probe. It automatically matches an active, unstarted pending unit for the home and supplied model and effort. Pass `--unit <id>` to select a pending unit explicitly; an unknown, expired or finished ID is refused. `--unit-size <xs|s|m|l|xl>` sizes a standalone run. For a reserved unit it must equal the reserved size: to change the size, cancel the unit and gate it again with a new ID. The projection adds the launching unit once alongside other units' outstanding reservations. At or above the threshold the seat is ineligible, with a reason such as `projected 5h at/above threshold (94% >= 90%)`. The command exits `5` if no seat qualifies. Standalone runs without a matching pending unit or `--unit-size` have no projected cost of their own, but still count other units' reservations. The operator chooses their model, so the profile is not consulted. A standalone `--unit-size` projection also needs explicit Codex model and effort arguments.

On worker exit, `run` records the matched unit's `finished_at` before the post-run quota read. If the home becomes ineligible before launch, cancel the pending attempt and evaluate another account with a new unit ID. Post-run quota collection writes to the named key and preserves the log's source time. A quota-write timeout emits a warning and preserves the worker's exit code.

For a signed-in home without a current measurement, `python3 -I -B "$scripts/codex_pool.py" --workspace . probe --home work1` can make one fixed read-only measurement request. The probe respects quota blocks and uses its own prompt. Check `status` and retry `select` after the reading is available.

## Identify the model family and pool

Use the profile's optional `family` field for a verified model family, especially if the model ID is an alias. For example, a Claude model deployed in a `partner` pool can declare `"family": "claude"`. Review independence follows the model's family, including when a different provider hosts it. An unknown family cannot establish independence.

If the same `MODEL:EFFORT` matches multiple authorized pools, pass `resolve_lanes.py --candidate MODEL:EFFORT --candidate-pool POOL` before starting work. A unique match can use `--candidate MODEL:EFFORT` alone. `--candidate-pool` selects the deployment pool from the profile. `--account` binds a named Codex home within the `codex` pool.

A project can name the Claude or Gemini login it uses. See [project accounts](accounts.md).
