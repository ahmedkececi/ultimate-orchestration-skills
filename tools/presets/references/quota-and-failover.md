<!-- block: title -->
# {{title}} Orchestration — Quota Levers, Load Balancing & Failover

## Quota levers

<!-- block: pools fable sol astra neon -->
- Claude chat, Claude Code and `claude -p` share five-hour and weekly limits.
  Check `/usage` for a separate Mythos/Fable allowance.
- Work and Codex share a weekly allowance, plus five hours on lower plans.
  Check `/status`. Astra uses several times as much as Sol. Luna uses little.
- Antigravity on Google AI Pro/Ultra shares a rolling five-hour window and
  weekly cap across Neon, Hydrogen and agy. Hydrogen also has plan-based
  CLI request limits. Check Antigravity usage and Gemini CLI `/stats`.
- DeepSeek uses prepaid balance or gateway request and token limits outside
  the subscriptions. Spread large jobs across independent pools up front.
<!-- block: claude opus fable -->
- **Check before a big fan-out.** Look at remaining allowance in each pool.
  If a fleet would plausibly use more than half of what is left in one pool's
  current window, split it across pools now.
- **Keep volume out of the Claude pool.** The main loop lives there now.
  Reading goes to Gemini, bulk to
  luna or DeepSeek, mechanical GPT-shaped execution to Sol. Claude delegates
  are for work that needs Claude-tier judgment.
<!-- block: opus opus -->
- **Protect the main loop.** When the Claude pool runs low, the main loop
  drops to `high` effort and its own review narrows too: it is already plan,
  direction and review only (the manager rule), and now every read and
  verification run also goes to a non-Claude delegate and reports are held
  to the four-line contract.
- **Spend astra and Mythos/Fable last.** Astra is the fastest drain on the ChatGPT
  pool; preserve the Mythos/Fable advisor's remaining allowance for hard calls.
<!-- block: fable fable -->
- **Protect the main loop's share.** When the Claude pool or the selected Mythos/Fable model’s own limit runs low, the main loop's own
  review narrows too: it is already plan, direction and review only (the
  manager rule), and now every read and verification run also goes to a
  delegate and reports are held to the four-line contract.
- **Spend astra last.** It is the fastest drain on the ChatGPT pool.
<!-- block: effort opus fable -->
- **Effort before tier.** When a result is close but not right, raise effort
  one step on the same tier before moving up. When a lane is routine, lower
  it; high effort uses allowance faster.
<!-- block: codex sol astra -->
- **Check before a big fan-out.** Check `/status` in Codex,
  `.orchestration/provider-state.json`, Gemini runner usage logs, and
  the configured DeepSeek quota or balance. If a fleet would use more than half of what is
  left in one pool's current window, split it across pools now.
- **Keep Opus-shaped, reading and bulk work out of the ChatGPT/Codex pool.**
  The manager and GPT workers share this pool. Send PG/HTTP pipelines,
  restricted data, localized UI/prompts and open-ended debugging to **Claude
  Opus `medium`**, wide reading/media/PDFs/screenshots to **Gemini Hydrogen
  `high`**, and publishable bulk to DeepSeek (`deepseek-flash`).
- **Protect the main loop.** Keep main-loop turns concise and never run loose multi-turn exploration
  directly in Codex; delegate wide reading to `gemini-4-hydrogen` `high`. At **90 %** of either the Codex five-hour or weekly window, move eligible delegated
  units off Codex (`Opus` `medium`/`high`, `Sonnet` `high`, `Neon` `medium`)
  and keep `.orchestration/orchestration-checkpoint.md` current; at **95 %** of either window (or on pre-dispatch `projected-overflow`), stop starting new large Codex delegates, finish running units,
  update `.orchestration/orchestration-checkpoint.md` and the handover note, and
  switch cleanly if needed.
- **Effort before tier.** When a Sol result is close but not right, raise
  effort one step (`high` → `xhigh`) before escalating models; when an `Opus`
  `medium` result is close, raise to `Opus` `high`.
<!-- block: neon neon -->
- **Check before a big fan-out.** Check `swarm{action:"models"}` for
  `quotas` (`quota_remaining` and `quota_resets`), `.orchestration/provider-state.json` and
  `/status` for Codex, and the configured DeepSeek quota or balance. If a fleet would use
  more than half of what is left in one pool's current window, split it
  across pools now.
- **Keep volume out of the Gemini pool.** The Neon main loop lives here.
  Every Hydrogen/Neon Swarm worker spends from this pool's 5-hour/weekly
  window too. Put code execution in Codex (`Sol`), large bulk in DeepSeek or
  `Luna`/`Terra`, and keep Gemini focused on media, visual inspection, wide
  source sweeps, and required cross-family reviews.
- **Protect the main loop.** At **90 %** of either the five-hour or weekly
  window, move eligible delegated units off Gemini and keep
  `.orchestration/orchestration-checkpoint.md` current; at **95 %** of either
  window (or on pre-dispatch `projected-overflow`), stop starting new large
  Gemini delegates, finish running units, update
  `.orchestration/orchestration-checkpoint.md` and the handover note, and
  switch cleanly if needed.
- **Spend Astra last.** Astra drains the ChatGPT pool fastest; reserve it for
  hard peer questions, Google-authored cross-family audits, and Codex-led
  management sessions.
- **Effort before tier.** When a result is close but not right, raise effort
  one step on the same tier before moving up (e.g. Sol `high` → Sol `xhigh`).
  When a lane is routine, keep effort at default.
<!-- block: levers -->
- **Start heavy fleets just after a window resets**, and ramp concurrency
  from a quarter of the planned width. Bursts trip per-minute limits.

## Approaching a limit: load balancing

The aim is to keep working as long as possible with no drop in quality, and
as fast as possible within that. Act **before** a pool runs dry, not after.

<!-- block: usage sol astra neon -->
Record pool usage, unit, lane and reason in the brief and checkpoint.
Keep locked decisions in the checkpoint.

<!-- block: outcomes fable sol astra neon -->
After accepting or rejecting the first delivery, skip environment failures.
Otherwise run `outcomes.py --workspace . record --unit <id> --role <role> --model <model> --effort <effort> --result <pass|fail>`.
For named Codex homes carry the account from `select --json` through
`resolve_lanes.py --account` to `run --home`.

<!-- block: read -->
1. **Read live usage right before dispatch and right after each unit, not
   estimates.** Claude: `/usage` (or `.orchestration/provider-state.json`);
   Codex: `read_quota.py --write` (or `/status`); Gemini/agy: Gemini runner usage logs and quota errors;
   DeepSeek: provider quota or balance. Price-per-task figures do not measure
   subscription burn. Treat the 5-minute TTL as the upper bound for idle
   readings only — always re-check live pool usage right before dispatching a
   delegated unit and right after it finishes.
2. **Unified thresholds (90 % move / 95 % stop for both five-hour and weekly
   windows).** Past the "move" mark (**90 %**, `deprioritized`), new delegated
   units go to the equivalent lane (the 1st fallback in the ladder below)
   instead of queuing on the pool; past the "stop" mark (**95 %**, `blocked`),
   no new large job starts there and running units finish. The main loop keeps
<!-- block: thresholds opus fable -->
   working past both.

<!-- block: thresholds sol astra neon -->
   working past both only as needed to finish checks and update the checkpoint.

<!-- block: limits -->
   | Pool | Move delegated units (`deprioritized`) | Stop large jobs, write the checkpoint (`blocked`) |
   |---|---|---|
   | Claude five-hour & weekly | **90 %** | **95 %** (keep the checkpoint current from 90 %) |
   | Codex five-hour & weekly | **90 %** | **95 %** |
   | Gemini/Antigravity five-hour via local RPC | **90 %** | **95 %** |
<!-- block: gateway sol astra neon -->
   | DeepSeek gateway daily, when applicable | **90 %** | **95 %** |
<!-- block: windows -->

   Both five-hour/daily and weekly windows share the same **90 % move / 95 %
   stop** thresholds, paired with the self-calibrating pre-dispatch guard below
   so a large unit cannot push an active window past 95 % mid-work.

   **Refresh live pool readings before dispatch (Codex log + manual writer):**
   - **Codex (no interactive `/status` needed):** run
     `python3 -I <skills>/uos-benchmarks/scripts/read_quota.py --write`
     (`<skills>` is `.claude/skills` or `.agents/skills`) **before**
     `resolve_lanes.py --unit-size ...`. It reads the newest Codex `rate_limits`
     event from `~/.codex/sessions/` and updates `five_hour_pct`, `weekly_pct`,
     `resets_at` and `observed_at` of `codex` in `.orchestration/provider-state.json`
     (file must already exist; other pools, `_calibration`, and `_pending` are untouched).
     `observed_at` records the read time. `source_time` and the per-window source
     metadata establish freshness. Rereading a Codex log or Claude cache preserves the
     source measurement time and validity.
     ChatGPT web usage shares the weekly pool but is not in the Codex log; read the weekly figure as a lower bound.
   - **Claude (`/usage`) or any non-Codex pool:** run
     `python3 -I <skills>/uos-benchmarks/scripts/read_quota.py --source manual --provider <pool> --five-hour <pct> --weekly <pct> [--five-hour-resets ISO] [--weekly-resets ISO] [--note TEXT] --write`
     to validate and atomically write the reading. Supply only the windows measured.
     Omitted percentages, resets and observation times remain in state.
   - **Antigravity local RPC:** only the measured five-hour window applies. The reader
     declares `supported_windows: ["five_hour"]` and preserves any legacy weekly reading
     and timestamp. The reader prefers provider-reported pool IDs. The [quota routing reference](../../uos-benchmarks/references/quota-routing.md#use-current-readings) explains `pool_map` and `unmapped:` buckets.
   - **Named Codex homes:** follow the [account workflow](../../uos-benchmarks/references/quota-routing.md#route-a-named-codex-account)
     to select, write the chosen home’s quota under its account key, evaluate `--account`,
     then launch with the same `run --home`. A configured shared `codex` reading also applies.

   **Pre-dispatch projected overflow guard, `--candidate` & self-calibration (`_calibration` / `_pending`):**
   Use the selected lane's dispatch decision. Normal dispatch requires a scored, authorized lane
   and a fresh percentage for every supported window. A measured `0` is usable. Refresh unknown
   or stale windows before dispatch. If `MODEL:EFFORT` matches several pools, pass `--candidate-pool`.
   Leave the hidden local lock files in place across handoffs.

   Task-type routing picks the lane; before dispatching, classify unit size and gate that lane with
   `resolve_lanes.py --role <role> --unit-size <xs|s|m|l|xl> --unit <id> [--candidate MODEL:EFFORT]`
   against fresh live readings in `.orchestration/provider-state.json`. `--candidate MODEL:EFFORT`
   reports the chosen lane's eligibility, pool state, `deprioritized`, projected headroom and
   `dispatch_ok` without changing the overall ranking, and Markdown prints `dispatch_ok: true|false`
   explicitly on its own line (and for `--candidate`) so JSON parsing is unnecessary. The resolver computes
   `projected = current + outstanding_reservations + estimated_burn × safety_margin` for each known fresh
   window:

   | Unit size | Multiplier | Typical scope |
   |---|---|---|
   | `xs` | `0.25×` | One-line fix, single lookup, tiny config edit |
   | `s` | `0.55×` | Small scoped edit, targeted test or quick check |
   | `m` | `1.00×` | Standard single-module implementation, test suite or review |
   | `l` | `1.90×` | Multi-file feature, refactor, migration or heavy cross-family review |
   | `xl` | `3.20×` | Large multi-module sweep or migration (split into smaller units when headroom is tight) |

   - **`projected-overflow` (`projected >= 95 %` stop):** The lane is marked
     `blocked` and **must not receive the unit** (for example, Codex at 89 %
     five-hour with an ~11 % `l` unit projects `89 % + 11 % × 1.2 = 102.2 % >= 95 %`).
     Route to a healthy equivalent fallback or split the unit into smaller
     pieces that project below 90 % in every supported window.
   - **`projected-deprioritized` (`90 % <= projected < 95 %`):** The lane is
     deprioritized so healthy equivalent lanes with headroom rank ahead of it.
   - **A recommended or `--candidate` lane flagged `deprioritized` or `projected-deprioritized`**
     (`dispatch_ok: false` in both Markdown and JSON): **do not dispatch new units to that pool.** Take the next ladder
     step (label it below-tier and raise verification one step) or wait for the
     reset. `projected-overflow` (`>= 95 %`) is a hard stop: the lane is
     excluded and never receives the unit.
   - **Cold-start & automatic EWMA plan calibration (`_pending` → `--record-burn --unit <id>`):** On cold start (`0`
     samples), `resolve_lanes.py` uses conservative medium-unit baselines
     (`codex` 5.0%/2.0%, `claude` 6.0%/2.5%, `gemini` 4.5%/1.8%, `deepseek`
     2.0%/1.0% for 5h/weekly, scaled by model weight) with `safety_margin = 1.40`
     (dropping to `1.25` at 1–2 samples and adaptive
     `min(1.50, max(1.15, max_ratio))` at 3+ samples; optional override
     `--safety-margin <1.0..3.0>`).
   - **Reservations and calibration.** With `--unit-size`, a dispatchable `--unit <id>` binds the attempt to the request and its resolved lane, then reserves capacity in each supported window. An identical pending replay blocks a second dispatch. JSON reports `pending_unit.reused: true`, and the candidate gets `pending-replay` when `--candidate` is set. A conflicting request or terminal ID returns an error. Projections include outstanding reservations for the pool and any applicable account scopes. Observed usage reconciles reserved capacity. A confirmed post-unit reading releases only that window's reservation, leaving any still-pending window's reservation in place until a reading confirms that window or the attempt is cancelled. Use `--cancel-unit <id>` to release an abandoned attempt without sampling it.
   - **Post-unit readings.** Capture the worker's UTC finish time before refreshing. Pass `--finished-at <ISO-8601>` on the first burn call when known. Otherwise shared counters must be measured at or after that call. Refresh usage and run `--record-burn --unit <id> --format json`. It reads the baseline from `_pending` and the new observation from live state, with explicit before and after overrides available. The default EWMA alpha is 0.35. Resets exclude only the affected window from EWMA. Use `--reset-occurred` when all supplied windows should be excluded. Only the overlapping windows train pool-level EWMA exclusively. When `pending_cleared` is false, inspect `window_status`, refresh `pending_windows` and the shared counters in `pending_scopes`, then record again with the same ID.
3. **Spread by headroom.** When a fan-out has several equivalent lanes,
   split units in proportion to each pool's remaining allowance, not evenly.
   Available free capacity takes bulk first.
4. **Equivalent means equal or better on the lane's task profile**, within 3
   points on a comparable scale. See Model notes for the workspace and historical data.
   Among equivalents, take the
   lowest time per task. A model far above the lane is used only if it is
   also no slower and lighter on its pool than the next equivalent. **When
   two fallbacks are both equivalent, the pool with more headroom wins and
   speed only breaks a tie**; that is what keeps use even across pools.
<!-- block: gemini opus fable -->
5. **Protect Gemini's media and review lanes at the standard threshold.**
   Hydrogen covers media, wide reading and search, and Neon covers second-eye
   work, independent review and media fallback. Gemini uses the same unified
   thresholds as every other pool (**90 %** move / **95 %** stop across both
   five-hour/daily and weekly windows). When Gemini nears 90 % on either
   window, prioritize media first.
<!-- block: gemini sol astra -->
5. **Gemini uses the standard pool thresholds.**
   Hydrogen covers media, wide reading and search, and Neon covers second-eye
   work, independent review and media fallback. Gemini follows the same
   **90 %** move / **95 %** stop thresholds across both five-hour/daily and
   weekly windows as every other pool. When Gemini nears 90 % on either window,
   prioritize media and required reviews.
<!-- block: gemini neon -->
5. **Gemini uses the standard pool thresholds.**
   Hydrogen covers media, wide reading and search, and Neon covers the main
   loop (here), second-eye work, independent review and media fallback.
   Gemini follows the same **90 %** move / **95 %** stop thresholds across
   both five-hour/daily and weekly windows as every other pool. When Gemini
   nears 90 % on either window, prioritize main-loop turns, media and
   mandatory reviews.
<!-- block: verification -->
6. **Raise verification for weaker fallbacks.** The resolver compares current
   scores; when it marks a lane below, raise verification one step. Label the
   output and prefer waiting when reset is within about 30 minutes.
7. **agy's Claude models are not a fallback lane.** Reserve them for configured
   short single jobs only.

## When a limit is hit

### 1. Classify the error

| Class | What it looks like | Meaning |
|---|---|---|
| **A. Throttle** | HTTP 429 with a short retry hint; "slow down and try again after N seconds"; HTTP 503 or 529 overloaded; Claude Code's "Server is temporarily limiting requests (not your usage limit)"; DeepSeek 429 | Too fast right now. Capacity returns in seconds to minutes. |
<!-- block: errors opus fable -->
| **B. Window exhausted** | "5-hour limit reached · resets [time]"; a Codex usage-limit message with a reset time; Gemini `RESOURCE_EXHAUSTED` on the daily quota | This window's allowance is gone. A reset time is known, hours away at most. |
| **C. Plan exhausted** | "You've hit your weekly limit"; "Model-specific usage limit reached"; DeepSeek balance depleted (HTTP 402) | Nothing returns without waiting days or paying. |
<!-- block: errors sol astra -->
| **B. Window exhausted** | "You've hit your usage limit... try again at [time]" in Codex; "5-hour limit reached · resets [time]" in Claude; Gemini `RESOURCE_EXHAUSTED` on daily/5h quota | This window's allowance is gone. A reset time is known, hours away at most. |
| **C. Plan exhausted** | "You've hit your weekly limit"; "Model-specific usage limit reached"; DeepSeek balance depleted (HTTP 402) | Nothing returns without waiting days or paying. |
<!-- block: errors neon -->
| **B. Window exhausted** | "5-hour limit reached · resets [time]"; a Codex usage-limit message with a reset time; Gemini `RESOURCE_EXHAUSTED` or Antigravity `quota_remaining: 0%` with reset time | This window's allowance is gone. A reset time is known, hours away at most. |
| **C. Plan exhausted** | "You've hit your weekly limit"; "Model-specific usage limit reached"; weekly Antigravity cap depleted; DeepSeek balance depleted (HTTP 402) | Nothing returns without waiting days or paying. |
<!-- block: classes -->
| **D. Not a limit** | HTTP 400, 401, 403; context length exceeded; model not found; content refusal | The request is wrong. No other provider will fix it. |
| **E. Lane's own failure** | The model stops on its own mistake, not on the work or a limit: a tool-permission denial it caused (e.g. agy: a shell command typed into the file-read tool, a read outside the workspace), an early exit with no output, a file-lock collision | The lane is unreliable for this unit right now. |
| **F. Timeout / Hung lane** | Worker stalls on an interactive prompt, enters a runaway loop, or exceeds its bounded time/step budget (guide: 5–10 min small/medium, 15 min heavy review/complex) | The lane is wedged, not making progress. Always launch CLI runners non-interactively with `< /dev/null` and `CI=true`. |

Read the message, not only the status code: Claude Code and Codex state the
reset time, and Gemini's error description says which limit was hit. When the
class is unclear, treat it as A once; if the same error returns after the
backoff, treat it as B.

### 2. Act on the class

- **A, throttle.** Wait for the server's retry hint, or 5, 20, then 60
  seconds with jitter. Halve that lane's concurrency before retrying; for
  DeepSeek, narrowing concurrency is the whole fix. Three attempts, then mark
  the lane down for 15 minutes and continue as B.
- **B, window exhausted.** Record the reset time in `.orchestration/provider-state.json`. If it is within about 20
  minutes and other lanes have work, reorder and come back. Otherwise fail
  over along the ladder. Tell the operator once.
<!-- block: plan opus fable -->
- **C, plan exhausted.** Mark the affected model or shared pool down in `.orchestration/provider-state.json` until its reset,
  fail over, and tell the operator, naming any paid options without taking them. For a
  depleted DeepSeek balance, ask the operator to top up.
<!-- block: plan sol astra neon -->
- **C, plan exhausted.** Mark the affected model or shared pool down in
  `.orchestration/provider-state.json` until its reset, fail over, and tell the operator, naming any paid options without
  taking them. For a depleted DeepSeek quota, report and wait or route
  along the ladder.
<!-- block: request -->
- **D, not a limit.** Do not fail over. Fix the request.
<!-- block: lane opus fable -->
- **E, lane's own failure.** Count these per lane in `.orchestration/orchestration-ledger.md`. A failure the main loop caused (a wrong path or conversation id in the brief, overlapping file scopes) does not count. After each one, add the trap to the brief and relaunch on the same lane. When a lane has made **more than three** (on the fourth), new units for that lane go to its 1st fallback in the ladder below, and a unit that was running moves too. If the fallback fails as well, the next step in the ladder continues from where it stopped, from files, not from zero. The quota thresholds still apply to the fallback. Reset per-lane Class E counters per session (or after a clean cooldown probe) so a lane is not permanently blacklisted across days.
<!-- block: lane sol astra neon -->
- **E, lane's own failure.** Count these per lane in
  `.orchestration/orchestration-ledger.md`. A failure the main loop caused (a wrong path or
  conversation id in the brief, missing tool access, an incorrect workspace,
  overlapping files) does not count. After each lane-owned failure, add the
  trap to the brief and relaunch on the same lane. When a lane has made
  **more than three** (on the fourth), new units for that lane go to its 1st
  fallback in the ladder below, and a unit that was running moves too. Go on
  with the same half-finished files (see Handoff rules), and revert only that
  unit's own edits when the files are unusable. If the fallback continues from
  verified output artifacts written to files, read those files rather than
  restarting completed sub-items from zero. The quota thresholds still apply
  to the fallback. Reset per-lane Class E counters per session (or after a clean
  cooldown probe) so a lane is not permanently blacklisted across days.
<!-- block: hang opus fable sol astra -->
- **F, timeout / hung lane.** Terminate the hung process. Go on with the same
  files (`uos run resume`, or give the next lane the brief and present diff),
  and revert only that unit's own edits if the files are unusable (see Handoff
  rules). Tighten scope or constraints once before retrying. On a second hang
  for the same lane/unit, treat it as Class E and fail over along the ladder.

<!-- block: hang neon -->
- **F, timeout / hung lane.** Always launch CLI runners non-interactively
  (`< /dev/null` and `CI=true`) with bounded budgets (5–10 min for small/medium
  units, 15 min for heavy review/complex units). If a worker hangs or exceeds
  its budget, terminate the process. Go on with the same files (`uos run
  resume`, or give the next lane the brief and present diff), and revert only
  that unit's own edits if the files are unusable (see Handoff rules). Tighten
  the brief/scope once, and retry on the same lane. On a second hang, treat the
  failure as Class E and fail over along the ladder.

<!-- block: ladders -->
### 3. Failover ladders

Move left to right through the default ladder, skipping down pools and any
provider excluded by the hard rule on data. Use a different company's
model, or the same model through another client with independent capacity.
Hydrogen video/audio may use Neon under the media exception below.

Check the current workspace measurements described in Model notes. Resolve Mythos/Fable to the configured exact model and effort. Compare
that model on the needed task profiles, then use comparable
task times and live headroom as described above. The listed order reflects
the default fallback sequence; a refreshed, comparable result may change the
ranking among eligible lanes. Add a newly measured model only if the project
profile authorizes its runner, data scope, and budget. Never treat an
unmeasured comparison as equivalent.

| Lane that failed (profile it needs) | 1st fallback | 2nd fallback | 3rd fallback | If all fail |
|---|---|---|---|---|
<!-- block: manager opus -->
| **Main loop** Opus `high` | Whole Claude pool down: gpt-6.3-astra `medium` (`uos-astra`) or lower-burn gpt-6.2-sol `xhigh` (`uos-sol`) in Codex. Use the knowledge-work profile to confirm equivalence. For a high-stakes document/PDF judgment, add a gemini-4-neon `high` review. | Codex also down: Antigravity **Orchestrator (Neon)** or **gemini-4-neon** `high`. See the handover below. | | Wait for reset |
| **Mythos/Fable advisor** `medium` | gemini-4-neon `high` | gpt-6.3-astra `medium` with the same question | | Decide without the second opinion and say so |
<!-- block: manager fable -->
| **Main loop** Mythos/Fable `medium` | Whole Claude pool down: gpt-6.3-astra `medium` (`uos-astra`) or lower-burn gpt-6.2-sol `xhigh` (`uos-sol`) in Codex. Check the selected manager’s accuracy profile separately; for a high-stakes document/PDF judgment, add a gemini-4-neon `high` review. Mythos/Fable model-specific limit: Opus `xhigh` as main loop in the Claude app, under `uos-opus`. | Codex also down: Antigravity **Orchestrator (Neon)** or **gemini-4-neon** `high`. See the handover below. | | Wait for reset |
<!-- block: manager sol astra -->
| **Main loop** {{manager}} | Antigravity **Orchestrator (Neon)** or **`gemini-4-neon`** `high` under `uos-neon` | **Mythos/Fable** `medium` or **Opus** `high` in Claude app under `uos-fable` / `uos-opus` | | Wait for reset |
| **Mythos/Fable advisor** `medium` | `gemini-4-neon` `high` | `Opus` `high` | | Decide without the second opinion and say so |
<!-- block: manager neon -->
| **Main loop** Orchestrator (Neon) / `gemini-4-neon` `high` | **Mythos/Fable** `medium` or **Opus** `high` in the Claude app under `uos-fable` / `uos-opus` | **`gpt-6.3-astra`** `medium` (under `uos-astra`) or lower-burn **`gpt-6.2-sol`** `xhigh` (under `uos-sol`) in Codex | | Wait for reset |
| **Mythos/Fable advisor** `medium` | `gpt-6.3-astra` `medium` with the same question (cross-family from Neon) | `Opus` `high` | | Decide without the second opinion and say so |
<!-- block: opus -->
| **Opus delegate** `medium` | gpt-6.2-sol `high`, with a step-by-step brief | gemini-4-neon `medium` | gemini-4-hydrogen `high` | Wait for reset |
<!-- block: escalate opus fable neon -->
| **Opus** `high`, escalation | gpt-6.3-astra `medium` | gemini-4-neon `high` | | Wait for reset |
<!-- block: escalate sol astra -->
| **Opus** `high`, escalation | `gemini-4-neon` `high` (cross-family from GPT) | `gpt-6.2-sol` `xhigh` (Codex escalation; avoids spawning Astra sub-agents per hard rule 2) | | Wait for reset |
<!-- block: sonnet opus -->
| **Sonnet** `medium` or `high` | gpt-6.2-sol `high` | gemini-4-hydrogen `high` | | Wait for reset |
<!-- block: sonnet fable sol astra neon -->
| **Sonnet** `high` | gpt-6.2-sol `high` | gemini-4-hydrogen `high` | | Wait for reset |
<!-- block: sol -->
| **Haiku** `high` | gpt-6.1-terra `medium` (sample the first job on a new runner; if it fails, gpt-6.2-sol `high`) | gemini-4-hydrogen `medium` | | Queue |
| **gpt-6.2-sol** `xhigh` | gemini-4-neon `high` | gemini-4-neon `medium` | Opus `high` | Wait for reset |
| **gpt-6.2-sol** `high`, default | gemini-4-neon `medium` | Opus `high` | gemini-4-hydrogen `high` | Wait for reset |
<!-- block: astra opus -->
| **gpt-6.3-astra** `medium` | Mythos/Fable advisor if available | gemini-4-neon `high` | Opus `high` (**same-family** with Opus main loop — label explicitly) | Skip the second opinion and say so |
<!-- block: astra fable -->
| **gpt-6.3-astra** `medium` | Mythos/Fable advisor if available and distinct from the main-loop model | gemini-4-neon `high` | Opus `high` (**same-family** with Claude main loop — label explicitly) | Skip the second opinion and say so |
<!-- block: astra neon -->
| **gpt-6.3-astra** `medium` | Mythos/Fable advisor `medium` (cross-family) | `Opus` `high` (cross-family) | Only when both Codex and Claude are unavailable: fresh isolated `gemini-4-neon` `high` (**same-family** when Neon is main loop — label explicitly) | Skip the second opinion and say so |
<!-- block: media -->
| **gpt-6-luna** `high` (knowledge work) | gemini-4-hydrogen `low` | deepseek-flash (slower, first choice for very large publishable batches when budget permits) | Haiku `medium` (faster for small or restricted batches) | Queue |
| **gemini-4-hydrogen** `high`, PDFs, images, reading, search | gpt-6.3-astra `medium`. Require sources. | Sonnet `high` (Claude), for bulk reading only | | Queue |
| **gemini-4-hydrogen**, video or audio | gemini-4-neon `high` (media only). Keep Hydrogen first for media when it has headroom. | | | Queue if a shared Gemini limit takes down both |
<!-- block: review opus fable -->
| **gemini-4-neon** `high`, reviewer | gpt-6.3-astra `medium`. For GPT-authored work use Opus `high`. | | | Queue independent review |
| **gemini-4-neon** `medium`, second eye | gpt-6.3-astra `medium` | For GPT-authored work or Codex down: Opus `medium` | | Skip the second eye and say so |
<!-- block: review sol astra -->
| **gemini-4-neon** `high`, reviewer | For GPT-authored work: `Opus` `high` (never route GPT-authored review to Astra). For Claude- or Google-authored work: `Opus` `high` (for Google) or `gpt-6.3-astra` `medium` (Management review only if GPT is main loop). | | | Queue independent cross-family review |
| **gemini-4-neon** `medium`, second eye | For GPT-authored work: `Opus` `medium`. For Claude- or Google-authored work: `gpt-6.3-astra` `medium`. | | | Skip the second eye and say so |
<!-- block: review neon -->
| **gemini-4-neon** `high`, reviewer | For Claude- or Google-authored work: `gpt-6.3-astra` `medium` (never for GPT-authored work). For GPT-authored work: `Opus` `high`. | | | Queue independent cross-family review |
| **gemini-4-neon** `medium`, second eye | For Claude- or Google-authored work: `gpt-6.3-astra` `medium`. | For GPT- or Google-authored work: `Opus` `medium` | | Skip the second eye and say so |
<!-- block: deepseek -->
| **deepseek-flash** | gpt-6.2-sol `high` (light on Codex) | gemini-4-hydrogen `medium` | Sonnet `high` (Claude) | Queue |

<!-- block: limits opus -->
**Limits attach to pools, not model names.** A Claude five-hour or weekly
limit takes down the main loop and every Claude delegate together; a Mythos/Fable model-specific limit can take down just the advisor. A Codex limit takes down Sol,
astra, terra and luna together. A shared Gemini limit takes down Hydrogen and Neon
together.

<!-- block: limits fable -->
**Work out what actually went down.** Limits attach to pools, not to model
names.

- If the client reports a Mythos/Fable model-specific limit, suspend only the
  affected model. Confirm the shared Claude pool is available before moving
  the main loop to Opus in the Claude app (below).
- A Claude five-hour or weekly limit takes down the **whole Claude family**,
  main loop included. The ladder must leave the family.
- A Codex usage limit takes down Sol, astra, terra and luna together.
- A shared Gemini limit takes down Hydrogen and Neon together.

<!-- block: relay -->
**Manager relay.** If the user turned it on (`uos relay`), a program hands the project
to the next manager by itself. Keep the note fresh with `relay.py note --file FILE` when the
hook asks. For "go on when my quota ends", "hand over now" or "connect my phone" read
`uos-benchmarks/references/relay.md`. Only the user turns it on or chooses when it asks.

<!-- block: handover opus fable -->
**When the whole Claude family is down:**

The operator talks to the main loop through the Claude app, and the app
stops answering when the Claude pool is down, so the main loop cannot hand
over at that moment. The handover is prepared **before** it is needed:

1. **At 90 % of either the Claude five-hour or weekly window (stop mark 95 %, or earlier on `projected-overflow`)**,
   the main loop brings `.orchestration/orchestration-checkpoint.md` and the handover note
   up to date (goal, decisions, units with status, outputs, decisions still
   open), and commits, so a successor needs nothing from Claude.
2. If the pool goes down and the reset is within about 30 minutes, the
   operator waits. Rebuilding the stack on another family costs more.
3. Otherwise the operator opens Codex in the project folder with
   `codex -m gpt-6.3-astra -c model_reasoning_effort=medium` and invokes `uos-astra` (or, for lower Codex quota burn, `codex -m gpt-6.2-sol -c model_reasoning_effort=xhigh` with `uos-sol`) with the current checkpoint.
   Follow the project handover rules for checkpointing, decisions that must wait, and
   delegation to Sol, Neon and Hydrogen. Send document/PDF-heavy judgments
   to gemini-4-neon `high` for review. If Codex is down too, the operator
   opens the project in Antigravity with **Orchestrator (Neon)** or
   **gemini-4-neon** `high` and invokes `uos-neon` with the current checkpoint.
4. When Claude returns, the operator opens a new Claude session; the main
   loop reads the checkpoint and reviews the handover period's work before it is
   treated as final. Hold the final synthesis for that return when the
   deliverable is not urgent, and mark it as pending.

<!-- block: switch fable -->
A **Mythos/Fable model-specific** limit with the rest of the Claude pool up is a
main-loop exception to the other-company rule: the operator switches the Claude app's
model to Opus (`high` or `xhigh`) and the main loop runs under
`uos-opus`, because the Claude app runs only Claude models.

<!-- block: limits sol astra -->
**Limits attach to pools, not model names.** A ChatGPT/Codex usage limit takes
down the main loop, Sol, Astra, Terra and Luna together. A Claude limit takes
down Mythos/Fable, Opus, Sonnet and Haiku together (a model-specific limit can leave the other Claude lanes available). A shared Gemini limit takes down
Hydrogen and Neon together.

**When the ChatGPT / Codex pool runs low or goes down:**

1. At **90 %** of either the five-hour or weekly window, move
   eligible delegated units off Codex (to **Claude `Opus` `medium`/`high`**,
   **`Sonnet` `high`**, or **`gemini-4-neon` `medium`** along the ladders) and
   keep `.orchestration/orchestration-checkpoint.md` current.
<!-- block: switch astra -->
   To save quota earlier, switch to `$uos-sol` (`gpt-6.2-sol` `xhigh`).
<!-- block: handover sol astra -->
2. At **95 %** of either the five-hour or weekly window (or when pre-dispatch
   `resolve_lanes.py --unit-size` flags `projected-overflow`), stop
   starting new large Codex delegates, finish running units, update `.orchestration/orchestration-checkpoint.md` and the handover note, and commit them (`.orchestration/provider-state.json` stays local) before Codex refuses turns.
3. If Codex hits its limit and resets within ~30 minutes, wait rather than
   rebuilding the stack. Otherwise switch to **Antigravity (`uos-neon`,
   Orchestrator (Neon) / `gemini-4-neon` `high`)** or **Claude
   (`uos-fable` / `uos-opus`)**.

<!-- block: handover neon -->
**Limits attach to pools, not model names.** A shared Antigravity/Gemini
five-hour or weekly limit takes down the Neon main loop, Neon reviewers and
Hydrogen workers together. A Codex usage limit takes down Sol, Astra, Terra
and Luna together. A Claude limit takes down Mythos/Fable, Opus, Sonnet and
Haiku together (a model-specific limit can leave the other Claude lanes available).

**When the Gemini / Antigravity pool runs low or goes down:**

1. At **90 %** of either the five-hour or weekly window, move
   eligible delegated units off Gemini and keep
   `.orchestration/orchestration-checkpoint.md` current; at **95 %** of either
   window (or when pre-dispatch `resolve_lanes.py --unit-size` flags
   `projected-overflow`), stop starting new large Swarm/agy delegates, finish
   running units, update `.orchestration/orchestration-checkpoint.md` and the handover note, commit them, and switch cleanly before Antigravity refuses turns.
2. If the Gemini pool is exhausted and resets within ~30 minutes, wait rather
   than rebuilding the stack. Otherwise switch to **Claude
   (`uos-fable` / `uos-opus`)** or **Codex
   (`uos-astra`, `codex -m gpt-6.3-astra -c model_reasoning_effort=medium`;
   or lower-burn `uos-sol`, `codex -m gpt-6.2-sol -c model_reasoning_effort=xhigh`)**.

<!-- block: state -->
### 4. Handoff rules

A fallback lane starts from files, never from another model's memory.

- **Single-manager claim (`manager-lock.json`).** Only one manager session may coordinate a workspace at a time. At session start run `python3 -I <skills>/uos-benchmarks/scripts/manager_lock.py status` then `claim --who <label>` (main loop + short session hint, e.g. `{{preset}}-s1`; stored locally in `.orchestration/manager-lock.json`, git-ignored alongside `provider-state.json`, default 30-min TTL). `claim` prints `claim file: <path>` (a private file under the self-ignoring `.orchestration/manager-claims/`); record the path, relative to the workspace, in the checkpoint's manager line and pass `--claim-file <path>` to `heartbeat` whenever updating the checkpoint, to `release` at handoff or session end, and to `claim` when renewing. The scripts read the file; do not open it or copy its contents. `--who` alone never matches an active claim, and a new session (even of the same model) must **never** use another session's claim file: if `claim` exits with code 2 (another session holds a fresh claim), **stop and ask the operator** — never dispatch; pass `--force` (on `claim` or `release`) only with explicit operator approval. An expired claim can be taken without one.
- **Checkpoint file.** `.orchestration/orchestration-checkpoint.md` holds the
  goal, decisions made and why, the unit list with a status per
  unit (todo, running, done, verified), where each output lives, and open
  questions. Write it before any fan-out, update it lightly after each accepted
  unit (not only at 90%/95% quota or before fan-outs), and update it whenever a
  unit changes state. Commit it with the project, together with `orchestration-ledger.md`, so the handover history survives across clients (ignore them only if you keep handovers local); `provider-state.json` and `manager-lock.json` stay local and git-ignored.
- **Compaction recovery.** Whenever context compaction or session resume occurs,
  re-read `.orchestration/orchestration-checkpoint.md`,
  `.orchestration/provider-state.json`, and `git status --short` before spawning
  any new delegate.
- **Continue from the same files.** When quota, login or time ends mid-unit,
  another allowed model goes on with the same half-finished files, at most
  twice. `uos run` does this by itself (`uos run resume` continues an
  interrupted run). By hand, give the next lane the brief and the present diff.
  For steps that must not run twice (migrations, sends, live writes), check the
  state first before continuing.
- **Rewrite the brief for the new reader.** An Opus brief handed to Sol
  unchanged will underperform. Use the brief shape of the receiving lane.
- **Tag outputs with the model that produced them**, and sample each model's
  share separately before merging.
- **Raise verification one step** for work that fell to a lighter lane than
  the policy intended.
- **Revert only when the files are unusable.** Keep the interrupted unit's
  half-finished edits when the next lane can continue from them. Revert only
  when the files are unusable (for example a file cut in the middle that the
  next lane cannot repair), and revert **only that unit's own edits** back to
  HEAD (never touch pre-existing dirty or user-owned files or other units'
  committed work). Output reports and artifacts inside the unit's work directory
  may be preserved as evidence.

### 5. Provider state and recovery

Keep `.orchestration/provider-state.json` so every agent routes around a pool
that is down instead of rediscovering it.

```json
{
  "claude":          {"status": "up", "down_until": null, "limit": null, "five_hour_pct": null, "weekly_pct": null, "resets_at": null, "observed_at": null},
  "claude-model-id": {"status": "up", "down_until": null, "limit": null, "five_hour_pct": null, "weekly_pct": null, "resets_at": null, "observed_at": null},
  "codex":           {"status": "up", "down_until": null, "limit": null, "five_hour_pct": null, "weekly_pct": null, "resets_at": null, "observed_at": null},
  "gemini":          {"status": "up", "down_until": null, "limit": null, "five_hour_pct": null, "weekly_pct": null, "resets_at": null, "observed_at": null},
  "deepseek":        {"status": "up", "down_until": null, "limit": null, "five_hour_pct": null, "weekly_pct": null, "resets_at": null, "observed_at": null}
}
```

<!-- block: advisor opus sol astra neon -->
- Under this policy a model ID entry tracks only that advisor. The `claude` entry tracks the shared pool.
<!-- block: manager fable -->
- Track the selected Mythos/Fable limit under its exact model ID and shared usage under `claude`.
<!-- block: recovery -->
- **Pre-dispatch & post-unit checks + 5-minute TTL:** Check live usage right
  before dispatching each unit (`resolve_lanes.py --unit-size <xs|s|m|l|xl>`)
  and right after it finishes (`resolve_lanes.py --record-burn`, which updates
  live `after` percentages and the reserved `_calibration` EWMA key inside
  `.orchestration/provider-state.json`; `_calibration` is never treated as a
  provider entry). A missing percentage is unknown. Use the source metadata
  and reset times of each supported window to determine whether its measurement
  is usable, including the default **5-minute** freshness limit.
- **Single-writer invariant:** Only the coordinator writes `.orchestration/*`
  state files (`provider-state.json`, `orchestration-checkpoint.md`,
  `orchestration-ledger.md`); workers write only to their scoped deliverable or
  output files.
- When `down_until` passes, send **one** small request as a probe. On
  success, mark the pool up and return new work to its normal lane. On
  failure, extend `down_until` and wait 15 minutes before probing again.
- Work already running on a fallback lane finishes there; only new units
  return to the primary lane.
- When the main loop returns, it reviews anything a lighter lane produced in
  its absence before that is treated as final.
