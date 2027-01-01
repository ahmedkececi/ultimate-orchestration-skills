<!-- block: setup -->
# {{title}} Orchestration — CLI Lanes, Model Notes & Routing Ledger

## First-run bootstrap

When `.orchestration/project-profile.md` is missing, or during initial setup: Do not stall, ask where `.orchestration/` files are, or silently skip an uninstalled or signed-out CLI that the operator wants to use. Creating these records and checking the CLIs is your job. Run these four steps in order before the first unit:
1. **Detect local CLIs, auth & available model IDs:** Run these read-only checks (also for `gemini` if used) — `command -v claude codex agy`, `CI=true claude auth status --text`, `codex login status`, and `agy --help` (or active Antigravity session) — note the live model IDs each account supports, and show a compact status table (`CLI | Installed | Signed in`). Run `logins.py` from the `uos-benchmarks/scripts` folder too. It lists the logins of the three providers that are already on this computer, also in folders such as `~/.codex-work`, with their quota, so that the operator can choose between them. For the quota it asks each provider with that login, and Claude Code may renew an expired one. It prints names, folders and quota, never tokens. No login is used for work or added to the project until the operator has chosen it in step 2.
2. **Ask which pools to enable:** First learn the project. Only read, and keep it short: file names, README and instruction files, build and test setup, recent commits. Never open files that look private (`.env*`, keys, customer data). Propose them as restricted.
   - **Existing project:** Say in a few lines what it is and what state it is in. Fill in (b) and (c) from what you found, and ask only what the files do not show.
   - **New or empty project:** Ask what the operator wants to build and propose defaults. After setup, make a plan with them before any work: goal, first version, steps and how to check each one.
   - **Unclear:** Ask which of the two it is.

   Then ask the operator in one short message to confirm: (a) which CLIs/pools to use here (never force installing unused tools), and whether to use all logins when `logins.py` found several of one provider, (b) writable paths, restricted paths, and an existing task backlog or deferred verification file to point to, and (c) test commands and the end-to-end check (how to start and test the real app, or a verify skill/command). The [project profile example](../project-profile.example.md) has defaults.
3. **Install & sign in to wanted CLIs before starting:** If a **wanted** CLI is missing, link its official install page (see [CLI installation and login](#cli-installation-and-login)) and ask the operator to install it. Do not install CLIs yourself. If one is not signed in, pause and ask the operator to sign in from their terminal (`claude` -> `/login`, `codex login`, or `agy auth login` / `agy`; never paste API keys or tokens into chat), then check again.
4. **Create `.orchestration/` & proceed:** For the accounts the operator confirmed, run `logins.py --workspace . --add`, with `--skip codex:work` for each one to leave out. It writes the account lists. Write `.orchestration/project-profile.md` authorizing only the verified, signed-in, approved lanes in its `<!-- orchestration-lanes:v1 -->` JSON block — with the exact live model IDs from step 1, so no lane fails with "model not found" — point `Task backlog` to the repo's existing task tracker if one exists (else `todo.py add` creates the default), initialize `.orchestration/provider-state.json` (`status: "up"`, `observed_at: null` until live usage is checked), suggest adding `.orchestration/provider-state.json`, `.orchestration/manager-lock.json`, `.orchestration/update-check.json`, `.orchestration/session-stamp.json`, `.orchestration/pool-limits.json`, `.orchestration/.todo.lock`, `.orchestration/todo-start.json`, `.orchestration/autonomous-*.md`, `.orchestration/manager-claims/`, and `.orchestration/pending-backups/` to `.gitignore` (machine-local; the checkpoint, ledger and backlog stay committed), note that skill overrides for this repo go in `.orchestration/skill-local/<skill>.md` (updates keep them), say once that the `uos-panel` skill, or `uos` in a terminal, shows quota and work live, and offer to open it, and go on with the operator's task, or report ready and wait.

<!-- block: cli opus fable sol astra -->
## CLI lanes

<!-- block: swarm neon -->
## CLI lanes & Antigravity Swarm

**Native Swarm (Gemini workers in Antigravity).** Use `swarm{action:"title"}`
once per batch, `swarm{action:"add", name:..., model:"gemini-4-hydrogen-high"|"gemini-4-neon-high"|"gemini-4-neon-medium", workspace:"inherit"|"share"|"branch", brief:...}`
to assign work, `read_board` / `swarm_wait` to collect results, and `swarm{action:"kill"}`
to close finished workers before posting an `@`-free `[done]` closeout. Do not
spawn writers with `inherit` when modifying overlapping files.

Antigravity has no Claude Code `Agent` tool. Built-in `claude-opus-5-6-*` and
`claude-sonnet-5-6-*` models are reserved for configured short jobs. Pin `model` on each add.
Use `workspace:"inherit"` for readers, separate paths or `"share"`/`"branch"`
for writers. With `swarm_monitor` attach `monitor` without a model.
Use `post_message` for the final `[done]`.

<!-- block: login -->
### CLI installation and login

Before authorizing worker pools on a fresh setup, check which CLIs are installed and signed in, ask the operator which pools they want to enable, link the vendor's install page for any wanted CLI that is missing so the operator can install it, and pause for interactive sign-in in the operator's terminal before re-verifying auth:

- **Claude Code (`claude`)**
  - Detect & check auth: `command -v claude` and `CI=true claude auth status --text`
  - Install (operator): [Claude Code setup](https://code.claude.com/docs/en/setup)
  - Sign in (user terminal): run `claude` then `/login` (or `claude auth login`)
- **Codex (`codex`)**
  - Detect & check auth: `command -v codex` and `codex login status`
  - Install (operator): [Codex CLI](https://github.com/openai/codex#readme)
  - Sign in (user terminal): `codex login` (or `codex login --device-auth` over SSH)
- **Antigravity (`agy`)**
  - Detect & check CLI: `command -v agy` and `agy --help` (plus active Antigravity session)
  - Install (operator): [Antigravity CLI](https://antigravity.google/docs/install/?tab=cli)
  - Sign in (user terminal): `agy auth login` or launch `agy` (`agy auth login --no-browser` over SSH)

Never ask the operator to paste API keys, OAuth tokens, or passwords into chat. Only authorize verified, signed-in, operator-approved lanes in `.orchestration/project-profile.md`.

### Claude Code subscription preflight

A headless Claude lane is available only after you verify that the worker will
use the intended active Claude subscription. Run
`CI=true claude auth status --text` in the worker’s directory with the same
executable, environment, and settings profile. Check the effective provider,
account, and sign-in method. Use the client's `/status` in that environment if
you need more detail. See [Claude Code authentication precedence](https://code.claude.com/docs/en/authentication#authentication-precedence).

Removing `ANTHROPIC_API_KEY` alone cannot establish subscription billing.
Bearer tokens (`ANTHROPIC_AUTH_TOKEN`), `apiKeyHelper`, custom endpoints
(`ANTHROPIC_BASE_URL`), and managed gateway or cloud settings can change the
effective provider or credentials. Keep credential values out of briefs and
reports. If you cannot confirm the subscription, leave this lane unavailable
and use an authorized fallback. Follow the operator’s managed settings and
billing policy. Keep workers non-interactive and retain normal permissions.
Claude CLI aliases such as `opus`, `sonnet` and `haiku` must resolve to the
model approved in the profile. Never use `--dangerously-skip-permissions`.

Headless invocation examples after the preflight. Use the exact model and
effort accepted by the worker’s configured Claude client.

- Read-only review (`Opus` `high`):
  `CI=true claude -p --model opus --effort high --tools Read,Glob,Grep --permission-mode dontAsk --no-session-persistence "<prompt>" < /dev/null`
- Scoped execution (`Opus` `medium`):
  `CI=true claude -p --model opus --effort medium --permission-mode acceptEdits --no-session-persistence "<prompt>" < /dev/null`

### Codex and other runners

<!-- block: claude opus fable -->
**Codex (GPT).** GPT lanes run through `codex exec` with explicit model, effort, and sandbox settings. Execution lanes run on
`-m gpt-6.2-sol` (this policy's default); pass `-m gpt-6.3-astra` for second
opinions, `-m gpt-6.1-terra` for cleanup qualification/batches and `-m gpt-6-luna`
for large cleanup jobs. Sol defaults to `high`. Use `xhigh` for higher-requirement, reasoning-
or science-heavy sensitive work and escalation. Check the selected model and client's requirements in the [Codex model guide](https://learn.chatgpt.com/docs/models).

**Gemini.** Use the Gemini runner configured in the project profile (such as
Gemini CLI headless `gemini -m <model> -p "<prompt>" --output-format json` on
the subscription account, reading the `response` field, or headless
Antigravity `agy -p "<brief>" --model "<id>"`). Use `gemini-4-hydrogen` at
`high` effort for media, wide reading and search (with `gemini-4-neon` `high`
permitted as a video/audio backup only), and `gemini-4-neon` (`high` review /
`medium` second eye) with model and effort pinned.

**DeepSeek.** There is no first-party agent CLI. Use an OpenAI-compatible
client pointed at `https://api.deepseek.com`, or an Anthropic-compatible
harness pointed at `https://api.deepseek.com/anthropic`, with model
`deepseek-flash` (catalog ID `deepseek-v4.1-flash-1214`). Ramp concurrency
rather than opening at full width.

<!-- block: codex sol astra neon -->
**Codex (GPT).** GPT delegates run through `codex exec`:
`codex exec --skip-git-repo-check -m <model> -c model_reasoning_effort=<medium|high|xhigh> -s <read-only|workspace-write> -o <report_file> "<prompt>" < /dev/null`
Execution lanes run on `-m gpt-6.2-sol` (`high` default, `xhigh` for higher
requirements, reasoning-/science-heavy sensitive work and escalation); pass
<!-- block: astra neon -->
`-m gpt-6.3-astra` (`medium`) for peer questions and Google-authored reviews,
<!-- block: bulk sol astra neon -->
`-m gpt-6.1-terra` (`medium`) for cleanup qualification/batches and `-m gpt-6-luna`
(`high`) for large cleanup jobs. Check the selected model and client's requirements in the [Codex model guide](https://learn.chatgpt.com/docs/models).

<!-- block: gemini sol astra -->
**Gemini.** Use the Gemini runner configured in the project profile, such
as headless Antigravity (`agy -p "<brief>" --model "<id>"`). Pin the
model and effort using the runner's supported options. Give Hydrogen
bounded briefs and limit review permissions to the checks required.

<!-- block: headless neon -->
Use the project's approved sandbox for the task.

**Gemini via headless CLI.** Use the configured runner when a task needs
its own workspace, narrowly scoped tool permissions, or CLI logging. In
Antigravity, verify headless support with `agy --help` before using
`agy -p "<brief>" --model "<id>"`. Pin the model and effort for the lane.

<!-- block: api sol astra neon -->
**DeepSeek.** Use an OpenAI- or Anthropic-compatible client with the model
`deepseek-flash` and the endpoint authorized in your project profile. Set
`max_tokens >= 2048` and ramp concurrency gradually. Use publishable material
only.

<!-- block: aliases fable -->
Set `model:` on every Agent, Workflow `agent()` and `meta.phases` entry.
For a scoped second eye use the configured runner, for example
`--model gemini-4-neon-medium`. Use `codex exec -m gpt-6.3-astra` for advice.

<!-- block: workers fable sol astra neon -->
Use the live IDs approved in the profile. Claude aliases include `opus`
(`claude-opus-5-6`), `sonnet` (`claude-sonnet-5-6`) and `haiku` (`claude-haiku-5-5`).
DeepSeek V4.1 Flash is `deepseek-flash` (`deepseek-v4.1-flash-1214`).
Use its highest reasoning setting for large or long-prompt batches,
Haiku or Luna overflow and low-stakes checks only. There is no V4.1 Pro here. Do not route
to the older, lower-ranked `deepseek-v4-pro` (`deepseek-v4-pro-0813`).

Run CLI workers, including background jobs, non-interactively (`CI=true` and `< /dev/null`).
Allow 5–10 minutes for small or medium units and 15 for heavy review or
complex work. Follow [timeout recovery](quota-and-failover.md#2-act-on-the-class)
if a worker hangs.

<!-- block: fleet -->
When assigning fleet lanes, stamp the model, effort and concurrency per lane
in the spec so the launch is mechanical and no routing decision happens at
spawn time. Confirm each recipe once against the installed CLI version before
a fleet depends on it.

## Model notes

The [bundled model measurements](../../uos-benchmarks/references/model-measurements.md) contain the benchmark scores, task profiles, averages, and observed or estimated task times. Read `.orchestration/model-measurements.md` in the current workspace first if it exists. The bundled archive is the historical basis for these defaults.

Run `/uos-benchmarks` in Claude Code or Antigravity, or `$uos-benchmarks` in Codex, to refresh the workspace data. Install the [refresh skill](../../uos-benchmarks/) alongside this preset. A refresh changes the measurement evidence available to routing; the project profile still governs authorization, pool access and model IDs. Use each model's exact measured variant and effort, and compare results only on matching task profiles and compatible source cohorts. Missing measurements remain unknown.

For multiple Codex homes, follow the [select, refresh, resolve and pinned-run commands](../../uos-benchmarks/references/quota-routing.md#route-a-named-codex-account). Use the approved deployment pool as `--candidate-pool` when a model and effort have several matches. Model family comes from the model identity or the profile’s `family` field.

To rank lanes, run `resolve_lanes.py` from the installed updater skill with
`--workspace . --role` and the relevant task role. Its default authorization
source is the JSON block in [the project's profile](../project-profile.example.md#machine-readable-worker-authorization).
Pass `--profile PATH` to inspect another profile. Without an authorization
block the output is advisory and has no recommended lane. `--providers`
narrows the pool list, and `--cohort ID` selects a compatible live benchmark
cohort when multiple live cohorts exist. Add `--author-family` for review and
`--restricted-data` when the unit touches restricted data. The project still
controls what each worker can access and which tools it can use.

For pre-dispatch overflow protection, `--candidate` gating, and automatic plan calibration, pass
`--unit-size <xs|s|m|l|xl>` and `--unit <id>` (plus `--candidate MODEL:EFFORT` when routing picked a specific lane, and optional `--safety-margin <1.0..3.0>`) before
dispatching each unit. Record worker exit, refresh quota, then record burn:

```sh
# 0a. Refresh the default Codex reading while keeping the log measurement time
python3 -I <skills>/uos-benchmarks/scripts/read_quota.py --write

# 0b. Record a manual reading for Claude (/usage) or any other non-Codex pool
python3 -I <skills>/uos-benchmarks/scripts/read_quota.py \
  --source manual --provider claude --five-hour 34 --weekly 40 --write

# 1. Pre-dispatch gate with projected overflow guard (90% move / 95% stop),
#    optional --candidate MODEL:EFFORT check, and pending baseline snapshot (--unit)
python3 -I <skills>/uos-benchmarks/scripts/resolve_lanes.py \
  --workspace . --role coding --unit-size l --unit u1 --candidate claude-opus-5-6:medium \
  --state .orchestration/provider-state.json

# 2. Mark worker exit, then refresh usage
python3 -I <skills>/uos-benchmarks/scripts/resolve_lanes.py \
  --workspace . --state .orchestration/provider-state.json --finish-unit u1

# 3. Record burn from _pending and the refreshed quota
python3 -I <skills>/uos-benchmarks/scripts/resolve_lanes.py \
  --workspace . --state .orchestration/provider-state.json --record-burn --unit u1
```

`read_quota.py` reads Codex `rate_limits` events under `~/.codex/sessions/` by default. Use `--codex-home` for another home. ChatGPT web usage shares the weekly pool and is absent from the session log. A verified matching `account_id` outranks newer unlabelled readings. Conflicting explicit account evidence in scanned logs rules out unlabelled fallback. Legacy single-account homes with only unlabelled logs are supported. The reader updates an existing `provider-state.json` and supports `--source manual --provider <pool> --five-hour PCT --weekly PCT [--five-hour-resets ISO] [--weekly-resets ISO] [--note TEXT] --write` for Claude and other pools. Task-type routing picks the lane and `--candidate MODEL:EFFORT` gates it without changing the ranking. Markdown and JSON both report `dispatch_ok: true|false`. Dispatch requires `true`.

With `--source all --write`, a rejected write sets that source's `ok: false` and `write_ok: false`, reports `error` and `error_kind`, and makes the sweep exit `1`. Partial read unavailability exits `0` when all readable sources write cleanly. A first explicit Codex account binding saves its reading and marks existing open units `account_unverified: true`. Those units release reservations through burn recording and are excluded from calibration.

`codex_pool.py run` matches an active unstarted pending unit under the home lock, with optional `--unit <id>` and `--unit-size <size>`. It applies the resolver's rules to the home, shared `codex` and model quota, including outages, cooldowns, newer stored readings and other units' reservations, and counts the launching unit once. Reaching a threshold disqualifies the seat. Exit `5` means no seat qualifies. Standalone runs without a matching unit or size still count other units' reservations. The launcher records a matched unit's `finished_at` on worker exit before refreshing quota.

A successful gate with `--unit-size` and a unique `--unit <id>` stores the pre-dispatch baseline and reservations in `_pending`. Use `--finish-unit <id>` at worker exit or pass `--finished-at <ISO-8601>` on the first burn call. Without a supplied or saved completion time, the first burn call stores its time and returns `finished_at` even while readings are pending. An unchanged older primary counter leaves its remaining reservation open in that case, including minor reset-time drift before the real reset. After refreshing quota, use `--record-burn --unit <id> --format json` to check `window_status`, `pending_windows` and `pending_scopes`. When `pending_cleared: false`, refresh and retry with the same ID and saved completion time. Confirmed windows preserve their overlap endpoint and completed weight on active peers. Cancelling the last such peer with `--cancel-unit <id> [--unstarted]` finalizes one deferred pool-only sample for an eligible group. Reset and unverified groups are excluded.

Malformed `session_log` `source_time` or nested `_pending` timestamps block routing in `resolve_lanes.py`. Legacy missing or `None` timestamps are accepted. `session_audit.py --require-ready` reports `invalid` and exits `1`. See the [quota routing reference](../../uos-benchmarks/references/quota-routing.md) for the affected fields and the [reservation and calibration procedure](quota-and-failover.md#approaching-a-limit-load-balancing) for the dispatch workflow. Do not dispatch to any lane flagged
`projected-overflow` (`projected >= 95%`); route to a healthy equivalent
fallback or split the unit into smaller pieces.

## Worker CLI field rules & multi-pool helpers

- **Disable unnecessary MCP on workers:** Pass `codex exec -c mcp_servers={}` and `claude -p --strict-mcp-config --mcp-config '{"mcpServers":{}}'` so workers skip unused MCP startup overhead and tool-schema bloat. In `claude -p`, `--tools` restricts which built-in tools are available, whereas `--allowedTools` auto-approves specific tools without hiding the rest.
- **Codex CLI 0.153+ & fleet notes:** `--approve-for-me` is mutually exclusive with `-s`/`--sandbox` (`--full-auto` removed); separate `-i <image>` from the prompt with `-- "<prompt>"`; stagger parallel spawns by 2–5 s; use separate `git worktree` checkouts + cherry-pick when parallel lanes touch adjacent areas; benchmark `service_tier=fast` on your plan before enabling it fleet-wide; for multi-seat `CODEX_HOME` setups, use `python3 -I -B <skills>/uos-benchmarks/scripts/codex_pool.py status|select|probe|run` (configured via `.orchestration/codex-pool.json`).
- **Antigravity (`agy`) headless runner hygiene:** Invoke with `agy -p "<prompt>" --model <id> --mode accept-edits --output-format json --settings '{"permissions":{"allow":[...]}}' --add-dir <WORKSPACE>`; keep worker shell commands single-statement (no `;`, `&&`, `|`, or `>`); inspect `denied_actions` in JSON output **and** `git status` diffs (not just exit code); and stage any git-ignored read inputs outside `.claude/` before invoking `agy`.
- **Compact gate & live multi-pool quota reader:** Pass `--compact` to `resolve_lanes.py` for a `<= 12`-line dispatch decision summary (`<= 10` lines on `--record-burn`), and run `python3 -I -B <skills>/uos-benchmarks/scripts/read_quota.py --source all --write` when all three readers (Codex session log + Claude OAuth/CodexBar + Antigravity local RPC) are authorized; for restricted projects, refresh only authorized pools with `--source codex|claude|antigravity|manual --write`.

## Routing ledger

Append one line per delegation to `.orchestration/orchestration-ledger.md`: date, task type,
lane, effort, attempts, verification result, escalation if any, `scope_drift` (`yes|no`), and `first_pass_ok` (`yes|no`). When the same
task type fails on a lane three times, or passes cleanly on a lighter lane
three times, propose a change to the routing table to the operator.
Optionally, to qualify `gpt-6.2-sol` for standard code debugging in your
project, record three distinct standard debugging jobs on `gpt-6.2-sol` (`high`
by default, `xhigh` only under hard rule 4), log verification and escalation
for each, and use the ledger evidence to propose a routing update.
