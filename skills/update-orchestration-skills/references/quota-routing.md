# Quota readings and Codex accounts

## Use current readings

Refresh quota before dispatch and after work finishes. A fresh reading of `0` is measured zero usage. A missing, reset, or stale required window blocks normal dispatch. Either a live percentage or a guarded projection at 90% moves new work to another lane. At 95%, the lane is stopped.

`observed_at` records the read time. `source_time` and the per-window source metadata record the measurement's age and validity. A recent read of a Codex session log can use a counter from an idle session while its quota period is active. Rereading a Claude cache preserves the original measurement time and validity. A manual update can include only the window that was measured. On write, the reader reports `ignored_windows` for older or conflicting observations and `write_skipped` if all incoming windows were ignored. For example, `read_quota.py --source manual --provider claude --five-hour 11 --write` preserves the previous weekly percentage, reset and observation time.

Antigravity's local reader declares `supported_windows: ["five_hour"]`. It prefers provider-reported pool IDs, then uses the Python reader's optional `pool_map` from exact model IDs to verified pool IDs. The built-in fallback groups `gemini-` and `hydrogen-` models under `gemini` and `claude-` models under `claude-agy`. Other models get their own `unmapped:` bucket in the pool report. Only the `gemini` bucket supplies the top-level Gemini quota reading. An unsupported weekly window produces no quota projection. A legacy weekly value may remain on disk with its original timestamp.

## Reserve capacity and record burn

Gate each attempt with `resolve_lanes.py --unit-size <size> --unit <id>`. A successful gate saves the request, resolved lane and pre-dispatch observations under `_pending`. The projection adds outstanding reservations to current usage and the new attempt's estimated burn with its safety margin. Reservations apply per supported window and quota constraint, including a named account and its shared Codex pool when configured.

An identical pending replay reports `pending_unit.reused: true` and sets `dispatch_ok: false`. A changed request for the same ID conflicts. Use a new ID for a different attempt or after completion, cancellation or expiry. Run `resolve_lanes.py --cancel-unit <id>` if the attempt is abandoned before collecting a sample.

Refresh quota after the worker finishes, then run `resolve_lanes.py --record-burn --unit <id> --format json`. A confirmed post-unit window releases remaining reserved capacity. If another window still needs a fresh post-unit reading, `pending_cleared` is `false`. Read `window_status` and refresh `pending_windows` for the chosen account. Refresh each shared pool or model listed in `pending_scopes` with its own measurements, then rerun the burn command with the same ID. The account can finish calibration while a shared reservation remains open. Overlap is tracked separately for each window. A late weekly counter can be shared even after the five-hour counter has closed. Each resolved window is processed once. A reset excludes that window from EWMA. Valid overlapping measurements update pool-level calibration only. Use `session_audit.py --prune-pending --dry-run` to preview cleanup when attempts reach 48 hours by `created_at`. Quota `source_time` measures reading freshness, and entries of unknown creation age are retained.

Capture the worker completion time in UTC before collecting post-run readings. Pass it on the first burn call, for example `--finished-at 2026-12-20T12:01:00Z`. Retries reuse the saved time. If omitted, shared reservations use the first burn call as the boundary. Earlier measurements can reduce the outstanding amount but cannot close a shared reservation. Refresh the listed counters after that boundary and retry the same unit. A valid reading between a completed job and the next dispatch stays attached to the completed job.

## Route a named Codex account

When changing the signed-in account on a home, finish existing reservations under the original account or choose a separate home. A log with only an inferred account cannot establish an account change. Use a reading that identifies the new account. A successful account change resets only that home's calibration. Refresh and rerun the gate if the launcher reports a changed or unverified identity.

Set up the workspace profile and provider state before using `--write`. Configure `.orchestration/codex-pool.json` with the signed-in Codex homes.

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
scripts=skills/update-orchestration-skills/scripts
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
printf '%s\n' "$gate" | python3 -c 'import json, sys; r = json.load(sys.stdin); sys.exit(0 if r["candidate"]["dispatch_ok"] and r["pending_unit"]["stored"] else 5)' || exit $?

python3 -I -B "$scripts/codex_pool.py" --workspace . run --home "$name" -- \
  exec -m gpt-6.2-sol -c model_reasoning_effort=high -s read-only -- \
  'Read README.md and list the supported quota windows.' < /dev/null
```

`select` identifies a home with available measured quota and rejects future-dated `session_log` measurements. The resolver applies project authorization and projects burn for the chosen unit. `run --home` pins that home and rechecks its quota plus any shared `codex` quota under the home lock. Pass the approved model and effort to Codex. If the home becomes ineligible before launch, cancel the pending attempt and evaluate another account with a new unit ID. Post-run quota collection writes to the named key and preserves the log's source time. A quota-write timeout emits a warning and preserves the worker's exit code.

For a signed-in home without a current measurement, `python3 -I -B "$scripts/codex_pool.py" --workspace . probe --home work1` can make one fixed read-only measurement request. The probe respects quota blocks and uses its own prompt. Check `status` and retry `select` after the reading is available.

## Identify the model family and pool

Use the profile's optional `family` field for a verified model family, especially if the model ID is an alias. For example, a Claude model deployed in a `partner` pool can declare `"family": "claude"`. Review independence follows the model's family, including when a different provider hosts it. An unknown family cannot establish independence.

If the same `MODEL:EFFORT` matches multiple authorized pools, pass `resolve_lanes.py --candidate MODEL:EFFORT --candidate-pool POOL` before starting work. A unique match can use `--candidate MODEL:EFFORT` alone. `--candidate-pool` selects the deployment pool from the profile. `--account` binds a named Codex home within the `codex` pool.
