# <img src=".claude-plugin/icon.png" width="36" height="36" align="absmiddle" alt="Ultimate Orchestration Skills logo" /> Ultimate Orchestration Skills

[![CI](https://github.com/ahmedkececi/ultimate-orchestration-skills/actions/workflows/ci.yml/badge.svg)](https://github.com/ahmedkececi/ultimate-orchestration-skills/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)
[![Clients](https://img.shields.io/badge/Clients-Claude%20Code%20%7C%20Codex%20%7C%20Antigravity-6366f1)](#choose-a-coordinator)
[![Python 3.9+](https://img.shields.io/badge/Python-3.9%2B-3776ab)](#daily-flow)

[Türkçe](README.tr.md) · [Interactive simulator](https://ahmedkececi.github.io/ultimate-orchestration-skills/) · [Offline demo](examples/first-run.md) · [Live panel](examples/live-panel.md) · [Hooks & overnight](examples/autonomous-and-hooks.md#english) · [Security](SECURITY.md)

Ultimate Orchestration Skills is a set of portable Markdown skills and zero-dependency Python 3.9+ scripts for coordinating coding, reasoning, factual accuracy, knowledge work and review across Claude Code, Codex and Antigravity. Your active session acts as manager: it routes each unit to an authorized model by task profile and live quota headroom, checks each delivery (with a reviewer from another model family when a mistake would be costly), and hands off through `.orchestration/` files when a rolling quota window closes. It runs no daemon, proxy or token vault; you can start with one or two signed-in pools and add more later.

![Ultimate Orchestration Skills terminal demo](assets/demo.gif)

## In use

Open a unit, run its checks on completion, and watch live state in a second terminal:

```sh
scripts=skills/uos-benchmarks/scripts
python3 -I -B "$scripts/unit.py" start --unit api-1 --role coding --unit-size s \
  --target api --owns src/api tests/test_api.py --brief .orchestration/brief.md
```

Close the unit only after the worker delivers and you accept the work.

```sh
python3 -I -B "$scripts/unit.py" finish --unit api-1 --result accepted \
  --check "python3 -B -m unittest tests.test_api"
python3 -I -B "$scripts/panel.py" --workspace . --once --width 80
```

```text
Pools   5h / week   used +reserved   reset / age
claude  +8% other projects  5h [██▒···] 40%+6% 2h/3m  week [█▒····] 20%+2% 3d/3m
codex protected  5h [███·······] 33% ?/3m  week no reading
Running
u3  demo:high  search  11m  reserved 6%/2%  expected 5m  late
Done today
u1  accepted  proven
```

## Quick install
[Start with one message, read links safely and remove UOS](examples/start-remove-safety.md#english)

Pick one option for your client. Each installs the coordinator preset(s), companion skills, and helper scripts.

**Claude Code plugin (no Node.js):**

```text
/plugin install ultimate-orchestration-skills --marketplace ahmedkececi/ultimate-orchestration-skills
```

**Shell installer (no Node.js — Codex, Claude Code, Antigravity):**

The installer uses Python 3 to check the latest GitHub release's SHA-256 before unpacking. Through v4.3.1 it clones the release tag and warns that there is no checksum. Use `--ref main` for the development version.

```sh
curl -fsSL https://raw.githubusercontent.com/ahmedkececi/ultimate-orchestration-skills/main/install.sh | sh -s -- --client codex
# or: --client claude | --client antigravity | --preset sol --with-provider
```

**Skills CLI (`npx skills add`):**

```sh
npx skills add ahmedkececi/ultimate-orchestration-skills --agent codex --copy \
  --skill uos-sol --skill uos-astra --skill uos-overnight \
  --skill uos-memory --skill uos-benchmarks --skill uos-update --skill uos-protect --skill uos-close --skill uos-panel
```

UOS updates itself between sessions and tells you if a step is left for you. Version 4.3.1 and older need `/uos-update` (`$uos-update` in Codex) one last time. Roll back with `install.sh --rollback`. For update options, pre-v3 upgrades and local overrides, see [Workspace files & FAQ](examples/workspace-and-faq.md#updating-installed-skills).

## First run

Open your client in the project root and invoke a coordinator preset (`/uos-opus` in Claude Code, `$uos-sol` in Codex, `/uos-neon` in Antigravity). If `.orchestration/` does not exist yet, the coordinator checks which worker CLIs (`claude`, `codex`, `agy`) are installed and signed in, guides sign-in for the ones you want, and creates `.orchestration/project-profile.md` and `.orchestration/provider-state.json`.

```text
/uos-opus Check my installed CLIs (claude, codex, agy) and sign-in status, guide me through installing or signing in to the ones I want to use, set up .orchestration/ if missing, and wait for me to give you a task to delegate.
```

See [examples/first-run.md](examples/first-run.md) for offline walkthroughs, handoff checkpoints and more prompts.

## Daily flow

All scripts live in `skills/uos-benchmarks/scripts/` (or your installed `uos-benchmarks/scripts/` folder) and run with `python3 -I -B`.

| Command | Purpose | Guide |
| --- | --- | --- |
| `unit.py start / finish / resume` | Open a unit (brief, ownership, lane, reservation), close it with checks/receipt/burn, or resume | [Unit workflow](skills/uos-benchmarks/references/unit-workflow.md) |
| `cloud_unit.py submit / command / status / fetch` | Run an open unit in the provider's cloud and check the changes locally | [Cloud units](skills/uos-benchmarks/references/cloud-units.md) |
| `plan.py --workspace . --units FILE` | Order approved units against a read-only quota snapshot before starting anything | [Planning](skills/uos-benchmarks/references/planning.md) |
| `/uos-panel` · `uos` · `uos t` | Open the panel from the chat (`!uos` in Codex), or from your terminal in the browser (`uos`) or in place (`uos t`) | [Open the panel](examples/live-panel.md#open-it) |
| `panel.py --workspace . [--interval 5] [--once]` | Live tabs for quota, each account, units and spend in a second terminal, with optional notifications | [Live panel](examples/live-panel.md) |
| `web_panel.py --workspace . [--demo]` | Open the panel in a local browser. Use `--demo` for invented data | [Browser panel](examples/live-panel.md#browser-panel) |
| `logins.py --workspace . [--add]` | Find every Claude, Codex and Gemini login on this computer with its quota, and list them in the project | [Quota routing](skills/uos-benchmarks/references/quota-routing.md#route-a-named-codex-account) |
| `spend.py --workspace . [--days 30]` | Add up the tokens in local Claude, Codex and Gemini logs and price them as API calls | [Spend](examples/live-panel.md#spend) |
| `read_quota.py --source all --write` | Refresh Codex logs, Claude OAuth/cache and Antigravity RPC, or `--source manual` for one pool | [Quota routing](skills/uos-benchmarks/references/quota-routing.md) |
| `resolve_lanes.py --workspace . --role ROLE --unit-size SIZE` | Rank authorized lanes with `--difficulty easy`, `--high-stakes`, `--restricted-data`, `--compact` | [Decision fields](skills/uos-benchmarks/references/quota-routing.md#read-the-decision) |
| `receipt.py check / show / run` | Run checks and verify that changed files and tests still match the saved receipt | [Unit workflow](skills/uos-benchmarks/references/unit-workflow.md) |
| `outcomes.py --workspace . record / report` | Record accepted or rejected first deliveries so local results count beside public scores | [Scores & outcomes](skills/uos-benchmarks/references/quota-routing.md#scores-and-outcomes) |
| `shared_quota.py enable / status / map / disable` | Share open quota reservations across projects on the same computer | [Shared reservations](skills/uos-benchmarks/references/quota-routing.md#reserve-capacity-and-record-burn) |
| `shared_quota.py link` · `team_work.py join / status` | Share one subscription between computers, or see who works on which files, through a folder you already sync | [Shared work](skills/uos-benchmarks/references/shared-work.md) |
| `connect_ai.py add / trial / run` | Connect a model that speaks the Anthropic Messages or OpenAI Responses API, with a spending limit | [Connect a model](skills/uos-benchmarks/references/connect-ai.md) |
| `session_audit.py --workspace . --strict [--autonomous]` | Check budgets, lock, quota readiness, overnight plan (`--autonomous-plan`) and closing time | [Hooks & overnight](examples/autonomous-and-hooks.md#english) |
| `manager_lock.py status / claim / heartbeat / release` | Guard a workspace against two managers running at once | [Workspace & FAQ](examples/workspace-and-faq.md#workspace-files) |
| `/uos-benchmarks` · `refresh.py --preview` | Refresh workspace model scores on demand and preview routing changes before saving | [Collection guide](skills/uos-benchmarks/references/collection.md) |
| `/uos-protect` · `/uos-close` · `/uos-overnight` · `/uos-memory` | Protect or close a pool, run an approved overnight queue, or audit rules/memory with approval | [Hooks & overnight](examples/autonomous-and-hooks.md#english) |

- **Units (`unit.py start / finish / resume`):** `start` validates the brief, target and `--owns` paths, picks a lane and reserves quota; `finish` runs `--check` commands, writes a receipt, records burn and outcomes, and frees the reservation. `resume` shows a fresh session what is running, proven, or waiting next ([unit workflow](skills/uos-benchmarks/references/unit-workflow.md)).
- **Planning (`plan.py`):** Checks which approved units fit before the next quota reset without starting or reserving anything ([planning guide](skills/uos-benchmarks/references/planning.md)).
- **Live panel (`panel.py`):** Shows the quota of all accounts together, one tab per provider with each account in its own color, units with changed files and proof, and what your tokens would cost as API calls. Notifications on macOS, Windows and Linux are off until you press `n`. It uses no model (`--once`, `--ascii`, `--no-color`, `--lang tr`) ([live panel](examples/live-panel.md)).
- **Easy and high-stakes work:** Start only when `decision.can_start` is true. Use `--difficulty easy` only for clear specs, cheap checks and nothing sensitive (never auth, security, live data, migrations or restricted decisions); use `--high-stakes` to require independent cross-family review ([routing decisions](skills/uos-benchmarks/references/quota-routing.md#read-the-decision)).
- **Shared quota between projects:** `shared_quota.py enable` tracks reservations in one private file on your machine so two projects cannot both spend the remaining capacity of a subscription ([quota routing](skills/uos-benchmarks/references/quota-routing.md#reserve-capacity-and-record-burn)).
- **Accounts per project:** `accounts.py` records which Claude or Gemini login a project uses and keeps its quota apart. List up to five of your own accounts per provider and `unit.py start` moves on to the next one when the quota runs short ([project accounts](skills/uos-benchmarks/references/accounts.md)).
- **Optional hook and approval gate:** `orchestration_hook.py` blocks `git push`, secret/key paths and hook edits, and asks before publish, merge, deploy, live database, message, spend and recursive delete outside regenerated folders (including MCP tools), deferring them to the Morning Queue during `AUTONOMOUS ACTIVE` ([hooks guide](examples/autonomous-and-hooks.md#english), [Security](SECURITY.md)).
- **Night readiness:** Run `session_audit.py --workspace . --autonomous --strict --autonomous-plan <plan.md> --end-time <ISO>` before `/uos-overnight` to check quota readiness, lock, plan, and closing time ([hooks & overnight](examples/autonomous-and-hooks.md#english), [`uos-overnight`](skills/uos-overnight/SKILL.md)).

## Choose a coordinator

| Preset | Command | Client & Model | When to pick | Project location |
| --- | --- | --- | --- | --- |
| [Astra](skills/uos-astra/) | `$uos-astra` | Codex (`gpt-6.3-astra`, medium) | Higher Codex coordinator reasoning when ChatGPT/Codex allowance is plentiful | `.agents/skills/` |
| [Sol](skills/uos-sol/) | `$uos-sol` | Codex (`gpt-6.2-sol`, xhigh) | Quota-conscious Codex coordinator | `.agents/skills/` |
| [Neon](skills/uos-neon/) | `/uos-neon` | Antigravity (`gemini-4-neon`, high / Orchestrator) | Antigravity main loop with Native Swarm, PDF/media intake and Codex + Claude workers | `.agents/skills/` |
| [Mythos/Fable](skills/uos-fable/) | `/uos-fable` | Claude Code (`Mythos` or `Fable`) | Frontier Claude coordinator with scarce allowance; offloads routine execution | `.claude/skills/` |
| [Opus](skills/uos-opus/) | `/uos-opus` | Claude Code (`Claude Opus 5.6`, high/xhigh) | Everyday Claude Code coordinator, or failover when Mythos/Fable allowance is spent | `.claude/skills/` |

## What is measured and what is not

File size, token use and subscription quota are three different things (file bytes are not tokens):

- **File size (measured, 2026-12-27):** Upfront skill text load is **87.2–87.9% fewer bytes** at session start across the five coordinator presets. Method: UTF-8 byte count of `SKILL.md` versus `SKILL.md` plus on-demand `references/*.md` in `skills/uos-{astra,fable,neon,opus,sol}/`, checked by [`tests/test_matrix.py`](tests/test_matrix.py) and matched in [`docs/index.html`](docs/index.html).
- **Decisions (measured, 2026-12-27):** On 28 written situations, Sol made the expected choice in 80 of 84 answers with UOS and 72 of 84 without, Astra in 81 and 71. The gain is in the cases that depend on UOS rules. In the other 19 there was none, and UOS added about 19,000 input tokens per decision ([method and limits](evals/README.md#result-of-27-december-2026)).
- **Token use (not measured here):** This repository does not hold a measured percentage of session token savings. Any token numbers shown in the [interactive simulator](https://ahmedkececi.github.io/ultimate-orchestration-skills/) are modeled estimates that depend on task mix and effort.
- **Subscription quota (not measured here):** Rolling five-hour and weekly limits depend on subscription tier and model weight, not raw token counts. This repository does not hold a measured percentage of quota savings; cold-start burn rates in `resolve_lanes.py` and runway figures in the simulator are estimates until calibrated with your own runs.

## Safety

- **No daemon, proxy or token vault:** Native CLIs (`claude`, `codex`, `agy`) keep their own sign-ins and sandboxes. Helpers run under `python3 -I -B` with standard-library code only.
- **Boundaries:** Restricted data stays on explicitly authorized lanes; the presets forbid workers to push, publish, touch live databases, send messages or spend money. The optional hook catches common command forms and is not a sandbox ([Security](SECURITY.md)).
- **Workspace `.gitignore`:** Commit `project-profile.md`, `orchestration-checkpoint.md`, `orchestration-ledger.md`, `backlog.md`, `target-rejects.json`, `lane-outcomes.json` and `model-measurements.md`. Keep machine-local files ignored (full table in [Workspace files & FAQ](examples/workspace-and-faq.md#workspace-files)):

```gitignore
# Local account quota readings, single-manager lock, caches, units, autonomous plans, and prune backups
.orchestration/provider-state.json
.orchestration/units.jsonl
.orchestration/cloud-units.json
.orchestration/receipts/
.orchestration/manager-lock.json
.orchestration/.*.lock
.orchestration/manager-claims/
.orchestration/update-check.json
.orchestration/session-stamp.json
.orchestration/pool-limits.json
.orchestration/closing-times.json
.orchestration/team-work.json
.orchestration/ai-connections.json
.orchestration/ai-spend.json
.orchestration/scheduled-check.json
.orchestration/correction-signal.json
.orchestration/stop-reminders/
.orchestration/autonomous-*.md
.orchestration/pending-backups/
.orchestration/memory-audit/
# Optional: ignore if these hold machine-local account folders
.orchestration/codex-pool.json
.orchestration/accounts.json
```

## Links

- [Türkçe README](README.tr.md) · [Interactive simulator](https://ahmedkececi.github.io/ultimate-orchestration-skills/) · [Offline demo](examples/first-run.md) · [Live panel](examples/live-panel.md) · [Hooks & overnight guide](examples/autonomous-and-hooks.md#english) · [Workspace files, comparison & FAQ](examples/workspace-and-faq.md#english)
- [Unit workflow](skills/uos-benchmarks/references/unit-workflow.md) · [Planning](skills/uos-benchmarks/references/planning.md) · [Quota routing](skills/uos-benchmarks/references/quota-routing.md) · [Bundled measurements](skills/uos-benchmarks/references/model-measurements.md) · [Add a provider](skills/uos-add-provider/)
- [Security](SECURITY.md) · [Contributing](CONTRIBUTING.md) · [Changelog](CHANGELOG.md) · [MIT License](LICENSE)
- Client skill docs: [Claude Code](https://code.claude.com/docs/en/skills) · [Codex](https://learn.chatgpt.com/docs/build-skills) · [Antigravity](https://antigravity.google/docs/migration/workflows-to-skills/)
