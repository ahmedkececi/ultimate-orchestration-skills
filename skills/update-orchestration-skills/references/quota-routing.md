# Quota readings and Codex accounts

## Use current readings

Refresh quota before dispatch and after work finishes. A fresh reading of `0` is measured zero usage. A missing, reset, or stale required window blocks normal dispatch. Either a live percentage or a guarded projection at 90% moves new work to another lane. At 95%, the lane is stopped.

`observed_at` records the read time. `source_time` and the per-window source metadata record the measurement's age and validity. A recent read of a Codex session log can use a counter from an idle session while its quota period is active. Rereading a Claude cache preserves the original measurement time and validity. A manual update can include only the window that was measured. For example, `read_quota.py --source manual --provider claude --five-hour 11 --write` preserves the previous weekly percentage, reset and observation time.

Antigravity's local reader declares `supported_windows: ["five_hour"]` and uses the measured five-hour window for routing. An unsupported weekly window produces no quota projection. A legacy weekly value may remain on disk with its original timestamp. Declare single-window support only when it matches the provider's actual quota policy.

## Route a named Codex account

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

`select` identifies a home with available measured quota. The resolver applies project authorization and projects burn for the chosen unit. `run --home` pins the same home and rechecks its actual quota plus any shared `codex` quota under the home lock. The launcher accepts ordinary Codex arguments, so pass the same model and effort that the resolver approved. If the home becomes ineligible, select and evaluate again before using another account. Successful quota collection after a run writes to the named key and preserves the log's source time.

For a signed-in home without a current measurement, `python3 -I -B "$scripts/codex_pool.py" --workspace . probe --home work1` can make one fixed read-only measurement request. The probe respects quota blocks and uses its own prompt. Check `status` and retry `select` after the reading is available.

## Identify the model family and pool

Use the profile's optional `family` field for a verified model family, especially if the model ID is an alias. For example, a Claude model deployed in a `partner` pool can declare `"family": "claude"`. Review independence follows the model's family, including when a different provider hosts it. An unknown family cannot establish independence.

If the same `MODEL:EFFORT` matches multiple authorized pools, pass `resolve_lanes.py --candidate MODEL:EFFORT --candidate-pool POOL` before starting work. A unique match can use `--candidate MODEL:EFFORT` alone. `--candidate-pool` selects the deployment pool from the profile. `--account` binds a named Codex home within the `codex` pool.
