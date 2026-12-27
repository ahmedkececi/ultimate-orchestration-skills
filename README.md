# <img src=".claude-plugin/icon.png" width="36" height="36" align="absmiddle" alt="Ultimate Orchestration Skills logo" /> Ultimate Orchestration Skills

[![CI](https://github.com/ahmedkececi/ultimate-orchestration-skills/actions/workflows/ci.yml/badge.svg)](https://github.com/ahmedkececi/ultimate-orchestration-skills/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)
[![Clients](https://img.shields.io/badge/Clients-Claude%20Code%20%7C%20Codex%20%7C%20Antigravity-6366f1)](#choose-a-coordinator)
[![Python 3.9+](https://img.shields.io/badge/Python-3.9%2B-3776ab)](#refresh-model-data-on-demand)
[![GitHub Stars](https://img.shields.io/github/stars/ahmedkececi/ultimate-orchestration-skills?style=social)](https://github.com/ahmedkececi/ultimate-orchestration-skills)

[English](#english) · [Türkçe](#türkçe) · [Interactive simulator](https://ahmedkececi.github.io/ultimate-orchestration-skills/) · [Offline demo](examples/first-run.md) · [Hooks & `/goal` guide](examples/autonomous-and-hooks.md) · [Security](SECURITY.md) · [Contributing](CONTRIBUTING.md) · [Changelog](CHANGELOG.md)

![Ultimate Orchestration Skills terminal demo](assets/demo.gif)

## English

**Keep your agents working when a model hits its quota.** Add capability-based routing, quota balancing, independent review and restartable handoffs to Claude Code, Codex or Antigravity. The presets guide your coordinator using the model runners and permissions you configure.

- **Right model for each unit:** Routes every task to the most capable and efficient model across four separate benchmark profiles (coding, reasoning, factual accuracy, knowledge/PDF work) using ±3-point equivalence, latency, input type and permissions.
- **Subscription quota balancing & handoffs:** Balances rolling 5-hour and weekly windows across Claude, ChatGPT/Codex, Gemini/Antigravity and optional DeepSeek API, resuming from `.orchestration/` checkpoints when a window closes.
- **Independent cross-family review:** Verifies deliverables with a fresh reviewer from another model family — without exposing the author's reasoning — and adds an extra verification step whenever a fallback drops a tier.

**What this is & prerequisites:** These are portable Markdown Agent Skills plus zero-dependency Python 3.9+ helper scripts for benchmark tracking and orchestration hygiene — not an MCP server, proxy, or background daemon. They ship with native support for Claude Code, Codex CLI, and Antigravity, and the portable Markdown skills also work with other Agent Skills clients (Cursor, Windsurf, OpenCode, OMP). You can start with 1–2 authorized model pools and add more subscriptions or APIs later; record your authorized lanes in `.orchestration/project-profile.md`, and any unconfigured lane is skipped in favor of your authorized pools.

[Interactive simulator](https://ahmedkececi.github.io/ultimate-orchestration-skills/) · [Try the offline benchmark preview](examples/first-run.md#preview-model-data-offline) · [Resolve lanes offline](examples/first-run.md#resolve-lanes-deterministically-offline) · [See a quota handoff](examples/first-run.md#follow-a-quota-handoff) · [Security](SECURITY.md)

### Quick install

Pick the fastest option for your client — each installs the recommended coordinator preset(s) plus the live benchmark updater:

**1. Claude Code native plugin (1 step, zero Node.js):**

```text
/plugin install ultimate-orchestration-skills --marketplace ahmedkececi/ultimate-orchestration-skills
```

**2. One-line shell installer (no Node.js — Codex, Claude Code, Antigravity):**

```sh
curl -fsSL https://raw.githubusercontent.com/ahmedkececi/ultimate-orchestration-skills/main/install.sh | sh -s -- --client codex
# or: --client claude | --client antigravity | --preset sol --with-provider
```

The installer stages and applies changes as a transaction. It keeps existing skills in `skill-backups/by-target/<destination-name>/<backup-group>/<skill>/` beside the destination, outside the skills directory. `--dry-run` previews changes. `--rollback [skill]` restores the latest backup for the selected destination and saves the current copy first. Use `--dir <path>` or its alias `--target <path>` to select the destination.

**3. Skills CLI (`npx skills add`):**

```sh
# Codex
npx skills add ahmedkececi/ultimate-orchestration-skills --agent codex --copy \
  --skill uos-sol --skill uos-astra --skill uos-overnight \
  --skill uos-memory --skill uos-benchmarks --skill uos-update --skill uos-protect --skill uos-close

# Claude Code
npx skills add ahmedkececi/ultimate-orchestration-skills --agent claude-code --copy \
  --skill uos-opus --skill uos-fable --skill uos-overnight \
  --skill uos-memory --skill uos-benchmarks --skill uos-update --skill uos-protect --skill uos-close
```

To install a single coordinator with `npx skills add`, omit the other coordinator's `--skill` flag; add the optional provider onboarding skill with `--skill uos-add-provider` (or `--with-provider` in `install.sh`). Each coordinator preset uses progressive disclosure (`SKILL.md` plus on-demand `references/` files to save context tokens), so keep the full folder including `references/` if copying manually.

#### Updating installed skills

- **In chat (recommended):** Run `/uos-update` in Claude Code or Antigravity, or `$uos-update` in Codex. It detects your installed skill folders (or Claude Code plugin), previews what changed and which folders will be backed up to `skill-backups/` (`--dry-run`), asks for your approval, updates without touching `.orchestration/`, and verifies the helper scripts. *(Distinct from `uos-benchmarks`, which refreshes model benchmarks.)*
- **Automatic throttled update check:** `SessionStart` and `session_audit.py` run `check_updates.py` at most once every 24 hours (cached in `.orchestration/update-check.json`, fail-silent offline; override with `ORCHESTRATION_UPDATE_INTERVAL_HOURS` or disable with `ORCHESTRATION_NO_UPDATE_CHECK=1`). The automatic check starts once the workspace has an `.orchestration/` folder. In normal sessions it notifies you and asks whether to update; in autonomous mode it **never** auto-updates and instead defers the decision to your **Morning Queue** / morning briefing.
- **Claude Code native plugin:** Run `/plugin marketplace update ahmedkececi/ultimate-orchestration-skills` then `/plugin update ultimate-orchestration-skills`.
- **Shell / CLI:** Re-run your `install.sh` or `npx skills add` command (existing skill folders are backed up automatically and `.orchestration/` stays untouched). To revert an update without deleting anything, run `curl -fsSL https://raw.githubusercontent.com/ahmedkececi/ultimate-orchestration-skills/main/install.sh | sh -s -- --rollback --dir <skills-dir>` (or `sh install.sh --rollback --dir <skills-dir>` from a clone of this repository).
- **Update-safe local overrides:** Keep project-specific skill customizations in `.orchestration/skill-local/<skill>.md` so they survive upstream updates untouched (`session_audit.py` detects and reports active overrides automatically).

[Skills CLI options](https://github.com/vercel-labs/skills#usage) · [Inspect `install.sh`](install.sh)

### How it works

```mermaid
flowchart LR
    C["Coordinator\n(Opus / Sol / Astra / Neon / Mythos/Fable)"] --> R{"Route by task,\npermissions & quota"}
    R -->|"Capacity available"| W["Authorized Worker"]
    R -->|"Quota window closes"| H["Write Checkpoint\n(.orchestration/)"]
    H --> C2["New Coordinator\nresumes from artifact"]
    W --> REV["Independent Reviewer\n(other model family)"]
    REV -->|"Passes checks"| OK["Accept & Merge"]
    REV -->|"Finds issues"| R
```

### Concrete impact

| Metric | Impact | Basis |
| --- | --- | --- |
| **Upfront skill text load** | **85.5–86.5% fewer bytes** loaded at the start | *Measured* — file bytes deferred to on-demand `references/` vs total `SKILL.md` + `references/` bytes across the 5 coordinator presets |
| **Primary flagship quota runway** | **~2.2× – 3.5× longer** before hitting a cap | *Modeled* for 2–3 active pools + offloading non-flagship units |
| **Flagship model token consumption** | **~40–65% fewer flagship tokens** | *Modeled* — offloading routine coding, PDF/media reading, and bulk cleanup to specialized/lighter lanes + compact 4-line delegation return + 2-round `BLOCKER` circuit breaker |
| **Total session token overhead** | **~25–45% fewer tokens overall** | *Modeled* — eliminating redundant wide reads in the main loop and long retry loops |

*Methodology note:* Upfront skill text reduction is measured in UTF-8 file bytes (not tokens) directly from `SKILL.md` and `references/*.md` across this repository's five coordinator presets (checked in `tests/test_matrix.py`). Quota runway and token ranges are modeled estimates for typical 2–3 pool workflows and vary by task mix, active subscriptions, and effort levels. Try the [interactive simulator](https://ahmedkececi.github.io/ultimate-orchestration-skills/) to calculate custom estimates for your own stack.

### What makes it different

| Design choice | Why it matters |
| --- | --- |
| Route by the task and the quota pool | A fast implementation model, a reviewer who can check a PDF, and the worker with capacity left may be three different choices. The presets account for difficulty, input type, read/write permissions and available allowance. |
| Compare the profiles that matter | Coding, reasoning, factual accuracy and knowledge work are separate signals. Pick a replacement on the evidence that matters for this unit and compare task times only where they were measured on the same basis. |
| Make reviews independent | Give a fresh reviewer from another model family the artifact and acceptance checks. The coordinator sees both the result and its limits before accepting it. |
| Resume from artifacts | The handoff records ownership, accepted decisions, remaining units and the next check. A new coordinator can pick up from the checkpoint when a quota window closes. |
| Refresh without waiting for a release | The updater verifies model releases and measurements from their sources and refreshes the current workspace. The next routing decision can use that data immediately. |
| Deterministic routing & safety guardrails | Rank authorized models offline with `resolve_lanes.py` from live measurements and quota state, while enforcing `BLOCKER`/`NIT` review circuit breakers (max 2 rounds), hung-lane timeout and compaction recovery, test integrity, and an external action gate (`git push`/publish forbidden for workers). |
| Self-calibrating pre-dispatch quota guard | Checks live usage right before dispatching each unit and right after it finishes, projects consumption with `resolve_lanes.py --unit-size <xs\|s\|m\|l\|xl>` (`current + reserved + est_burn × safety_margin`), blocks `projected-overflow` units (e.g. an ~11% `l` task at 89% five-hour) before they hit a cap mid-work, and adapts automatically to your exact plan (Pro / Plus / Max / Team) via EWMA (`--record-burn`). |

#### Updating to v3 from an older version

Run the update command you already have, `/update-ultimate-orchestration-skills`. It moves the install to the new names and keeps old hook paths working, whether you installed with `install.sh` or `npx skills`. From then on the command is `/uos-update`. The coordinator's session check looks for a new release at most once a day and suggests it.

Do not use `npx skills update` for this step: it finds skills by folder name and cannot follow a rename. If you never installed the update skill, remove the old names with `npx skills remove` and run the `npx skills add` command above.

#### v3.0.0 highlights

- **Short names:** every command starts with `uos-`, such as `/uos-opus`, `/uos-benchmarks` and `/uos-update`. Updating moves an existing install over and keeps old hook paths working. The [changelog](CHANGELOG.md) lists all old and new names.
- **Save or close a pool:** `/uos-protect claude` keeps a subscription for work only it can do, and `/uos-close claude` stops all delegated work to it. The coordinator's own session is never affected.
- **Lanes chosen by score:** Opus and Fable coordinators send execution to the best measured lane. The bundled scores are current [Artificial Analysis](https://artificialanalysis.ai/leaderboards/models) results from one test edition.
- **Results from your own project count:** `outcomes.py` records accepted and rejected first deliveries, and a lane that keeps failing ranks last. The resolver says how strong its evidence is.
- **Shared lane list:** a project profile can extend the bundled list, so an update brings new models for the pools you authorize.

#### v2.1.0 highlights

- **Measured scores for the newest models:** Claude Opus 5.6, Sonnet 5.6 and GPT-6.3 Astra are ranked on their own Reasoning and Accuracy results. Coding and Knowledge work are still carried over from the previous models, and `proxy-score` marks every lane ranked that way.
- **Safer Codex launches:** `codex_pool.py run --unit <id>` checks the account, its quota and other open reservations under one lock, records when the worker starts and finishes, and refuses to start when any of them cannot be confirmed.
- **Stricter overnight check:** `session_audit.py --autonomous` fails when no authorized lane could take work now.
- **Approvals on record:** a parked or locked target reopens only after `reject_tracker.py approve`. A date typed in a brief no longer counts.
- **Private manager token:** `manager_lock.py claim` keeps the token in an owner-only file and prints its path.

Some of these change existing behaviour. See the entries marked **Behaviour change** in the [changelog](CHANGELOG.md).

#### v2.0.0 highlights

- **Live multi-pool quota reader (`read_quota.py --source all`):** Reads live Codex session logs (`--codex-account`), Claude OAuth usage (`api.anthropic.com`, `NoRedirect`, tokens never logged) with `--claude-observation` / `~/.claude.json` / CodexBar cache fallbacks, and Antigravity local loopback RPC (`127.0.0.1`, PII/CSRF stripped) in one command alongside `--source manual`.
- **Compact routing gate & multi-seat Codex pool (`resolve_lanes.py --compact`, `codex_pool.py`)**. `--compact` outputs dispatch summaries in up to 12 lines. `codex_pool.py` manages multiple `CODEX_HOME` accounts (`status` / `select` / `probe` / `run`) with cross-platform PID locking and `business` > `personal` priority.
- **Zero-token hygiene & commit guards (`brief_lint.py`, `json_query.py`, `records_commit_guard.py`):** Lints worker briefs before dispatch (`STATUS`/`RESULT`/`EVIDENCE`/`NOT DONE`, `PARKED`/`LOCKED` checks, `> 8 KB` bloat, `agy` traps), queries large JSON files with UTF-8 byte caps, and limits records-only commits per session via an optional Git pre-commit hook.
- **Approval-only memory & rule maintenance ([`/uos-memory`](skills/uos-memory/SKILL.md)):** Runs offline secret-redacted transcript extraction (`extract_transcripts.py`) and proposes up to 20 rule, stale-fact, and open-work updates — zero auto-edits, strict untrusted-data framing.
- **Save one subscription ([`/uos-protect`](skills/uos-protect/SKILL.md)):** `/uos-protect claude`, `/uos-protect chatgpt` or `/uos-protect gemini` moves work to the other pools until `/uos-protect off`. [`/uos-close`](skills/uos-close/SKILL.md) stops all delegated work to a pool without touching the coordinator's own session. The coordinator suggests them at 80% and 90%.
- **Update-safe local overrides & instant rollback (`.orchestration/skill-local/<skill>.md`, `install.sh --rollback`):** Keeps repo-local skill customizations safe across upgrades and restores any backed-up skill folder non-destructively from `skill-backups/`.

### Why this instead of a framework or proxy?

| Approach | Built for | Trade-off compared to Ultimate Orchestration Skills |
| --- | --- | --- |
| **Agent frameworks** (`LangGraph`, `CrewAI`) | Building custom multi-agent backend apps | Requires SDKs, orchestration code, state storage and API keys instead of working inside your existing Claude Code, Codex or Antigravity CLI sessions. |
| **Local AI gateways / proxies** (`OmniRoute`, `LiteLLM`) | Unifying API keys and OAuth tokens behind a local proxy with HTTP load balancing and `429` failover | Runs a local daemon, redirects CLI traffic through a proxy/token store, and swaps raw HTTP requests reactively on `429` — without preserving each native CLI's tools, proactive subscription thresholds, benchmark-profile routing, cross-family review, or client-to-client checkpoint handoffs. |
| **Hosted API routers** (`OpenRouter`) | Pay-per-token cloud API routing | Optimizes token price on metered API calls rather than rolling 5-hour/weekly subscription allowances, native CLI agents, or cross-family verification. |
| **Single-client subagents** (default `Claude Code` / `Codex`) | Parallel work within one provider pool | Shares one quota pool and usually reviews with the same model family; stalls when that pool hits its cap. |
| **Ultimate Orchestration Skills** | Daily engineering across existing subscriptions | Zero infrastructure, zero proxy, native CLI sessions only; routes each task unit by benchmark profile and proactive quota headroom, verifies cross-family, hands off across clients via files, and refreshes benchmarks live. |

> **How it stands out from open-source local proxies like OmniRoute:**
> - **Zero daemon, zero proxy, zero token vault:** Never runs a local server or SQLite token store and never intercepts CLI OAuth traffic. `claude`, `codex`, and `agy` stay on their official native sign-ins and tool sandboxes.
> - **Task-level orchestration, not HTTP request swapping:** Splits work into owned units with writable-path boundaries and routes each unit across 4 separate benchmark profiles (coding, reasoning, factual accuracy, knowledge/PDF) — instead of blindly rerouting a mid-session HTTP call after a `429`.
> - **Self-calibrating pre-dispatch quota guard & clean client handoffs:** Uses unified **90% move / 95% stop** thresholds for both 5-hour and weekly windows, checks live quota pre-dispatch and post-unit, projects unit burn via `resolve_lanes.py --unit-size` to block `projected-overflow` units (like an ~11% `l` task at 89% 5-hour) *before* they stall mid-work, auto-calibrates per-plan burn via EWMA (`--record-burn`), and transfers full manager ownership to another client via `.orchestration/orchestration-checkpoint.md` when a window closes.
> - **Independent cross-family review & safety guardrails:** Verifies deliverables with a fresh reviewer from another model family, enforces a 2-round `BLOCKER`/`NIT` circuit breaker and test-integrity checks, blocks workers from external actions (`git push`/publish), and ranks lanes deterministically offline with `resolve_lanes.py` plus live benchmark updates.

### Choose a coordinator

| Preset | Command | Client & Model | When to pick | Project location |
| --- | --- | --- | --- | --- |
| [Astra](skills/uos-astra/) | `$uos-astra` | Codex (`gpt-6.3-astra`, medium) | Maximum Codex coordinator reasoning when ChatGPT/Codex allowance is plentiful | `.agents/skills/` |
| [Sol](skills/uos-sol/) | `$uos-sol` | Codex (`gpt-6.2-sol`, xhigh) | Quota-efficient Codex coordinator | `.agents/skills/` |
| [Neon](skills/uos-neon/) | `/uos-neon` | Antigravity (`gemini-4-neon`, high / Orchestrator) | Antigravity main loop with Native Swarm, PDF/media intake and balanced Codex + Claude workers | `.agents/skills/` |
| [Mythos/Fable](skills/uos-fable/) | `/uos-fable` | Claude Code (`Mythos` or `Fable`) | Frontier Claude coordinator with scarce allowance; offloads routine execution to Codex and Sonnet | `.claude/skills/` |
| [Opus](skills/uos-opus/) | `/uos-opus` | Claude Code (`Claude Opus 5.6`, high/xhigh) | Everyday Claude Code coordinator, or failover when Mythos/Fable allowance is spent | `.claude/skills/` |

1. Install the chosen coordinator folder and the [update skill folder](skills/uos-benchmarks/) into the **Project location** above (via `/plugin install`, `install.sh`, or `npx skills add`). Keep all skill folder names unchanged.
2. Start a chat in your project root using the **Command** column above (`/<folder-name>` in Claude Code or Antigravity, `$<folder-name>` in Codex). On a fresh repository where `.orchestration/` does not exist yet, the coordinator automatically checks which worker CLIs (`claude`, `codex`, `agy`) are installed and signed in, asks which pools you want to enable, links the official install page and guides sign-in for any missing or signed-out CLI you want to use, and then creates `.orchestration/project-profile.md` (with its `<!-- orchestration-lanes:v1 -->` block) and `.orchestration/provider-state.json` before starting your task. *(If you prefer manual setup first, copy `project-profile.example.md` from your coordinator folder to `.orchestration/project-profile.md` and reference it from `CLAUDE.md` or `AGENTS.md`.)*

#### What to type in chat

The shell installer prints a starter command for an installed coordinator, or usage help for a helper-only installation. If you supply both `--skills` and `--client`, it reports that `--skills` overrides the client’s skill selection. For the default presets, open chat in your project folder and paste the setup prompt for your client.

```text
# Claude Code — first-run setup & CLI readiness
/uos-opus Check my installed CLIs (claude, codex, agy) and sign-in status, guide me through installing or signing in to the ones I want to use, set up .orchestration/ if missing, and wait for me to give you a task to delegate.

# Codex — first-run setup & CLI readiness
$uos-sol Check my installed CLIs (claude, codex, agy) and sign-in status, guide me through installing or signing in to the ones I want to use, set up .orchestration/ if missing, and wait for me to give you a task to delegate.

# Antigravity — first-run setup & CLI readiness
/uos-neon Check my installed CLIs (claude, codex, agy) and sign-in status, guide me through installing or signing in to the ones I want to use, set up .orchestration/ if missing, and wait for me to give you a task to delegate.

# Any client — resume after a quota handoff (swap command for your client)
$uos-sol Read .orchestration/orchestration-checkpoint.md and .orchestration/provider-state.json, run git status --short, and continue the remaining units.
```

<details>
<summary>CLI install &amp; sign-in quick reference (optional — your coordinator also checks these on first run)</summary>

```sh
# 1. Check installed binaries & sign-in status
command -v claude codex agy
CI=true claude auth status --text
codex login status
agy --help

# 2. Install only the CLIs you plan to use
npm install -g @anthropic-ai/claude-code                             # Claude Code
npm install -g @openai/codex                                         # Codex
curl -fsSL https://antigravity.google/cli/install.sh | bash          # Antigravity (macOS/Linux)
# Windows PowerShell: irm https://antigravity.google/cli/install.ps1 | iex

# 3. Sign in interactively in your terminal (never paste tokens into chat)
claude             # then run /login (or: claude auth login)
codex login        # or: codex login --device-auth
agy auth login     # or launch: agy (use --no-browser over SSH)
```

</details>

See more ready-to-paste examples (including setup-only preflight and Turkish prompts) in [examples/first-run.md](examples/first-run.md#what-to-type-in-chat).

### Refresh model data on demand

Run `/uos-benchmarks` in Claude Code or Antigravity. In Codex use `$uos-benchmarks`.

- **No model name:** Lists verified releases newer than the presets' reference models and asks which to add. The update looks up benchmarks and saves data for the models you choose. Incomplete catalog coverage is reported alongside the list.
- **One model name:** For example, `/uos-benchmarks Claude Opus 4.8` requests just that model (showing that named lookups accept any release date — both backfilling older releases and checking brand-new ones). Its exact model ID and any published scores are verified before saving. You can also ask for a preview or import your own measurements.
- `refresh.py --preview` shows which routing decisions an import would change before you save it.

For each model and effort, the update checks every raw test from the bundled benchmark suite. The output uses `-` for any test result it could not verify. The command uses the client's live source tools and the included Python 3.9+ helper. It merges verified source observations into `.orchestration/model-measurements.md` in the current workspace. Newly announced models can appear with unknown scores. Comparable observations have source links, a date, model and effort, version or cohort, and a count and range for averaged results. The project's access and routing rules still determine which models can run.

The [historical snapshot](skills/uos-benchmarks/references/model-measurements.md) combines benchmark scores and profile averages in one Markdown file. The [collection guide](skills/uos-benchmarks/references/collection.md) describes live lookup and custom imports.

### Add a provider

Install [uos-add-provider](skills/uos-add-provider/) alongside the updater. Run `/uos-add-provider PROVIDER` in Claude Code or Antigravity, or `$uos-add-provider PROVIDER` in Codex. The agent checks the provider's public catalog and how to call its models. It asks which models you want, then looks up the full benchmark suite for your choices. The provider's sources and setup details go in `.orchestration/provider-catalogs.json`. Future catalog checks include that provider. The project profile still controls which runners can receive work.

### Workspace files, `.gitignore` & FAQ

**Before dispatch** with [`resolve_lanes.py`](skills/uos-benchmarks/references/quota-routing.md#read-the-decision)

- Use `--difficulty easy` only when the spec is clear, the check is cheap and nothing sensitive is involved. Never use it for auth, security, live data, migrations or restricted decisions.
- Use `--high-stakes` to require independent review when a mistake would be expensive.
- Start only when `decision.can_start` is true, even with `--candidate`.

Starting a unit requires an authorized, scored lane and current readings for its supported quota windows. A measured `0` is usable. At 90% usage or projected usage, move new work to another lane. A fresh pool or model projection still counts when the other reading is stale. Antigravity's local reader explicitly supports just the five-hour window. Manual updates preserve omitted measurements and their timestamps, and rereading a cache preserves its source age.

**For named Codex accounts**, run `select --json`, refresh the selected home's state with `read_quota.py --codex-pool`, resolve with `--account`, then pin the approved home with `run --home`. A configured shared `codex` quota also applies. `codex_pool.py` excludes future-dated `session_log` measurements from normal selection and preserves the worker’s exit code if the post-run quota write times out. Pass `--candidate-pool` for a model and effort available in several pools. Review independence follows the model's `family` across deployment providers. See the [complete command sequence and quota rules](skills/uos-benchmarks/references/quota-routing.md).

In scanned Codex logs, a verified matching `account_id` takes priority over newer unlabelled readings. Unlabelled fallback is refused when explicit evidence conflicts and remains available for legacy single-account homes with only unlabelled logs. Under the home lock, `codex_pool.py run` matches an active unstarted unit. Use `--unit <id>` and `--unit-size <size>` to specify the unit and size. It counts the unit once in home and shared quota projections, blocks launch at the threshold and exits `5` if no seat qualifies. Outages, cooldowns, newer stored readings and other units' reservations count as they do in the resolver, also for standalone runs without a matched unit or size. For a matched unit, `run` records `finished_at` before reading post-run quota.

**Quota refresh status.** `read_quota.py --source all --write` exits `1` on a rejected write. The affected source reports `ok: false`, `write_ok: false`, `error` and `error_kind`. Partial read failures exit `0` when all readable sources write cleanly.

**Quota reservations and burn.** `resolve_lanes.py --unit-size <size> --unit <id>` binds a unique attempt ID to the routing request and selected lane, reserving capacity in both five-hour and weekly windows where supported. An identical pending replay blocks redispatch. Conflicting requests and terminal IDs return errors. Measured usage reconciles reservations, and a confirmed post-unit reading releases only that window's reservation, leaving any still-pending window's reservation in place until a reading confirms that window or `--cancel-unit <id>` cancels the attempt. After refreshing quota, use `--record-burn --unit <id>`. A reset excludes its window from EWMA, and overlapping units in a measured pool train only pool-level estimates. Check `window_status` after each attempt. If `pending_cleared` is false, refresh the account windows in `pending_windows` and the shared pool or model windows in `pending_scopes`. Retry with the same ID. A manual pair closes only its window. Delayed counters shared by multiple attempts contribute once to pool calibration. Older observations cannot overwrite newer valid counters for the same account.

Record worker exit with `--finish-unit <id>` before refreshing quota or pass the UTC exit time with `--finished-at <ISO-8601>` on the first burn command. With no saved time, the first burn call records and returns `finished_at` even if measurements are pending. An unchanged older primary reading keeps its remaining reservation open without a supplied or saved completion time, even with minor reset-time drift. A confirmed overlapping window leaves its endpoint and completed weight with active peers. Cancelling the last active peer with `--cancel-unit <id> [--unstarted]` finalizes one deferred pool-only sample for an eligible group. Reset and unverified groups are excluded.

Changing an already bound Codex account requires closing its open reservations and resets that home's learned estimates. First binding of an unattributed pool saves the new reading, which can block dispatch if usage is high. Existing open units become `account_unverified: true` and release reservations through burn recording without training the estimates.

**Antigravity pool IDs.** `read_quota.py` prefers provider-reported IDs. The Python reader accepts an exact model-to-pool `pool_map` when an ID is absent. Unrecognized models without a mapping get individual `unmapped:` buckets.

**Audit and readiness.** `session_audit.py --strict` enforces context budgets and structural checks. `--require-ready` fails if quota state is missing or empty (`setup_required`), unreadable, or malformed (`invalid`). `--autonomous` also fails if the manager lock or `target-rejects.json` is unreadable, or if no authorized lane can take even an `xs` unit now. Refresh quota first. Unit records in `provider-state.json` do not count toward its size budget. Setup needs at least one pool with all supported counters measured. Check `quota.measurements` for missing or stale counters and refresh before dispatch. Malformed percentages are reported by field. Combine `--autonomous --autonomous-plan <plan.md>` for one report with `lock`, `quota`, `health`, `plan`, and `readiness`. With no Git sample, `HEALTH` reports `UNKNOWN` unless rejection evidence makes it `RED`. JSON includes `product_share_pct: null` and the reason in `sample_state`.

`resolve_lanes.py` rejects malformed `session_log` `source_time` and nested `_pending` timestamps. The readiness audit reports `invalid` and exits `1` when readiness is required. Legacy missing or `None` timestamps are accepted.

**Audit state.** `--prune-pending` prunes attempts at 48 hours by default, using each attempt’s `created_at`. Quota `source_time` governs measurement freshness. `--dry-run` previews without writes, including the session stamp and update cache, and uses the existing cache without fetching. The stamp keeps the `HEAD` recorded on the first audit of a manager claim and updates `last_checked_at` on later audits. Git’s `tracked_local_files` report includes files under `.orchestration/pending-backups/`.

**Rejections, transcripts, and JSON.** `reject_tracker.py record --event-id <id> --attempt <attempt>` deduplicates identical retries and rejects conflicting payloads for a target’s event ID. `extract_transcripts.py` resumes using per-file byte offsets and a bounded `seen_ids` list (up to 2,000 IDs). `orchestration_hook.py` grows the context transcript tail from 256 KiB to 8 MiB as needed and warns if the cap or a read error prevents measurement. `json_query.py --max-bytes` enforces UTF-8 output caps even at 1–64 bytes, excluding the trailing newline. Use repeatable literal `--key` segments or an RFC 6901 `--pointer` for dotted or slashed keys.

**Concurrent writes:** The bundled helpers use local OS locks on sibling files. Leave the hidden `.lock` files in place, even after release. Their presence does not indicate an active manager. Check `manager_lock.py status`. Update all writers together and avoid editing the state JSON while they run.

All runtime artifacts live under `.orchestration/`:

| File | Git status | Purpose |
| --- | --- | --- |
| `.orchestration/project-profile.md` | **Commit** | Authorized runners, data policy, writable paths, budget, verification commands, and configurable `Task backlog` / `Deferred verification queue` paths (no secret values) |
| `.orchestration/backlog.md` | **Commit** | Default single-source task queue (`§0` WIP/locks, `§1` `P0`→`P2` with `Autonomous?` opt-in, `§2` deferred verification); skipped if `project-profile.md` points to an existing repo tracker |
| `.orchestration/target-rejects.json` | **Commit** | Target-scoped rejection classifier & circuit breaker (`reject_tracker.py`: `env` / `impl` / `scope`, `PARKED` / `LOCKED` states) |
| `.orchestration/model-measurements.md` | **Commit** | Verified benchmark snapshot refreshed for this workspace |
| `.orchestration/provider-catalogs.json` | **Commit** | Registered provider catalog sources added via `uos-add-provider` |
| `.orchestration/skill-local/` | **Commit** | Update-safe repo-local overrides (`.orchestration/skill-local/<skill>.md`) that survive upstream skill updates |
| `.orchestration/archive/` | **Commit** | Lossless archive for completed checkpoint, backlog, and verification entries referenced by links |
| `.orchestration/provider-state.json` | **Ignore** | Local account quota readings, reset windows, pending unit snapshots (`_pending`), and self-calibrating EWMA burn history (`_calibration`) |
| `.orchestration/manager-lock.json` | **Ignore** | Local single-manager claim/lock (`manager_lock.py`) preventing concurrent coordinators on the same workspace |
| `.orchestration/manager-claims/` | **Ignore** (ignores itself) | Private per-session claim files that `manager_lock.py` reads to renew or release the lock |
| `.orchestration/update-check.json` | **Ignore** | Local throttled upstream release check cache (`check_updates.py`, default 24h cooldown) |
| `.orchestration/session-stamp.json` | **Ignore** | Local session `HEAD` stamp written by `session_audit.py` for `records_commit_guard.py` |
| `.orchestration/pool-limits.json` | **Ignore** | Pools the operator saves with `/uos-protect` or closes with `/uos-close`, with an optional end time |
| `.orchestration/lane-outcomes.json` | **Commit** | First-delivery results per lane (`outcomes.py`), which count beside public scores |
| `.orchestration/autonomous-*.md` | **Ignore** | Local overnight autonomous plans and scratch notes |
| `.orchestration/pending-backups/` | **Ignore** | Pre-prune `0o600` backups of `provider-state.json` created by `session_audit.py --prune-pending` |
| `.orchestration/memory-audit/` | **Ignore** | Review notes and transcript cursors of `/uos-memory`, which contain excerpts from your sessions |
| `.orchestration/codex-pool.json` | **Ignore (local-optional)** | Multi-seat `CODEX_HOME` pool config for `codex_pool.py` (ignore when paths/expiry dates are machine-local; commit only if portable) |
| `.orchestration/orchestration-checkpoint.md` | **Commit** (recommended: the handover history survives across clients; ignore only if you keep handovers local) | Active session handoff state; the coordinator commits it before a handover |
| `.orchestration/orchestration-ledger.md` | **Commit** (recommended: the handover history survives across clients; ignore only if you keep handovers local) | Sanitized routing history |

Add the machine-local quota, lock, cache, autonomous-plan, and pre-prune backup paths to your repository's `.gitignore`:

```gitignore
# Local account quota readings, single-manager lock, caches, autonomous plans, and prune backups
.orchestration/provider-state.json
.orchestration/manager-lock.json
.orchestration/.*.lock
.orchestration/manager-claims/
.orchestration/update-check.json
.orchestration/session-stamp.json
.orchestration/pool-limits.json
.orchestration/autonomous-*.md
.orchestration/pending-backups/
.orchestration/memory-audit/
# Optional: ignore if codex-pool.json holds machine-local CODEX_HOME paths
.orchestration/codex-pool.json
```

**FAQ**

- **Do I need all four model providers?** Start with 1–2 pools and record the permitted model, effort, pool and roles for each worker in `.orchestration/project-profile.md`. Without the authorization block, the offline resolver shows an advisory ranking and leaves its recommendation empty.
- **Can I use metered API keys instead of subscriptions?** Yes. The default unified thresholds (**90% move / 95% stop** for both 5-hour and weekly windows) are tuned for rolling subscription pools, and you can record explicit API spending caps in `.orchestration/project-profile.md`.
- **How does the self-calibrating pre-dispatch quota guard adapt to my plan (Pro / Plus / Max / Team)?** At session start, the coordinator claims single-manager ownership with `python3 -I skills/uos-benchmarks/scripts/manager_lock.py status` and `claim --who <label>`, which prints `claim file: <path>` (recorded in the checkpoint's manager line and passed via `--claim-file` to `heartbeat` and `release`; `--who` alone never matches an active claim, so a second session — even of the same model — is refused with exit code 2 until released or expired and never uses another session's claim file). Before each unit, it refreshes live quota — all configured pools at once via `python3 -I skills/uos-benchmarks/scripts/read_quota.py --source all --write` (Codex session log, Claude OAuth/CodexBar fallback, and Antigravity local RPC; or `--source manual --provider <pool> --five-hour PCT --weekly PCT --write` for custom pools) — then runs `resolve_lanes.py --unit-size <xs|s|m|l|xl> --unit <id> [--candidate MODEL:EFFORT] [--compact]` (`projected = current + reserved + est_burn × safety_margin`), gating the chosen lane without changing the ranking and showing `can_start` on the Markdown `Decision` line (blocking `projected-overflow` >= 95% and refusing `deprioritized` / `projected-deprioritized` lanes). After the unit finishes, refresh live usage and run `resolve_lanes.py --record-burn --unit <id>` to calibrate measured windows and check for pending ones.
- **Why didn't my client detect the skill?** Verify the folder name was kept intact (`uos-sol`, `uos-opus`, etc.) inside `.claude/skills/` (Claude Code) or `.agents/skills/` (Codex / Antigravity), then start a fresh session.
- **How do I add deterministic safety hooks, context-budget checks, or overnight autonomous mode?** Invoke `/uos-overnight [HH:MM] [focus]` (or `$uos-overnight` in Codex) inside an active orchestration session — if you omit `[focus]`, it automatically works through your configured `Task backlog` (`.orchestration/backlog.md` or an existing repo tracker such as `docs/TODO.md`), honoring `§0` WIP limits and `LOCKED`/`PARKED` targets. Run `session_audit.py --workspace . --strict` for one-command startup health, context budgets (`<= 45 KB` startup / `<= 8 KB` checkpoint), `orchestration-lanes:v1`, archive links, tracked-secret checks, and `HEALTH-7D`; `brief_lint.py` to validate worker briefs pre-dispatch; `json_query.py` for byte-capped JSON inspection; `codex_pool.py` for multi-seat Codex pools; `records_commit_guard.py` to cap records-only commits; `reject_tracker.py` for target-scoped `env`/`impl`/`scope` rejection tracking; and `/uos-memory` for approval-only rule and memory maintenance. See the [Lifecycle Hooks & Autonomous `/goal` Guide](examples/autonomous-and-hooks.md#english) — includes [`skills/uos-overnight/SKILL.md`](skills/uos-overnight/SKILL.md), bundled Claude Code plugin hooks ([`hooks/hooks.json`](hooks/hooks.json) with `PreToolUse` secret/push/hook-write guards and opt-in `LANE:` gate, `SessionStart` `<untrusted_workspace_state>` framing, and `UserPromptSubmit` context-threshold warnings), Codex/Antigravity hook templates, macOS `caffeinate` + Windows `keep_awake.ps1`, and Claude Desktop (`/desktop`, Remote Control) tips.

Client docs [Claude Code](https://code.claude.com/docs/en/skills) · [Codex](https://learn.chatgpt.com/docs/build-skills) · [Antigravity](https://antigravity.google/docs/migration/workflows-to-skills/)

## Türkçe

**Bir modelin kotası dolduğunda iş devam etsin.** Claude Code, Codex veya Antigravity’de işe göre en verimli modele yönlendirme, kota dengeleme, bağımsız inceleme ve dosyadan devir ekle. Hazır profiller, projene tanımladığın model çalıştırıcılarını ve yetkileri kullanır.

- **Doğru işe en yetenekli ve verimli model:** Her iş birimini dört ayrı ölçüm profiline (kodlama, muhakeme, olgusal doğruluk, bilgi/PDF işi), ±3 puan eşdeğerlik kuralına, süreye, girdi türüne ve yetkilere göre en uygun modele yönlendirir.
- **Abonelik kota dengeleme ve devir:** Claude, ChatGPT/Codex, Gemini/Antigravity ve isteğe bağlı DeepSeek API havuzlarındaki 5 saatlik ve haftalık pencereleri dengeler; pencere dolduğunda `.orchestration/` devir kayıtlarıyla kesintisiz devam eder.
- **Farklı model ailesinden bağımsız doğrulama:** Çıktıyı yazarın gerekçesini göstermeden başka bir model ailesinden yeni bir inceleyiciye doğrulattırır; yedek modelde kademe düşerse otomatik ek doğrulama adımı uygular.

**Bu nedir ve gereksinimler:** Bu depo, bir MCP sunucusu, vekil (proxy) veya arka plan servisi değil; taşınabilir Markdown Agent Skill’leri ile benchmark takibi ve orkestrasyon hijyeni için sıfır bağımlılıklı Python 3.9+ yardımcı betiklerinden oluşur. Claude Code, Codex CLI ve Antigravity için yerel destek sunar; taşınabilir Markdown skill’leri ayrıca diğer Agent Skills istemcilerinde de (Cursor, Windsurf, OpenCode, OMP) çalışır. 1–2 yetkili model havuzuyla başlayıp daha sonra yeni abonelikler veya API’ler ekleyebilirsin; yetkili hatlarını `.orchestration/project-profile.md` dosyasına kaydettiğinde yapılandırılmamış her hat atlanarak yetkili havuzların kullanılır.

[Etkileşimli simülatör](https://ahmedkececi.github.io/ultimate-orchestration-skills/) · [API anahtarı gerektirmeyen demo](examples/first-run.md#türkçe-kısa-başlangıç) · [Çevrimdışı hat seçimi](examples/first-run.md#resolve-lanes-deterministically-offline) · [Kota devri örneği](examples/first-run.md#follow-a-quota-handoff) · [Güvenlik](SECURITY.md)

### Hızlı kurulum

İstemcin için en hızlı yöntemi seç — her biri önerilen koordinatör profil(ler)ini ve canlı benchmark güncelleyicisini kurar:

**1. Claude Code yerel eklentisi (tek adım, Node.js gerekmez):**

```text
/plugin install ultimate-orchestration-skills --marketplace ahmedkececi/ultimate-orchestration-skills
```

**2. Tek satırlık kabuk kurucusu (Node.js gerekmez — Codex, Claude Code, Antigravity):**

```sh
curl -fsSL https://raw.githubusercontent.com/ahmedkececi/ultimate-orchestration-skills/main/install.sh | sh -s -- --client codex
# veya: --client claude | --client antigravity | --preset sol --with-provider
```

Kurulum betiği değişiklikleri hazırlayıp tek işlem olarak uygular. Mevcut skill’leri hedef dizinin yanında, skill dizininin dışındaki `skill-backups/by-target/<hedef-adı>/<yedek-grubu>/<skill>/` altında saklar. `--dry-run` değişiklikleri önizler. `--rollback [skill]` önce mevcut kopyayı yedekler, sonra seçilen hedefin en yeni yedeğini geri yükler. Hedefi `--dir <yol>` veya eşdeğeri `--target <yol>` ile seç.

**3. Skills CLI (`npx skills add`):**

```sh
# Codex
npx skills add ahmedkececi/ultimate-orchestration-skills --agent codex --copy \
  --skill uos-sol --skill uos-astra --skill uos-overnight \
  --skill uos-memory --skill uos-benchmarks --skill uos-update --skill uos-protect --skill uos-close

# Claude Code
npx skills add ahmedkececi/ultimate-orchestration-skills --agent claude-code --copy \
  --skill uos-opus --skill uos-fable --skill uos-overnight \
  --skill uos-memory --skill uos-benchmarks --skill uos-update --skill uos-protect --skill uos-close
```

`npx skills add` ile tek bir koordinatör kurmak için diğer koordinatörün `--skill` seçeneğini kaldır; isteğe bağlı sağlayıcı ekleme skill’ini kurmak için `--skill uos-add-provider` (veya `install.sh` içinde `--with-provider`) ekle. Her koordinatör profili aşamalı yükleme (`SKILL.md` ve bağlam token’larından tasarruf etmek için gerektiğinde yüklenen `references/` dosyaları) kullanır; bu nedenle elle kopyalarken `references/` dahil klasörün tamamını koru.

#### Kurulu skill’leri güncelleme

- **Sohbet içinden (önerilen):** Claude Code veya Antigravity’de `/uos-update`, Codex’te `$uos-update` yaz. Kurulu skill klasörlerini (veya Claude Code eklentisini) algılar, nelerin değiştiğini ve hangi klasörlerin `skill-backups/` altına yedekleneceğini önizler (`--dry-run`), onayını alıp `.orchestration/` dizinine dokunmadan günceller ve yardımcı betikleri doğrular. *(Model benchmark’larını yenileyen `uos-benchmarks` komutundan ayrıdır.)*
- **Aralıklı otomatik sürüm kontrolü:** `SessionStart` kancası ve `session_audit.py`, en fazla 24 saatte bir `check_updates.py` çalıştırır (`.orchestration/update-check.json` içine önbelleklenir, çevrimdışıyken sessizce geçer; `ORCHESTRATION_UPDATE_INTERVAL_HOURS` ile süre değiştirilebilir veya `ORCHESTRATION_NO_UPDATE_CHECK=1` ile kapatılabilir). Otomatik kontrol, çalışma alanında `.orchestration/` klasörü oluştuktan sonra başlar. Normal oturumda yeni sürüm varsa bildirip güncellemek isteyip istemediğini sorar; otonom modda ise **asla** kendi kendine güncellemez, kararı **Sabah Kuyruğu** ve sabah raporuna bırakır.
- **Claude Code yerel eklentisi:** `/plugin marketplace update ahmedkececi/ultimate-orchestration-skills` ve ardından `/plugin update ultimate-orchestration-skills` çalıştır.
- **Kabuk / CLI:** `install.sh` veya `npx skills add` komutunu yeniden çalıştır (mevcut skill klasörleri otomatik yedeklenir, `.orchestration/` dosyalarına dokunulmaz). Bir güncellemeyi hiçbir şeyi silmeden geri almak için `curl -fsSL https://raw.githubusercontent.com/ahmedkececi/ultimate-orchestration-skills/main/install.sh | sh -s -- --rollback --dir <skills-dizini>` çalıştır (bu reponun bir klonu içindeysen `sh install.sh --rollback --dir <skills-dizini>`).
- **Güncellemeye dayanıklı yerel geçersiz kılmalar:** Projeye özel skill uyarlamalarını `.orchestration/skill-local/<skill>.md` altında sakla; upstream güncellemeleri bunlara dokunmaz (`session_audit.py` aktif yerel dosyaları otomatik raporlar).

[Skills CLI seçenekleri](https://github.com/vercel-labs/skills#usage) · [`install.sh` betiğini incele](install.sh)

### Nasıl çalışır?

```mermaid
flowchart LR
    C["Koordinatör\n(Opus / Sol / Astra / Neon / Mythos/Fable)"] --> R{"Görev, yetki ve\nkota kontrolü"}
    R -->|"Kota müsait"| W["Yetkili Ajan"]
    R -->|"Kota doldu"| H["Devir Kaydı Yaz\n(.orchestration/)"]
    H --> C2["Yeni Koordinatör\nkaldığı yerden devam eder"]
    W --> REV["Bağımsız İnceleyici\n(farklı model ailesi)"]
    REV -->|"Kontroller geçti"| OK["Kabul Et ve Birleştir"]
    REV -->|"Eksik bulundu"| R
```

### Somut etki

| Metrik | Etki | Dayanak |
| --- | --- | --- |
| **Başlangıç skill metin yükü** | Başlangıçta **%85,5–86,5 daha az bayt** | *Ölçüldü* — beş koordinatör profilinde toplam `SKILL.md` + `references/` baytlarına göre gerektiğinde yüklenen `references/` dosya baytları |
| **Birincil amiral gemisi kota ömrü** | Limite ulaşmadan **~2,2× – 3,5× daha uzun** | *Modellendi* — 2–3 aktif havuz + rutin iş birimlerini devretme |
| **Amiral gemisi model token tüketimi** | **~%40–65 daha az amiral gemisi token’ı** | *Modellendi* — rutin kodlama, PDF/medya okuma ve toplu temizliği uzman/daha hafif hatlara devretme + 4 satırlık kompakt dönüş + en fazla 2 turluk `BLOCKER` devre kesici |
| **Toplam oturum token yükü** | **Genelde ~%25–45 daha az token** | *Modellendi* — ana döngüdeki gereksiz geniş okumaları ve uzun tekrar döngülerini ortadan kaldırma |

*Yöntem notu:* Başlangıç skill metni azaltımı, token olarak değil, bu depodaki beş koordinatör profilinin `SKILL.md` ve `references/*.md` dosyalarından doğrudan UTF-8 dosya baytı olarak ölçülmüştür (`tests/test_matrix.py` ile doğrulanır). Kota ömrü ve token aralıkları tipik 2–3 havuzlu iş akışları için modellenmiş tahminlerdir; görev dağılımına, aktif aboneliklere ve efor seviyelerine göre değişir. Kendi yığının için özel tahmin hesaplamak üzere [etkileşimli simülatörü](https://ahmedkececi.github.io/ultimate-orchestration-skills/) deneyebilirsin.

### Neyi farklı yapıyor?

| Tasarım tercihi | Ne kazandırır? |
| --- | --- |
| Göreve ve kota havuzuna göre yönlendirme | Hızlı kod yazan model, PDF doğrulayabilen model ve kotası müsait model farklı olabilir. Hazır profiller işin zorluğunu, girdi türünü, okuma ve yazma yetkilerini ve kalan kotayı hesaba katar. |
| İşe uygun ölçümleri karşılaştırma | Kodlama, muhakeme, olgusal doğruluk ve bilgi işi ayrı değerlendirilir. Yedek seçerken göreve uygun ölçümleri kullanır, süreleri yalnızca aynı koşullarda ölçüldüklerinde karşılaştırırsın. |
| Bağımsız inceleme | Başka bir model ailesinden yeni bir inceleyiciye çıktıyı ve kabul ölçütlerini verirsin. Koordinatör işi kabul etmeden önce sonucu ve doğrulamanın sınırlarını görür. |
| Dosyalardan devam etme | Devir kaydı, sorumluları, alınan kararları, kalan işleri ve sıradaki kontrolü içerir. Kota penceresi dolduğunda yeni koordinatör kaldığı yerden devam edebilir. |
| Yeni sürüm beklemeden güncelleme | Yenileme skill’i yeni çıkan modelleri ve ölçümlerini kaynaklarından doğrular. Bir sonraki yönlendirme kararı, çalışma alanındaki güncel veriyi kullanabilir. |
| Deterministik yönlendirme ve güvenlik kuralları | Canlı ölçümler ve kota durumundan `resolve_lanes.py` ile yetkili modelleri çevrimdışı sıralar; `BLOCKER`/`NIT` inceleme devre kesicisini (en fazla 2 tur), zaman aşımı ve sıkıştırma kurtarmasını, test bütünlüğünü ve harici işlem kapısını (ajanlar için `git push`/yayınlama yasak) uygular. |
| Kendini kalibre eden iş öncesi kota koruması | Her iş birimini başlatmadan hemen önce ve bitince canlı kotayı okur, `resolve_lanes.py --unit-size <xs\|s\|m\|l\|xl>` ile öngörülen tüketimi (`mevcut + tahmini_tüketim × güvenlik_payı`) hesaplar, `projected-overflow` birimlerini (örn. 5 saatlik %89’dayken ~%11 harcayan bir `l` görevi) yarıda limite takılmadan engeller ve EWMA (`--record-burn`) ile aboneliğinin gerçek hızına (Pro / Plus / Max / Team) otomatik uyum sağlar. |

#### Eski sürümden v3’e geçiş

Kurulu olan güncelleme komutunu çalıştır: `/update-ultimate-orchestration-skills`. İster `install.sh` ister `npx skills` ile kurmuş ol, kurulumu yeni adlara taşır ve eski kanca yollarını çalışır tutar. Bundan sonra komutun adı `/uos-update`. Yöneticinin oturum denetimi günde en çok bir kez yeni sürüme bakar ve önerir.

Bu adım için `npx skills update` kullanma: skill’leri klasör adıyla bulur, ad değişikliğini izleyemez. Güncelleme skill’ini hiç kurmadıysan eski adları `npx skills remove` ile kaldırıp yukarıdaki `npx skills add` komutunu çalıştır.

#### v3.0.0 yenilikleri

- **Kısa adlar:** Bütün komutlar `uos-` ile başlar: `/uos-opus`, `/uos-benchmarks`, `/uos-update` gibi. Güncelleme eski kurulumu taşır, eski kanca yolları da çalışmaya devam eder. Eski ve yeni adların tamamı [değişiklik günlüğündedir](CHANGELOG.md).
- **Havuz koruma ve kapatma:** `/uos-protect claude` aboneliği yalnızca onun yapabileceği işlere saklar, `/uos-close claude` ona giden bütün işi durdurur. Yöneticinin kendi oturumu etkilenmez.
- **Puana göre seçim:** Opus ve Fable yöneticileri işi en yüksek ölçülmüş puanlı şeride verir. Hazır gelen puanlar tek test sürümünden güncel [Artificial Analysis](https://artificialanalysis.ai/leaderboards/models) sonuçlarıdır.
- **Kendi projenin sonuçları da sayılır:** `outcomes.py` kabul ve ret edilen ilk teslimleri kaydeder; sürekli başarısız olan şerit sona düşer. Yönlendirici kanıtın ne kadar güçlü olduğunu da söyler.
- **Ortak şerit listesi:** Proje profili hazır listeyi genişletebilir; güncelleme, izin verdiğin havuzlara yeni modelleri getirir.

#### v2.1.0 yenilikleri

- **Yeni modeller için ölçülmüş puanlar:** Claude Opus 5.6, Sonnet 5.6 ve GPT-6.3 Astra, muhakeme ve doğrulukta kendi ölçümleriyle sıralanır. Kodlama ve bilgi işi puanları hâlâ önceki modellerden taşınır; bu puanla sıralanan her seçenek `proxy-score` ile işaretlenir.
- **Daha güvenli Codex başlatma:** `codex_pool.py run --unit <id>` hesabı, kotayı ve diğer açık rezervasyonları tek kilit altında denetler, işçinin başlangıç ve bitiş zamanını kaydeder. Bunlardan biri doğrulanamazsa işi başlatmaz.
- **Daha sıkı gece çalışması denetimi:** Yetkili modellerden hiçbiri o anda iş alamıyorsa `session_audit.py --autonomous` hata verir.
- **Kayıtlı onay:** Park edilmiş veya kilitli bir hedef yalnızca `reject_tracker.py approve` kaydından sonra yeniden açılır. Brife yazılan bir tarih artık yetmez.
- **Gizli yönetici anahtarı:** `manager_lock.py claim` anahtarı yalnızca sahibinin okuyabildiği bir dosyada tutar ve dosyanın yolunu yazar.

Bunların bir kısmı mevcut davranışı değiştirir. [Değişiklik günlüğünde](CHANGELOG.md) **Behaviour change** ile işaretli maddelere bak.

#### v2.0.0 yenilikleri

- **Canlı çoklu havuz kota okuyucusu (`read_quota.py --source all`):** Tek komutta Codex oturum günlüklerini (`--codex-account`), Claude OAuth kullanımını (`api.anthropic.com`, `NoRedirect`, token’lar asla loglanmaz; `--claude-observation` / `~/.claude.json` / CodexBar önbellek yedeğiyle) ve Antigravity yerel loopback RPC’sini (`127.0.0.1`, PII/CSRF arındırılmış) `--source manual` ile birlikte okur.
- **Kompakt yönlendirme kapısı ve çoklu Codex havuzu (`resolve_lanes.py --compact`, `codex_pool.py`)** `--compact` ile `<= 12` satırlık karar özeti üretir. `codex_pool.py` (`status` / `select` / `probe` / `run`) çoklu `CODEX_HOME` hesaplarını çapraz platform PID kilidi ve `business` > `personal` önceliğiyle yönetir.
- **Sıfır token hijyen ve commit koruyucuları (`brief_lint.py`, `json_query.py`, `records_commit_guard.py`):** İşçi briflerini token harcamadan önce doğrular (`STATUS`/`RESULT`/`EVIDENCE`/`NOT DONE`, `PARKED`/`LOCKED` kontrolleri, `> 8 KB` şişkinlik, `agy` tuzakları), büyük JSON dosyalarını UTF-8 bayt sınırıyla sorgular ve isteğe bağlı Git pre-commit kancasıyla oturum başına yalnızca-kayıt commit’lerini sınırlar.
- **Yalnızca onaylı bellek ve kural bakımı ([`/uos-memory`](skills/uos-memory/SKILL.md)):** Çevrimdışı ve gizli veri maskeli transkript çıkarımı (`extract_transcripts.py`) yapar; en fazla 20 kural, bayat bilgi ve açık iş önerisi sunar — sıfır otomatik düzenleme, katı güvenilmeyen-veri sınırı.
- **Bir aboneliği koru ([`/uos-protect`](skills/uos-protect/SKILL.md)):** `/uos-protect claude`, `/uos-protect chatgpt` ya da `/uos-protect gemini`, `/uos-protect off` yazılana kadar işi diğer havuzlara kaydırır. [`/uos-close`](skills/uos-close/SKILL.md) bir havuza giden bütün işi durdurur, yöneticinin kendi oturumuna dokunmaz. Yönetici bunları %80 ve %90’da önerir.
- **Güncellemeye dayanıklı yerel geçersiz kılmalar ve anında geri alma (`.orchestration/skill-local/<skill>.md`, `install.sh --rollback`):** Projeye özel skill uyarlamalarını kurulu skill klasörlerinin dışında güvende tutar ve herhangi bir güncellemeyi `skill-backups/` içinden kayıpsız geri yükler.

### Neden bir framework veya proxy yerine bu?

| Yaklaşım | Ne için tasarlandı | Ultimate Orchestration Skills’e göre farkı |
| --- | --- | --- |
| **Ajan framework’leri** (`LangGraph`, `CrewAI`) | Özel çoklu ajan arka uç uygulamaları yazmak | Mevcut Claude Code, Codex veya Antigravity oturumlarınla doğrudan çalışmak yerine SDK, orkestrasyon kodu, durum veritabanı ve API anahtarı gerektirir. |
| **Yerel AI gateway / proxy’ler** (`OmniRoute`, `LiteLLM`) | API anahtarlarını ve OAuth oturumlarını yerel bir proxy arkasında toplayıp HTTP yük dengeleme ve `429` yedeği sunmak | Yerel bir arka plan servisi/token deposu çalıştırır, CLI trafiğini proxy’den geçirir ve `429` geldiğinde ham HTTP isteğini tepkisel olarak değiştirir; her CLI’ın kendi yerel araçlarını, proaktif abonelik eşiklerini, benchmark profili bazlı yönlendirmeyi, çapraz aile incelemesini veya istemciler arası devir kaydını sağlamaz. |
| **Bulut API yönlendiricileri** (`OpenRouter`) | Token başına ücretli bulut API yönlendirme | Dönen 5 saatlik/haftalık abonelik kotaları, yerel CLI ajanları veya çapraz aile doğrulaması yerine ücretli API çağrılarında token maliyetini optimize eder. |
| **Tek istemcili alt ajanlar** (varsayılan `Claude Code` / `Codex`) | Tek sağlayıcı havuzu içinde paralel çalışma | Tek kota havuzunu paylaşır ve genelde aynı model ailesiyle inceleme yapar; o havuz dolduğunda akış durur. |
| **Ultimate Orchestration Skills** | Mevcut aboneliklerle günlük mühendislik akışı | Sıfır altyapı, sıfır proxy, yalnızca resmî CLI oturumları; her iş birimini benchmark profiline ve proaktif kalan kotaya göre yönlendirir, farklı model ailesiyle doğrular, dosyadan başka istemciye devreder ve benchmark’ları canlı günceller. |

> **OmniRoute gibi açık kaynaklı yerel proxy’lerden nasıl ayrışır?**
> - **Sıfır arka plan servisi, sıfır proxy, sıfır token deposu:** Yerel sunucu veya SQLite token kasası çalıştırmaz, CLI OAuth trafiğini araya girerek yönlendirmez. `claude`, `codex` ve `agy` kendi resmî oturumları ve yerel araç/sandbox ortamlarıyla doğrudan çalışır.
> - **Ham HTTP isteği değiştirme değil, görev düzeyinde orkestrasyon:** `429` hatası gelince oturum ortasında körü körüne API isteği yönlendirmek yerine, işi yazılabilir dosya sınırlarıyla birimlere böler ve her birimi 4 ayrı benchmark profiline (kodlama, muhakeme, olgusal doğruluk, bilgi/PDF) göre en uygun ajana verir.
> - **Kendini kalibre eden iş öncesi kota koruması ve temiz istemci devri:** Hem 5 saatlik hem haftalık pencerede birleşik **%90 taşıma / %95 durdurma** eşiklerini uygular; iş öncesi ve iş sonrası canlı kotayı okur, `resolve_lanes.py --unit-size` ile `projected-overflow` birimlerini (örn. 5 saatlik %89’dayken ~%11’lik bir `l` işini) yarıda durmadan *önce* engeller, EWMA (`--record-burn`) ile plana özel tüketimi otomatik kalibre eder ve pencere kapandığında koordinatörlüğü `.orchestration/orchestration-checkpoint.md` üzerinden başka bir istemciye kayıpsız devreder.
> - **Farklı model ailesinden bağımsız inceleme ve güvenlik kapıları:** Çıktıyı başka bir model ailesinden taze bir inceleyiciye doğrulattırır, en fazla 2 turluk `BLOCKER`/`NIT` devre kesicisi ve test bütünlüğü kontrolü uygular, ajanların harici işlemlerini (`git push`/yayınlama) engeller ve `resolve_lanes.py` + canlı benchmark güncellemesiyle çevrimdışı deterministik sıralama yapar.

### Koordinatör seç

| Hazır profil | Komut | İstemci ve Model | Ne zaman seçmeli | Projedeki konumu |
| --- | --- | --- | --- | --- |
| [Astra](skills/uos-astra/) | `$uos-astra` | Codex (`gpt-6.3-astra`, medium) | ChatGPT/Codex kotası bolken en yüksek Codex koordinatör muhakemesi için | `.agents/skills/` |
| [Sol](skills/uos-sol/) | `$uos-sol` | Codex (`gpt-6.2-sol`, xhigh) | Kota tasarruflu Codex koordinatörü | `.agents/skills/` |
| [Neon](skills/uos-neon/) | `/uos-neon` | Antigravity (`gemini-4-neon`, high / Orchestrator) | Native Swarm, PDF/medya işleme ve dengeli Codex + Claude ajanlarıyla Antigravity ana döngüsü | `.agents/skills/` |
| [Mythos/Fable](skills/uos-fable/) | `/uos-fable` | Claude Code (`Mythos` veya `Fable`) | Kısıtlı kotalı en üst düzey Claude koordinatörü; rutin uygulamayı Codex ve Sonnet’e devreder | `.claude/skills/` |
| [Opus](skills/uos-opus/) | `/uos-opus` | Claude Code (`Claude Opus 5.6`, high/xhigh) | Günlük Claude Code koordinatörü veya Mythos/Fable kotası dolduğunda devralma seçeneği | `.claude/skills/` |

1. Seçtiğin koordinatör klasörünü ve [yenileme skill’i klasörünü](skills/uos-benchmarks/) yukarıdaki **Projedeki konumu** dizinine kur (`/plugin install`, `install.sh` veya `npx skills add` ile). Tüm skill klasör adlarını olduğu gibi koru.
2. Proje dizininde istemcini aç ve yukarıdaki **Komut** sütunundaki adla sohbeti başlat (Claude Code ve Antigravity’de `/<klasör-adı>`, Codex’te `$<klasör-adı>`). Çalışma alanında `.orchestration/` henüz yoksa koordinatör durmak yerine önce hangi çalışan CLI’ların (`claude`, `codex`, `agy`) kurulu ve oturum açık olduğunu kontrol eder, hangi havuzları kullanmak istediğini sorar, eksik veya oturumu kapalı olanlar için resmi kurulum sayfasını verir ve oturum açma adımlarında seni yönlendirir; ardından `.orchestration/project-profile.md` (JSON yetki bloğuyla) ve `.orchestration/provider-state.json` dosyalarını oluşturup görevine başlar. *(İstersen önceden elle de `project-profile.example.md` dosyasını `.orchestration/project-profile.md` olarak kopyalayıp `CLAUDE.md` veya `AGENTS.md` içinden referans verebilirsin.)*

#### Chate ne yazarak başlarsın?

Kabuk kurucusu kurulan bir koordinatör için başlangıç komutu, yalnız yardımcı skill’ler kurulduğunda ise kullanım bilgisi yazdırır. `--skills` ve `--client` birlikte verilirse skill listesini `--skills` seçeneğinin belirlediğini bildirir. Varsayılan profiller için proje klasöründe sohbeti açıp istemcine uygun başlangıç mesajını yapıştır.

```text
# Claude Code — ilk kurulum ve CLI kontrolü
/uos-opus Kurulu CLI'ları (claude, codex, agy) ve oturum durumlarını kontrol et, kullanmak istediklerimin kurulumu/oturum açması için beni yönlendir, .orchestration/ henüz yoksa kur; delege etmek için sana görev vermemi bekle.

# Codex — ilk kurulum ve CLI kontrolü
$uos-sol Kurulu CLI'ları (claude, codex, agy) ve oturum durumlarını kontrol et, kullanmak istediklerimin kurulumu/oturum açması için beni yönlendir, .orchestration/ henüz yoksa kur; delege etmek için sana görev vermemi bekle.

# Antigravity — ilk kurulum ve CLI kontrolü
/uos-neon Kurulu CLI'ları (claude, codex, agy) ve oturum durumlarını kontrol et, kullanmak istediklerimin kurulumu/oturum açması için beni yönlendir, .orchestration/ henüz yoksa kur; delege etmek için sana görev vermemi bekle.

# Kota devri sonrası başka istemciden devam et (komutu istemcine göre değiştir)
$uos-sol .orchestration/orchestration-checkpoint.md ve .orchestration/provider-state.json dosyalarını oku, git status --short çalıştır ve kalan iş birimlerinden devam et.
```

<details>
<summary>CLI kurulum ve oturum açma hızlı başvuru (isteğe bağlı — koordinatör ilk çalıştırmada bunları da kontrol eder)</summary>

```sh
# 1. Kurulu CLI'ları ve oturum durumunu kontrol et
command -v claude codex agy
CI=true claude auth status --text
codex login status
agy --help

# 2. Yalnızca kullanmak istediğin CLI'ları kur
npm install -g @anthropic-ai/claude-code                             # Claude Code
npm install -g @openai/codex                                         # Codex
curl -fsSL https://antigravity.google/cli/install.sh | bash          # Antigravity (macOS/Linux)
# Windows PowerShell: irm https://antigravity.google/cli/install.ps1 | iex

# 3. Kendi terminalinde etkileşimli oturum aç (sohbete asla anahtar/token yapıştırma)
claude             # ardından /login yaz (veya: claude auth login)
codex login        # veya: codex login --device-auth
agy auth login     # veya başlat: agy (SSH üzerinde --no-browser kullan)
```

</details>

Yalnızca kurulum ön kontrolü ve ek örnek komutlar için [examples/first-run.md](examples/first-run.md#chate-ne-yazarak-başlarsın) dosyasına bakabilirsin.

### Model verilerini istediğin anda yenile

Claude Code veya Antigravity’de `/uos-benchmarks`, Codex’te `$uos-benchmarks` yaz.

- **Model adı yoksa:** Hazır profillerdeki referans sürümlerden daha yeni, doğrulanmış modelleri listeler ve hangilerini eklemek istediğini sorar. Sadece seçtiğin modellerin benchmark sonuçlarını araştırır ve kaydeder. Eksik taramalar listede belirtilir.
- **Bir model adı varsa:** Örneğin `/uos-benchmarks Claude Opus 4.8` yalnızca o modeli arar (ad verilerek yapılan aramalarda tarih sınırı olmadığını — hem eski sürümleri geriye dönük doldurmayı hem de yepyeni modelleri sorgulamayı — gösterir). Tam model kimliğini ve yayımlanmış skorları doğrulayıp kaydeder. Önizleme isteyebilir veya kendi ölçüm verini de içe aktarabilirsin.
- `refresh.py --preview`, içe aktarılan ölçümlerin hangi yönlendirme kararlarını değiştireceğini kaydetmeden önce gösterir.

Güncelleme, her model ve efor seviyesi için arşivdeki testlerin tamamını arar. Doğrulanamayan test sonuçlarını tabloda `-` ile gösterir. Komut, istemcinin canlı kaynak araçlarını ve paketteki Python 3.9+ yardımcısını kullanır. Doğrulanan ölçümleri çalışma alanındaki `.orchestration/model-measurements.md` dosyasına yazar. Yeni duyurulmuş bir modelin skoru henüz yoksa bu alan bilinmiyor olarak kalır. Karşılaştırılabilir ölçümler kaynak bağlantısı, tarih, model, efor ve ölçüm sürümüyle birlikte gösterilir. Ortalamalarda ölçüm sayısı ve aralığı yer alır. Hangi modellerin kullanılabileceğini projenin yetki ve yönlendirme kuralları belirler.

[Arşiv](skills/uos-benchmarks/references/model-measurements.md), benchmark skorlarını ve profil ortalamalarını tek Markdown dosyasında birleştirir. [Veri toplama kılavuzu](skills/uos-benchmarks/references/collection.md) canlı aramayı ve özel veri aktarmayı açıklar.

### Sağlayıcı ekle

[uos-add-provider](skills/uos-add-provider/) klasörünü güncelleyicinin yanına kur. Claude Code veya Antigravity’de `/uos-add-provider SAĞLAYICI`, Codex’te `$uos-add-provider SAĞLAYICI` yaz. Ajan resmî kataloğu ve modellerin nasıl çağrıldığını araştırır. Hangilerini eklemek istediğini sorar, ardından seçtiklerin için benchmark listesinin tamamını kontrol eder. Sağlayıcının kaynaklarını ve kurulum bilgilerini `.orchestration/provider-catalogs.json` dosyasına kaydeder. Sonraki katalog taramaları bu sağlayıcıyı da içerir. Hangi çalıştırıcılara görev verilebileceğini proje profili belirler.

### Çalışma alanı dosyaları, `.gitignore` ve SSS

**Görev öncesinde** [`resolve_lanes.py` ile yönlendirme](skills/uos-benchmarks/references/quota-routing.md#read-the-decision)

- `--difficulty easy` yalnızca tanımı net, doğrulama maliyeti düşük ve hassas konulara dokunmayan işler içindir. Kimlik doğrulama, güvenlik, canlı veri, veri geçişleri veya kısıtlı kararlar için asla kullanmayın.
- Hatanın bedeli yüksekse bağımsız inceleme için `--high-stakes` kullanın.
- `--candidate` kullansanız bile işi yalnızca `decision.can_start` değeri `true` ise başlatın.

Görev başlatmak için yetkili ve puanlanmış bir hat ile desteklenen kota pencerelerinin güncel ölçümleri gerekir. Ölçülmüş `%0` kullanılabilir. Kullanım veya güvenlik paylı tahmin `%90`’a ulaşırsa yeni işi başka hatta verin. Havuz ve model ölçümlerinden biri eskise de diğerinin güncel tahmini hesaba katılır. Antigravity’nin yerel okuyucusu yalnızca beş saatlik pencereyi destekler. Elle güncellemede gönderilmeyen ölçümler ve zamanları, önbellek tekrar okunduğunda ise kaynak yaşı korunur.

**Adlandırılmış Codex hesapları için** `select --json` ile seçilen hesabın kotasını `read_quota.py --codex-pool` ile yenileyin, `--account` ile değerlendirin ve onaylanan hesabı `run --home` ile sabitleyin. Ortak `codex` kotası tanımlıysa o da uygulanır. `codex_pool.py` gelecek tarihli `session_log` ölçümlerini normal seçimde kullanmaz ve iş sonrası kota yazımı zaman aşımına uğrarsa işçinin çıkış kodunu korur. Aynı model ve efor birden çok havuzda varsa `--candidate-pool` kullanın. Bağımsız inceleme, modeli çalıştıran havuzdan bağımsız olarak modelin `family` alanına göre değerlendirilir. [Komut örneği](examples/first-run.md#adlandırılmış-codex-hesabıyla-çalıştırma).

Taranan Codex günlüklerinde doğrulanmış ve eşleşen `account_id` kaydı, daha yeni kimliksiz ölçümlere göre önceliklidir. Açık hesap kimlikleri çelişiyorsa kimliksiz kayda dönülmez. Yalnızca kimliksiz kayıt içeren eski tek hesaplı profiller desteklenir. `codex_pool.py run`, profil kilidi altında henüz başlamamış bekleyen birimi eşleştirir ve isteğe bağlı `--unit <id>` ile `--unit-size <boyut>` alır. Birimi profil ve ortak kota tahminlerine bir kez ekler. Eşiğe ulaşan profilde işi başlatmaz ve uygun profil kalmazsa `5` ile çıkar. Kesintiler, soğuma süreleri, daha yeni kayıtlı ölçümler ve diğer birimlerin rezervasyonları çözücüdeki gibi hesaba katılır; eşleşen birimi veya boyutu olmayan bağımsız çalıştırmalar da buna dahildir. Eşleşen birimin `finished_at` alanı işçi çıkınca, kota yeniden okunmadan önce kaydedilir.

**Kota yenileme sonucu.** `read_quota.py --source all --write`, yazma işlemi reddedilirse `1` ile çıkar. İlgili kaynakta `ok: false`, `write_ok: false`, `error` ve `error_kind` raporlanır. Okunabilen kaynakların tümü sorunsuz yazılırsa bazı kaynaklar okunamasa bile çıkış kodu `0` olur.

**Kota rezervasyonu ve tüketim kaydı.** `resolve_lanes.py --unit-size <boyut> --unit <id>`, benzersiz deneme kimliğini yönlendirme isteğine ve seçilen hatta bağlar, desteklenen beş saatlik ve haftalık pencerelerde kapasite ayırır. Bekleyen isteğin aynen tekrarlanması ikinci gönderimi engeller. Çakışan veya kapanmış kimlikler hata verir. Ölçülen kullanım ayrılan kapasiteden düşülür. İş sonrası doğrulanmış bir ölçüm yalnızca ilgili pencerenin rezervasyonunu serbest bırakır ve bekleyen diğer pencerelerin rezervasyonları kendi ölçümleri doğrulanana ya da deneme iptal edilene kadar korunur. Vazgeçilen deneme için `--cancel-unit <id>` kullan. Kotayı yenileyip `--record-burn --unit <id>` çalıştır. Sıfırlanan pencere EWMA hesabından çıkarılır. Aynı ölçüm havuzunda çakışan işler yalnızca havuz düzeyindeki tahmini günceller. Her denemeden sonra `window_status` alanını kontrol et. `pending_cleared` değeri false ise `pending_windows` içindeki hesap ölçümlerini ve `pending_scopes` içindeki ortak havuz veya model ölçümlerini yenile. Aynı kimlikle tekrar çalıştır. Elle girilen başlangıç ve bitiş çifti yalnızca kendi penceresini kapatır. Geciken ortak sayaç artışı havuz tahminine bir kez girer. Aynı hesaba ait eski ölçümler daha yeni geçerli sayaçların üzerine yazılmaz.

Kotayı yenilemeden önce işçi çıkışını `--finish-unit <id>` ile kaydet veya ilk tüketim kaydında UTC çıkış zamanını `--finished-at <ISO-8601>` ile belirt. Kayıtlı zaman yoksa ilk tüketim çağrısı, ölçümler beklemede olsa bile `finished_at` değerini kaydedip döndürür. Çıkış zamanı verilmemiş ve önceden kaydedilmemişse değişmeyen eski birincil sayaç, gerçek sıfırlamadan önceki küçük zaman kaymalarında da kalan rezervasyonu açık tutar. Çakışan bir pencere doğrulandığında son ölçüm ve tamamlanan işin ağırlığı etkin eşlerde saklanır. Son etkin eşi `--cancel-unit <id> [--unstarted]` ile iptal etmek, uygun grup için yalnızca havuz düzeyinde bir örneği tamamlar. Sıfırlanan ve hesap kimliği doğrulanmamış gruplar örnekleme dışıdır.

Bir Codex profilinde bağlı hesabı değiştirmeden önce açık rezervasyonları kapat. Hesap değişince profilin öğrenilmiş tahminleri sıfırlanır. Hesapsız bir havuz ilk kez bir hesaba bağlandığında yeni ölçüm kaydedilir ve kullanım yüksekse iş gönderimi durur. Açık birimler `account_unverified: true` olarak işaretlenir. Tüketim kaydı bu birimlerin rezervasyonlarını serbest bırakır ve onları kalibrasyon dışında tutar.

**Antigravity havuz kimlikleri.** `read_quota.py` sağlayıcının bildirdiği kimliklere öncelik verir. Kimlik yoksa Python okuyucusu tam model adına göre havuz seçen `pool_map` eşlemesini kabul eder. Tanınmayan ve eşlemesi olmayan her model ayrı bir `unmapped:` grubuna alınır.

**Denetim ve hazırlık.** `session_audit.py --strict` bağlam bütçelerini ve yapısal kontrolleri uygular. `--require-ready`, kota durumu eksik veya boşsa (`setup_required`), okunamıyor ya da bozuksa (`invalid`) hata verir. `--autonomous`, yönetici kilidi veya `target-rejects.json` okunamıyorsa ya da yetkili seçeneklerin hiçbiri şu an `xs` boyutunda bir iş bile alamıyorsa da hata verir. Önce kotayı yenile. `provider-state.json` içindeki iş kayıtları boyut bütçesine sayılmaz. Kurulum için en az bir havuzun desteklediği tüm sayaçlar ölçülmüş olmalı. İş göndermeden önce `quota.measurements` alanından eksik veya eski ölçümleri kontrol edip yenile. Hatalı yüzdeler alan bazında raporlanır. `--autonomous --autonomous-plan <plan.md>` ile `lock`, `quota`, `health`, `plan` ve `readiness` tek raporda yer alır. Git örneklemi yoksa `HEALTH`, ret kayıtları `RED` gerektirmediği sürece `UNKNOWN` olur. JSON’da `product_share_pct: null` ve gerekçesi `sample_state` alanında yer alır.

`resolve_lanes.py`, `session_log` içindeki bozuk `source_time` değerlerini ve `_pending` altındaki bozuk zaman damgalarını reddeder. Hazırlık zorunluysa denetim `invalid` durumunu bildirir ve `1` ile çıkar. Eski kayıtlarda eksik veya `None` olan zaman damgaları kabul edilir.

**Denetim durumu.** `--prune-pending`, denemenin `created_at` zamanına göre varsayılan olarak 48 saati dolduran kayıtları budar. Kota ölçümünün güncelliği `source_time` üzerinden belirlenir. `--dry-run` oturum damgasına ve güncelleme önbelleğine yazmadan önizleme yapar ve ağ isteği göndermeden mevcut önbelleği okur. Oturum damgası, yönetici kilidi alındıktan sonraki ilk denetimde kaydedilen `HEAD` değerini korur ve sonraki denetimlerde `last_checked_at` alanını günceller. Git’in `tracked_local_files` raporu `.orchestration/pending-backups/` altındaki dosyaları da kapsar.

**Ret kayıtları, transkriptler ve JSON.** `reject_tracker.py record --event-id <id> --attempt <deneme>`, aynı kaydın tekrarını tek sayar ve hedefte aynı olay kimliğiyle değişen içeriği reddeder. `extract_transcripts.py` dosya başına bayt konumu ve sınırlı bir `seen_ids` listesiyle (en fazla 2.000 kimlik) kaldığı yerden devam eder. `orchestration_hook.py` bağlam ölçümü için transkriptin sonundan okuduğu bölümü gerektiğinde 256 KiB’den 8 MiB’ye çıkarır. Sınır veya okuma hatası ölçümü engellerse uyarır. `json_query.py` `--max-bytes` ile belirlenen UTF-8 çıktı sınırına 1–64 baytta da uyar. Sondaki satır sonu bu sınıra dahil değildir. Nokta veya eğik çizgi içeren anahtarlar için yinelenebilir `--key` ya da RFC 6901 uyumlu `--pointer` kullan.

**Eşzamanlı yazma** sırasında paket araçları aynı dizindeki dosyalara işletim sistemi kilidi uygular. Kilit bırakıldığında da gizli `.lock` dosyalarını silmeyin. Aktif yöneticiyi `manager_lock.py status` ile kontrol edin. Durumu yazan tüm araçları birlikte güncelleyin ve çalışırken JSON dosyasını elle değiştirmeyin.

Tüm çalışma zamanı dosyaları `.orchestration/` altında tutulur:

| Dosya | Git durumu | Amaç |
| --- | --- | --- |
| `.orchestration/project-profile.md` | **Commit et** | Yetkili çalıştırıcılar, veri politikası, yazılabilir yollar, bütçe, doğrulama komutları ve ayarlanabilir `Task backlog` / `Deferred verification queue` yolları (gizli anahtar değerleri olmadan) |
| `.orchestration/backlog.md` | **Commit et** | Varsayılan tek kaynaklı görev kuyruğu (`§0` WIP/kilitler, `§1` `P0`→`P2` + `Autonomous?`, `§2` ertelenen doğrulamalar); `project-profile.md` mevcut bir repo takip dosyasına işaret ediyorsa ikincisi açılmaz |
| `.orchestration/target-rejects.json` | **Commit et** | Hedef bazlı RET sınıflandırıcı ve devre kesici (`reject_tracker.py`: `env` / `impl` / `scope`, `PARKED` / `LOCKED` durumları) |
| `.orchestration/model-measurements.md` | **Commit et** | Bu çalışma alanı için yenilenmiş doğrulanmış benchmark özeti |
| `.orchestration/provider-catalogs.json` | **Commit et** | `uos-add-provider` ile kaydedilmiş sağlayıcı katalog kaynakları |
| `.orchestration/skill-local/` | **Commit et** | Upstream skill güncellemelerinden etkilenmeyen yerel skill uyarlamaları (`.orchestration/skill-local/<skill>.md`) |
| `.orchestration/archive/` | **Commit et** | Bağlantılarla referans verilen tamamlanmış checkpoint, backlog ve doğrulama kayıtları için kayıpsız arşiv |
| `.orchestration/provider-state.json` | **Yoksay** | Yerel hesap kota okumaları, sıfırlanma pencereleri, bekleyen birim anlık görüntüleri (`_pending`) ve kendini kalibre eden EWMA tüketim geçmişi (`_calibration`) |
| `.orchestration/manager-lock.json` | **Yoksay** | Aynı çalışma alanında eşzamanlı iki koordinatörün çakışmasını önleyen yerel tek yönetici kilidi (`manager_lock.py`) |
| `.orchestration/manager-claims/` | **Yoksay** (kendini yoksayar) | `manager_lock.py`’nin kilidi yenilemek veya bırakmak için okuduğu oturuma özel dosyalar |
| `.orchestration/update-check.json` | **Yoksay** | Yerel aralıklı sürüm kontrolü önbelleği (`check_updates.py`, varsayılan 24 saat bekleme) |
| `.orchestration/session-stamp.json` | **Yoksay** | `session_audit.py` tarafından `records_commit_guard.py` için yazılan yerel oturum `HEAD` damgası |
| `.orchestration/pool-limits.json` | **Yoksay** | Kullanıcının `/uos-protect` ile koruduğu ya da `/uos-close` ile kapattığı havuzlar ve isteğe bağlı bitiş saati |
| `.orchestration/lane-outcomes.json` | **Commit** | Şerit başına ilk teslim sonuçları (`outcomes.py`); genel puanların yanında sayılır |
| `.orchestration/autonomous-*.md` | **Yoksay** | Yerel gece boyu otonom plan ve çalışma notları |
| `.orchestration/pending-backups/` | **Yoksay** | `session_audit.py --prune-pending` öncesi alınan `0o600` `provider-state.json` yedekleri |
| `.orchestration/memory-audit/` | **Yoksay** | `/uos-memory` inceleme notları ve transkript imleçleri; oturumlarınızdan alıntılar içerir |
| `.orchestration/codex-pool.json` | **Yoksay (yerel-isteğe bağlı)** | `codex_pool.py` için çoklu `CODEX_HOME` havuz yapılandırması (yollar/süreler makineye özelse yoksay; yalnızca taşınabilirse commit et) |
| `.orchestration/orchestration-checkpoint.md` | **Commit et** (önerilir: devir geçmişi istemciler arasında korunur; yalnızca devirleri yerelde tutuyorsan yoksay) | Aktif oturum devir kaydı; koordinatör devirden önce commit eder |
| `.orchestration/orchestration-ledger.md` | **Commit et** (önerilir: devir geçmişi istemciler arasında korunur; yalnızca devirleri yerelde tutuyorsan yoksay) | Temizlenmiş yönlendirme geçmişi |

Makineye özel kota, yönetici kilidi, önbellek, otonom plan ve budama yedeği yollarını deponun `.gitignore` dosyasına ekle:

```gitignore
# Yerel hesap kota okumaları, tek yönetici kilidi, önbellekler, otonom planlar ve budama yedekleri
.orchestration/provider-state.json
.orchestration/manager-lock.json
.orchestration/.*.lock
.orchestration/manager-claims/
.orchestration/update-check.json
.orchestration/session-stamp.json
.orchestration/pool-limits.json
.orchestration/autonomous-*.md
.orchestration/pending-backups/
.orchestration/memory-audit/
# İsteğe bağlı: codex-pool.json makineye özel CODEX_HOME yolları içeriyorsa yoksay
.orchestration/codex-pool.json
```

**SSS**

- **Dört model sağlayıcısının hepsine ihtiyacım var mı?** 1–2 havuzla başlayabilir, her işçi için izin verdiğin model, efor, havuz ve rolleri `.orchestration/project-profile.md` dosyasına yazabilirsin. Yetki bloğu eksikse çevrimdışı yönlendirici bilgi amaçlı bir sıralama gösterir ve öneri alanını boş bırakır.
- **Abonelik yerine ücretli API anahtarları kullanabilir miyim?** Evet. Varsayılan birleşik eşikler (hem 5 saatlik hem haftalık pencereler için **%90 taşıma / %95 durdurma**) yenilenen abonelik havuzlarına göre ayarlanmıştır; `.orchestration/project-profile.md` içine açık API harcama sınırları da yazabilirsin.
- **Kendini kalibre eden iş öncesi kota koruması benim planıma (Pro / Plus / Max / Team) nasıl uyum sağlar?** Oturum başında koordinatör `python3 -I skills/uos-benchmarks/scripts/manager_lock.py status` ve `claim --who <etiket>` ile tek yönetici kilidini alır; `claim` oturuma özel dosyanın yolunu `claim file: <path>` olarak yazdırır (devir kaydındaki yönetici satırına yazılır ve `heartbeat`/`release` komutlarına `--claim-file` ile verilir; tek başına `--who` aktif kilitle eşleşmez, dolayısıyla aynı modelden ikinci bir oturum bile kilit bırakılana veya süresi dolana dek çıkış kodu 2 ile durur ve başka oturumun dosyasını asla kullanmaz). Her iş biriminden önce canlı kotayı yeniler — tüm yapılandırılmış havuzlar tek komutta `python3 -I skills/uos-benchmarks/scripts/read_quota.py --source all --write` ile (Codex oturum günlüğü, Claude OAuth/CodexBar yedeği ve Antigravity yerel RPC; özel havuzlar için `--source manual --provider <havuz> --five-hour YÜZDE --weekly YÜZDE --write`) — ardından `resolve_lanes.py --unit-size <xs|s|m|l|xl> --unit <id> [--candidate MODEL:EFFORT] [--compact]` çalıştırır (`öngörülen = mevcut + ayrılan + tahmini_tüketim × güvenlik_payı`). `--candidate` seçilen hattı sıralamayı değiştirmeden denetler ve Markdown çıktısındaki `Decision` satırında `can_start` değerini gösterir (`projected-overflow` >= %95 veya `deprioritized`/`projected-deprioritized` durumunda iş verilmez). Birim bitince canlı kotayı yenile ve `resolve_lanes.py --record-burn --unit <id>` ile ölçülen pencereleri kalibre edip açık kalanları kontrol et.
- **İstemcim skill’i neden görmüyor?** Klasör adının değiştirilmediğini (`uos-sol`, `uos-opus` vb.) ve Claude Code için `.claude/skills/`, Codex / Antigravity için `.agents/skills/` altında bulunduğunu doğrula, ardından yeni bir oturum başlat.
- **Deterministik güvenlik kancaları, bağlam bütçesi denetimi veya gece boyu otonom modu nasıl kullanırım?** Açık orkestrasyon oturumu içinde `/uos-overnight [HH:MM] [odak]` (Codex’te `$uos-overnight`) çağır — `[odak]` yazmazsan `project-profile.md`’de tanımlı `Task backlog` dosyasından (varsayılan `.orchestration/backlog.md` veya mevcut `docs/TODO.md` gibi tek kaynak dosyan) `§0` WIP/kilit sınırlarına uyarak sırasıyla ilerler. Tek komutluk açılış sağlığı, bağlam bütçesi (`≤ 45 KB` açılış / `≤ 8 KB` checkpoint), `orchestration-lanes:v1`, arşiv bağlantıları, izlenen gizli dosya kontrolü ve `HEALTH-7D` için `session_audit.py --workspace . --strict`; iş öncesi brif denetimi için `brief_lint.py`; bayt sınırlı JSON okuma için `json_query.py`; çoklu Codex havuzu için `codex_pool.py`; yalnızca-kayıt commit sınırı için `records_commit_guard.py`; hedef bazlı `env`/`impl`/`scope` RET devre kesici için `reject_tracker.py`; yalnızca onaylı bellek/kural bakımı için `/uos-memory` kullan. [Yaşam Döngüsü Kancaları ve Otonom `/goal` Rehberi](examples/autonomous-and-hooks.md#türkçe) sayfasına bak — [`skills/uos-overnight/SKILL.md`](skills/uos-overnight/SKILL.md), Claude Code eklentisiyle otomatik gelen [`hooks/hooks.json`](hooks/hooks.json) (`PreToolUse` gizli dosya/push/kanca yazma koruması ve isteğe bağlı `LANE:` kapısı, `SessionStart` `<untrusted_workspace_state>` sınırı ve `UserPromptSubmit` bağlam eşiği uyarısı), Codex/Antigravity hook şablonları, macOS `caffeinate` + Windows `keep_awake.ps1` ve Claude Desktop (`/desktop`, Remote Control) notlarını içerir.

İstemci belgeleri [Claude Code](https://code.claude.com/docs/en/skills) · [Codex](https://learn.chatgpt.com/docs/build-skills) · [Antigravity](https://antigravity.google/docs/migration/workflows-to-skills/)

## License · Lisans

[MIT](LICENSE)
