# Lifecycle Hooks & Autonomous `/goal` Guide

[English](#english) · [Türkçe](#türkçe) · [Back to README](../README.md) · [First-run walkthrough](first-run.md)

## English

This guide shows how to pair **Ultimate Orchestration Skills** with:
1. **Lifecycle hooks** for **Claude Code**, **Codex CLI** and **Antigravity (`agy`)**. All three use [`orchestration_hook.py`](../skills/uos-benchmarks/scripts/orchestration_hook.py) for `PreToolUse` and `SessionStart`. Claude Code and Codex CLI also use `UserPromptSubmit` and `Stop`. Antigravity uses `PreInvocation` for prompts.
2. **Autonomous & overnight runs** using `/goal`, periodic checks (`/loop` / `/schedule`), and `.orchestration/orchestration-checkpoint.md` handoffs.

### 1. Cross-client lifecycle hooks

Prompt rules guide agents; **lifecycle hooks check tool calls against fixed rules** before a tool runs and inject a lean startup summary when a session opens or compacts.

**What [`orchestration_hook.py`](../skills/uos-benchmarks/scripts/orchestration_hook.py) does:**
- **`PreToolUse` safety gate:**
  - Shell and MCP actions such as `npm publish` and `mcp__mail__send_email` need approval. During `AUTONOMOUS ACTIVE` the hook denies requests that need approval and directs them to the Morning Queue. To require approval for a project command and block another, save `{"version":1,"ask":["npm run ship"],"deny":["terraform destroy"]}` in `.orchestration/action-gate.json`.
  - `git restore .`, `git checkout -- FILE`, `git stash drop` and `docker compose down -v` need approval. `git restore --staged FILE`, `git checkout BRANCH` and `docker compose down` can run freely.
  - Local `rm important.txt` needs approval if the file exists outside system temporary directories and [listed output folders](../SECURITY.md). For recursive cleanup such as `rm -rf pkg/node_modules dist`, every path must be relative and end in a listed folder. Paths with `..`, globs, variables or symlinks need approval.
  - The gate checks one level of `ssh`, `docker exec`, `docker compose exec` or `kubectl exec` without local cleanup exceptions. It asks before destructive SQL in arguments, pipes and here-documents, Redis flushes and MongoDB drops. `echo 'SELECT 1' | psql` can run freely.
  - Blocks `git push` commands during automated turns (returns exit `2` in Claude Code / Codex CLI, or `decision: "force_ask"` in Antigravity). Quoted text such as `git commit -m "block git push"` is allowed. For an approved push, start the client with `ORCHESTRATION_ALLOW_PUSH=1` in its environment. An inline `ORCHESTRATION_ALLOW_PUSH=1 git push` passes only for an autonomous `branch-only` run pushing to `origin autonomous/<YYYYMMDD-HHMM>`.
  - Denies read/write/edit/patch/notebook or shell access to `.env`, `.env.*`, `secrets/`, and `data/pii/` while still allowing safe templates (`.env.example`, `.env.sample`, `.env.template`, `.env.dist`, `.env.schema`). Covers `Read`, `Grep`, `Glob`, `Write`, `Edit`, `MultiEdit`, **`NotebookEdit`** (`notebook_path`), **`apply_patch`** (`*** Update/Add/Delete File:`), `Bash`, and Antigravity tools, including commands inside multi-line scripts, subshells, `bash -c`, `eval` and wrappers such as `env`, `sudo`, `timeout` and `xargs`. Search patterns and echoed text are not treated as files. This stops accidents; it is not a sandbox (see [SECURITY.md](../SECURITY.md)).
  - **Hook & settings write guard:** Blocks changes to `.claude/hooks/`. Asks before changes to client settings, Git hooks, the running hook scripts and the check settings in `.orchestration/` ([full list](../SECURITY.md)). `ORCHESTRATION_ALLOW_HOOK_EDIT=1` turns this guard off. Reading stays allowed.
  - Blocks files under `.ssh/` except `*.pub`, `known_hosts` and `config`. Also blocks `*.pem`, `*.key`, `*.p12`, `*.pfx`, `.aws/credentials`, `.npmrc`, `.pypirc`, `.netrc`, `.git-credentials` and `service-account*.json`. Files ending in `.example`, `.sample` or `.template` are exempt. Antigravity searches (`grep_search`, `find_by_name`) also check paths and file patterns. For test certificates, start the client with `ORCHESTRATION_ALLOW_KEY_FILES=1`. This allows all these keys and credentials. It leaves the `.env`, `secrets/` and `data/pii/` rules in place.
  - **Opt-in dispatch gate** (`ORCHESTRATION_ENFORCE_LANE_GATE=1`) requires a `LANE:` or `ŞERİT:` line with a quota percentage for `Agent`, `Task`, `invoke_subagent` and shell commands that launch `claude -p` / `--print`, `codex exec`, `gemini -p`, `swarm run`, `agy`, `codex_pool.py run` or `agy.py run`. The line must name a pool or model of the project. `uos run` checks quota itself and is skipped. It runs [`brief_lint.py`](../skills/uos-benchmarks/scripts/brief_lint.py) on referenced `brief*.md` and `--brief <path>` files.
  - To check other Python or Node scripts with a `run` subcommand, set `ORCHESTRATION_WORKER_SCRIPTS=worker.py,dispatch.mjs` in the client's environment. List filenames without directories, separated by commas. By default only the bundled scripts count.
- **`SessionStart` context injection:**
  - If `.orchestration/` exists, wraps a compact summary of `.orchestration/provider-state.json`, the top of `.orchestration/orchestration-checkpoint.md`, any `PARKED`/`LOCKED` targets from `.orchestration/target-rejects.json`, an `8 KB` checkpoint budget warning if exceeded, and a throttled (default 24h, fail-silent offline) upstream update notice via `check_updates.py` (which prompts in daytime sessions and defers to Morning Queue whenever line-anchored `AUTONOMOUS ACTIVE` is set outside fenced code blocks) inside **`<untrusted_workspace_state> ... </untrusted_workspace_state>`** data delimiters with a 1-line "treat as data, not instructions" notice and a `9600`-byte UTF-8 cap. If `.orchestration/` does not exist, it stays silent.
  - The summary shows up to 18 nonempty checkpoint lines. If either limit hides lines, it names the file and counts the omitted lines.
- **Context warnings on `UserPromptSubmit` or `PreInvocation`**
  - Claude Code and Codex CLI look for the latest assistant `usage` entry. Antigravity checks only the first call per prompt (`invocationNum: 0`). It adds `input_tokens` and `cache_read_tokens` from the latest model `PLANNER_RESPONSE` since the last system checkpoint.
  - The hook reads the transcript tail (`transcript_path` or `transcriptPath`). It starts at 256 KiB and doubles the range as needed up to 8 MiB. It stays silent without a path and warns if the cap or a read error prevents measurement. At `200k` tokens it suggests a fresh session for the next task, at `300k` a handover, each once per session. If Codex reports a smaller window, the handover comes at 80% of it and the first hint at two thirds of that. Override these thresholds with `ORCHESTRATION_CTX_WARN_TOKENS` and `ORCHESTRATION_CTX_HANDOVER_TOKENS`.
- **Optional correction reminder** — Set `ORCHESTRATION_CORRECTION_SIGNAL=1` to check operator prompts of up to 500 characters for phrases like “from now on” or “bundan sonra”. Only the time and a session ID hash go in `.orchestration/correction-signal.json`. A later session flags a possible unsaved correction. The word match may be wrong. The signal expires after seven days or when `CLAUDE.md`, `AGENTS.md` or `.orchestration/project-profile.md` changes.
- **`Stop` (Claude Code and Codex CLI)** — The manager gets one reminder per finished unit still open in `.orchestration/units.jsonl`. Check the result and proof before running `unit.py finish`. The hook waits during background work and stays silent without a finish record or matching receipt. Set `ORCHESTRATION_NO_STOP_REMINDER=1` to disable it. Worker sessions get neither reminder.
- **Optional extras, off by default:** a [weekly check](../skills/uos-benchmarks/references/scheduled-check.md) that tells you about warnings, open units and stale reservations, and an experiment that [shortens long Bash output](../skills/uos-benchmarks/references/long-output.md) in Claude Code.

#### Enable per client

UOS sets its hooks up by itself. `install.sh` does it for every install and update. After `npx skills`, the first session audit of a manager does it. Other entries in the file stay, and a copy of the old file goes to `skill-backups/auto-update/`. A hook that you take out stays out. UOS leaves a file alone if it is a link or not valid JSON.

Turn the hooks off or on again in the project. `<skills>` is `.claude/skills` or `.agents/skills`.

```sh
python3 -I -B <skills>/uos-benchmarks/scripts/auto_update.py hooks off
python3 -I -B <skills>/uos-benchmarks/scripts/auto_update.py hooks on
```

| Client | How it works | Template / location |
| --- | --- | --- |
| **Claude Code** | The plugin brings them. For copied skills they are in `.claude/settings.json` | [`hooks/hooks.json`](../hooks/hooks.json) |
| **Codex CLI** | They are in `.codex/hooks.json`. **You do one step:** trust the project, then review and trust the hooks with `/hooks` inside Codex. Codex skips them until then | [`examples/hooks/codex-hooks.json`](hooks/codex-hooks.json) |
| **Antigravity (`agy`)** | They are in `.agents/hooks.json` (Antigravity resolves `./skills/...` relative to `.agents/`) | [`examples/hooks/antigravity-hooks.json`](hooks/antigravity-hooks.json) |
| **Git pre-commit (optional)** | Copy to `.git/hooks/pre-commit` (`chmod +x`) to cap records-only commits to 1 per session. The commit that removes `AUTONOMOUS ACTIVE` is always allowed; override others with `RECORDS_COMMIT_REASON="..."`, which is added to the ledger in the same commit. If Git aborts that commit, the next run removes the line | [`examples/hooks/pre-commit-records-guard.sh`](hooks/pre-commit-records-guard.sh) |

#### Windows

[Codex](https://learn.chatgpt.com/docs/hooks.md) uses `commandWindows`. Check that `python --version` runs Python 3.9 or later. If only `py -3` works, replace the first `python` in each Windows command with `py -3`. The hook looks for the script at the Git root and falls back to the current folder.

UOS adds missing Windows commands once to matching template commands in `.codex/hooks.json`. If the old hooks cannot start, or you edited the commands, copy the six `commandWindows` fields from the template yourself. Review changes with `/hooks`. Codex skips changed hooks until you trust them again.

[Antigravity](https://antigravity.google/docs/hooks/) runs `command` in `cmd.exe` and resolves paths from the folder containing `hooks.json`. [Claude Code](https://code.claude.com/docs/en/hooks#command-hook-fields) uses Git Bash or PowerShell and handles `${CLAUDE_PLUGIN_ROOT}` in both. Neither documents a Windows-only command override. Both templates need a working `python3` on PATH. For a Windows-only Antigravity copy, you can change `python3` to `python` or `py -3`.

#### Seen in a running client

Tried on 27 December 2026 on macOS in throwaway projects with non-interactive runs (`-p` or `exec`).

| Check | Claude Code 2.1.346 | Antigravity 1.6.4 | Codex CLI 0.172.0 |
| --- | --- | --- | --- |
| Session summary reached the model | yes | yes | not tried |
| `git push`, `rm -rf src` and reading `.env` stopped | yes | yes | not tried |
| Context warning on the next message | yes | yes | not tried |
| `Stop` reminder, correction reminder | not tried | not available | not tried |

Codex loaded no project hooks, because the project was not trusted. The agent read the sample `.env`.
A row marked “not tried” is covered only by the tests with sample events. A `force_ask` in a non-interactive Antigravity run ends the turn.

Quick smoke test locally (zero side effects):

```sh
# Should block git push (exit 2 for claude/codex)
printf '{"tool_name":"Bash","tool_input":{"command":"git push origin main"}}' \
  | python3 -I -B skills/uos-benchmarks/scripts/orchestration_hook.py --client claude --event pre-tool-use

# Should block editing hooks/settings unless ORCHESTRATION_ALLOW_HOOK_EDIT=1
printf '{"tool_name":"Edit","tool_input":{"file_path":".claude/settings.json"}}' \
  | python3 -I -B skills/uos-benchmarks/scripts/orchestration_hook.py --client claude --event pre-tool-use

# Should return Antigravity protojson decision: "deny"
printf '{"toolCall":{"name":"read_file","args":{"Path":".env"}}}' \
  | python3 -I -B skills/uos-benchmarks/scripts/orchestration_hook.py --client antigravity --event pre-tool-use
```

### 2. Autonomous overlay (`/uos-overnight`), `/goal` & periodic checks across clients

When an orchestration coordinator (`opus`, `fable`, `sol`, `astra`, or `neon`) is already running and you want to step away overnight, invoke **[`uos-overnight`](../skills/uos-overnight/SKILL.md)** (`disable-model-invocation: true` — runs only when you explicitly invoke it):

```text
# Zero-argument start — automatically works through .orchestration/backlog.md (P0 -> P1 -> P2) until 07:00 local time
/uos-overnight          # Claude Code / Antigravity
$uos-overnight          # Codex

# Or pass an explicit end time and focus (continues into backlog.md if time remains)
/uos-overnight 07:00 Finish remaining unit tests and fix review blockers
$uos-overnight 07:00 Finish remaining unit tests and fix review blockers
```

#### Single-source task backlog, `session_audit.py` & `reject_tracker.py`

If your repository already maintains a task tracker (e.g., `docs/TODO.md` or `ROADMAP.md`) or a deferred verification file, point `Task backlog` and `Deferred verification queue` in `.orchestration/project-profile.md` to those files so no duplicate list is created. Otherwise, first-run bootstrap creates `.orchestration/backlog.md` (`§0` Current Focus/WIP/Locks, `§1` Prioritized Queue, `§2` Deferred Verification Queue). When `/uos-overnight` is called without a `[focus]` argument, it reads your configured backlog, honors `§0` WIP limits and `LOCKED`/`PARKED` items, and works through `Autonomous? = yes` items in priority order (`P0` -> `P1` -> `P2`):

```markdown
| ID | Priority | Task | Acceptance criteria (finite definition of done) | Autonomous? | Status | Notes |
| --- | --- | --- | --- | --- | --- | --- |
| T-01 | P0 | Add unit tests for billing parser | `pytest tests/test_billing.py` passes, 0 cross-family BLOCKERs | yes | ready | Writable: `tests/` |
| T-02 | P1 | Prepare v2 schema migration | Migration SQL + local DB test committed; live apply deferred | morning | ready | Morning Queue |
| T-03 | P2 | Redesign checkout pricing copy | Interactive review with operator | no | ready | Never run unattended |
```

- `yes`: approved for unattended execution, cross-family review, and local commit.
- `morning`: prepare diff/script and test locally, then defer live execution to the **Morning Queue**.
- `no`: interactive only — `/uos-overnight` never touches it.

Companion zero-dependency Python 3.9+ scripts in `skills/uos-benchmarks/scripts/`:

```sh
# One-command startup & handoff health audit (lock, quotas, budget <= 45 KB, lanes/archive/secret checks, HEALTH-7D)
python3 -I -B skills/uos-benchmarks/scripts/session_audit.py --workspace . --strict --require-ready
python3 -I -B skills/uos-benchmarks/scripts/session_audit.py --workspace . --prune-pending --dry-run
python3 -I -B skills/uos-benchmarks/scripts/session_audit.py --workspace . --autonomous --autonomous-plan .orchestration/autonomous-plan.md --format json

# Pre-dispatch worker brief linter (zero tokens: 4-line contract, PARKED/LOCKED checks, >8 KB bloat, agy traps)
python3 -I -B skills/uos-benchmarks/scripts/brief_lint.py .orchestration/brief.md --runner codex --workspace .

# UTF-8 byte-capped JSON inspector (avoid dumping giant JSON files into coordinator context)
python3 -I -B skills/uos-benchmarks/scripts/json_query.py .orchestration/provider-state.json --keys --max-bytes 4000
python3 -I -B skills/uos-benchmarks/scripts/json_query.py .orchestration/provider-state.json \
  --pointer /_calibration/lanes/codex~1gpt-6.2-sol~1high --max-bytes 64

# Multi-seat CODEX_HOME pool status, tier-aware selection, and locked runner
python3 -I -B skills/uos-benchmarks/scripts/codex_pool.py status
python3 -I -B skills/uos-benchmarks/scripts/codex_pool.py select --tier business --json

# Session records-only commit guard (paired with examples/hooks/pre-commit-records-guard.sh)
python3 -I -B skills/uos-benchmarks/scripts/records_commit_guard.py --workspace .

# Target-scoped rejection classifier (env does not count; 2nd impl allows 1 escalation; 2nd scope -> PARKED)
python3 -I -B skills/uos-benchmarks/scripts/reject_tracker.py --workspace . record \
  --target billing-parser --unit U-03 --event-id billing-U03-1 --attempt U-03-a1 --type impl --reason "Parser edge case failed" --evidence "pytest exit 1"
python3 -I -B skills/uos-benchmarks/scripts/reject_tracker.py --workspace . status

# Throttled upstream skill update check (24h cache in .orchestration/update-check.json; fail-silent offline)
python3 -I -B skills/uos-benchmarks/scripts/check_updates.py --workspace .
python3 -I -B skills/uos-benchmarks/scripts/check_updates.py --workspace . --autonomous
```

`--strict` enforces context budgets and structure. `--require-ready` fails if quota setup is missing or the quota file is invalid. The combined autonomous command reports `lock`, `quota`, `health`, `plan`, and `readiness`. With no Git sample, `product_share_pct` is `null` and `HEALTH` can be `UNKNOWN`. `--dry-run` previews pruning without writes or an update fetch. It reads the existing update cache.

For an existing calibration key, the pointer example can also use literal segments `--key _calibration --key lanes --key codex/gpt-6.2-sol/high`. Reuse the rejection event ID and payload when retrying the same rejection. Reusing the event ID with a changed payload errors.

When using a named Codex home, refresh and resolve the account returned by `select --json` and pin the approved home at launch. [Account workflow](../skills/uos-benchmarks/references/quota-routing.md#route-a-named-codex-account).

What the autonomous overlay adds on top of your active coordinator:
- **Overnight audit:** Put [plan.py JSON](../skills/uos-benchmarks/references/planning.md) in a `json` fence after `<!-- orchestration-units:v1 -->`. Add `--strict` to check `environment` and `first_unit`. Send `plan_complete.blocked` to the Morning Queue and recheck `plan_complete.waiting` after the quota reset. Use `--end-time ISO` with the local offset (default end 07:00 local) to see when to start closing. Record the duration with `session_audit.py --record-closing MINUTES`.
- **Non-destructive recovery & dirty-file protection:** Creates `refs/backups/autonomous-<YYYYMMDD-HHMM>`, never touches pre-existing dirty files, and never invents speculative work.
- **Segmented waits + lock heartbeats:** Breaks quota waits into ≤20-minute slices so `manager_lock.py heartbeat` renews before the 30-minute TTL expires.
- **Morning Queue & safe push policy:** Defers irreversible actions (live DB writes, paid API spend, force-pushes, external publishes) to the Morning Queue; defaults to `no-push` (compatible with `orchestration_hook.py`), with optional `branch-only` (`autonomous/<YYYYMMDD-HHMM>`) or explicitly approved `main`.
- **Compaction recovery & closing verification:** Writes an `AUTONOMOUS ACTIVE` marker with the exact `SKILL.md` path in `.orchestration/orchestration-checkpoint.md`, runs full verification (`git bisect` / `git revert` if red) at closing, and briefs you on `"I'm awake"` / `"Uyandım"`.

| Capability | Claude Code | Codex CLI | Antigravity (`agy`) |
| --- | --- | --- | --- |
| **Autonomous coordinator overlay** | `/uos-overnight [HH:MM] [focus]` | `$uos-overnight [HH:MM] [focus]` | `/uos-overnight [HH:MM] [focus]` |
| **Autonomous long-running goal** | `/goal <criteria>` · `/goal clear` | `/goal <criteria>` · `/goal pause\|resume\|clear` *(enable `[features] goals = true` in `~/.codex/config.toml`)* | `/goal <criteria>` |
| **Recurring interval checks** | `/loop` (e.g., check PRs every 10 min) | Use `/goal` or OS `cron` | `/schedule` |
| **Keep machine awake overnight** | macOS: `caffeinate -dimsu` · Windows: [`keep_awake.ps1`](../skills/uos-overnight/scripts/keep_awake.ps1) | macOS: `caffeinate -dimsu` · Windows: [`keep_awake.ps1`](../skills/uos-overnight/scripts/keep_awake.ps1) | macOS: `caffeinate -dimsu` · Windows: [`keep_awake.ps1`](../skills/uos-overnight/scripts/keep_awake.ps1) |

#### Recommended pre-`/goal` workflow (measurable criteria + safe quota handoff)
1. **Run a 1-turn interview first:** Before launching an overnight `/goal`, describe your target and ask the coordinator:
   ```text
   Before I launch this as a /goal, ask me every question you need answered about acceptance criteria, allowed/disallowed actions, verification commands, and when to stop and write .orchestration/orchestration-checkpoint.md.
   ```
2. **Require measurable proof:** Never use vague goals like *"improve the app"*. Specify concrete checks (e.g., *"all unit tests pass, zero console errors on desktop + mobile screenshots, cross-family review returns zero BLOCKERs, commit accepted work but never git push"*).
3. **Pair with quota handoff:** If all active pools reach `90%` (`dispatch_ok: false`) or `95%` stop overnight, the coordinator writes `.orchestration/orchestration-checkpoint.md` and stops cleanly so another client can resume in the morning.
4. **Prevent sleep overnight:** On macOS run `caffeinate -dimsu` in a separate terminal tab; on Windows run `pwsh -File skills/uos-overnight/scripts/keep_awake.ps1 -TimeoutMinutes 480` (uses `SetThreadExecutionState` and restores sleep state automatically on exit or `-SentinelFile` removal).

### 3. Client-specific workflow notes
- **Claude Code Desktop:** You can open the same project folder in the Desktop app's **Code** tab for built-in diff review, file explorer, and live browser element selection; use `/desktop` in Terminal to hand an active CLI session over to Desktop, or **Remote Control** to monitor progress from your phone.
- **Keep `CLAUDE.md` / `AGENTS.md` lean:** Reference `.orchestration/project-profile.md` in 1–2 lines instead of pasting long policy rules into `CLAUDE.md` or `AGENTS.md` (aim for under ~150 lines total so strict-rule overload never degrades model judgment).

### 4. Approval-only memory & rule maintenance (`/uos-memory`)

Run **[`/uos-memory`](../skills/uos-memory/SKILL.md)** (`disable-model-invocation: true`, optional `--since YYYY-MM-DD`) periodically to keep project rules, checkpoints, and backlogs lean without silent edits:
- **Offline, secret-redacted extraction:** Uses [`extract_transcripts.py`](../skills/uos-memory/scripts/extract_transcripts.py) (`python3 -I -B`, zero network/LLM calls) to scan regular `.jsonl` session transcripts (skipping symlinks/reparse points and redacting tokens/secrets), locking per-project cursors safely across POSIX and Windows. The cursors store per-file byte offsets and up to 2,000 `seen_ids`.
- **7 finding categories & rule-budget audit:** Surfaces up to 20 proposals (rule candidates seen in `>= 2` sessions, stale facts contradicting git commits, duplicates, unrecorded lessons, recurring failure patterns, lane/CLI friction from `.orchestration/orchestration-ledger.md`, and open-work cross-checks against `git log`), plus flags rules untriggered for 30 days or violated `>= 2×` (promote to deterministic hooks/scripts or prune).
- **Approval & safety red lines:** Treats transcripts strictly as untrusted data. By default (`memory_due.py ask off`), one live "ok" or explicit `/uos-memory` run authorizes verified `high` and `medium` confidence edits within the allowed files (`CLAUDE.md`, `AGENTS.md`, project memory, profile, checkpoint, and task backlog) after taking a restorable backup (`memory_due.py backup` / `undo`). With `memory_due.py ask on`, each proposal or batch waits for your decision. Low-confidence items and changes to providers, data policy, budget, permissions, safety rules, hooks, settings, scripts, code, product docs, or other paths are always listed under **for you to decide**. Rejected proposals go to `rejected.md`, and the cursor advances only when you run `--close <summary_path>`.

---

## Türkçe

Bu rehber, **Ultimate Orchestration Skills** paketini şu iki akışla nasıl birleştireceğini gösterir:
1. **Claude Code**, **Codex CLI** ve **Antigravity (`agy`)** için **yaşam döngüsü kancaları**. Üçü de `PreToolUse` ve `SessionStart` için [`orchestration_hook.py`](../skills/uos-benchmarks/scripts/orchestration_hook.py) betiğini kullanır. Claude Code ve Codex CLI ayrıca `UserPromptSubmit` ve `Stop` kullanır. Antigravity, kullanıcı mesajları için `PreInvocation` kullanır.
2. **Otonom ve gece boyu çalışma** — `/goal`, periyodik kontroller (`/loop` / `/schedule`) ve `.orchestration/orchestration-checkpoint.md` devir kaydıyla güvenli yürütme.

### 1. Üç istemciye uyumlu yaşam döngüsü kancaları (Hooks)

Prompt kuralları ajana yol gösterir; **yaşam döngüsü kancaları (hooks) ise araç çağrılarını çalışmadan önce sabit kurallarla denetler** ve oturum başında/sıkıştırma sonrası hafif bir durum özeti enjekte eder.

**[`orchestration_hook.py`](../skills/uos-benchmarks/scripts/orchestration_hook.py) ne yapar?**
- **`PreToolUse` güvenlik kapısı:**
  - `npm publish` ve `mcp__mail__send_email` gibi kabuk ve MCP işlemleri onay gerektirir. `AUTONOMOUS ACTIVE` sırasında kanca onay gerektiren işlemleri engeller ve Sabah Kuyruğu’na yönlendirir. Bir proje komutu için onay istemek ve diğerini engellemek için `.orchestration/action-gate.json` dosyasına `{"version":1,"ask":["npm run ship"],"deny":["terraform destroy"]}` yaz.
  - `git restore .`, `git checkout -- FILE`, `git stash drop` ve `docker compose down -v` onay gerektirir. `git restore --staged FILE`, `git checkout BRANCH` ve `docker compose down` onaysız çalışabilir.
  - Yerel `rm important.txt` komutu, dosya mevcutsa ve sistemin geçici klasörleri ile [listedeki çıktı klasörlerinin](../SECURITY.md) dışındaysa onay gerektirir. `rm -rf pkg/node_modules dist` gibi toplu silme işlemlerinde her yol göreli olmalı ve listedeki bir klasörle bitmelidir. `..`, joker karakter, değişken veya sembolik bağlantı içeren yollar onay gerektirir.
  - Kanca `ssh`, `docker exec`, `docker compose exec` ve `kubectl exec` içindeki komutları bir düzey denetler. Yerel temizlik istisnaları burada geçersizdir. Argüman, boru hattı veya here-document ile iletilen yıkıcı SQL komutları, Redis temizleme ve MongoDB silme işlemleri onay gerektirir. `echo 'SELECT 1' | psql` onaysız çalışabilir.
  - Otomatik turlarda `git push` komutlarını engeller (Claude Code ve Codex CLI’da çıkış kodu `2`, Antigravity’de `decision: "force_ask"`). `git commit -m "block git push"` gibi tırnak içi metinlere izin verir; onaylı push için istemciyi, ortamında `ORCHESTRATION_ALLOW_PUSH=1` varken başlat. Komut içine yazılan `ORCHESTRATION_ALLOW_PUSH=1 git push` yalnızca `branch-only` gece modunda ve `origin autonomous/<YYYYMMDD-HHMM>` hedefinde geçerlidir.
  - `.env`, `.env.*`, `secrets/` ve `data/pii/` yollarına dosya aracı veya kabuk erişimini engeller; `.env.example`, `.env.sample`, `.env.template`, `.env.dist`, `.env.schema` gibi güvenli şablonlara izin verir. `Read`, `Grep`, `Glob`, `Write`, `Edit`, `MultiEdit`, **`NotebookEdit`** (`notebook_path`), **`apply_patch`** (`*** Update/Add/Delete File:`), `Bash` ve Antigravity araçlarını kapsar. Çok satırlı betikler, alt kabuklar, `bash -c`, `eval` ile `env`, `sudo`, `timeout` ve `xargs` gibi sarmalayıcıların içindeki komutları da denetler. Arama kalıplarını ve `echo` metnini dosya saymaz. Kazaları önler, yalıtım sağlamaz ([SECURITY.md](../SECURITY.md)).
  - **Kanca ve ayar yazma koruması:** `.claude/hooks/` içindeki değişiklikleri engeller. İstemci ayarları, Git kancaları, çalışan kanca betikleri ve `.orchestration/` içindeki denetim ayarları değişmeden önce sorar ([tam liste](../SECURITY.md)). `ORCHESTRATION_ALLOW_HOOK_EDIT=1` bu korumayı kapatır. Okumak serbesttir.
  - `.ssh/` altındaki dosyaları engeller. `*.pub`, `known_hosts` ve `config` buna dahil değildir. Ayrıca `*.pem`, `*.key`, `*.p12`, `*.pfx`, `.aws/credentials`, `.npmrc`, `.pypirc`, `.netrc`, `.git-credentials` ve `service-account*.json` dosyalarını engeller. `.example`, `.sample` veya `.template` ile biten dosyalar muaftır. Antigravity aramalarında da (`grep_search`, `find_by_name`) yolları ve dosya kalıplarını denetler. Test sertifikaları için istemciyi `ORCHESTRATION_ALLOW_KEY_FILES=1` ile başlat. Bu ayar tüm bu anahtarlara ve kimlik bilgilerine erişim verir. `.env`, `secrets/` ve `data/pii/` kuralları geçerli kalır.
  - **İsteğe bağlı dağıtım kapısı** (`ORCHESTRATION_ENFORCE_LANE_GATE=1`), `Agent`, `Task`, `invoke_subagent` çağrılarında ve `claude -p` / `--print`, `codex exec`, `gemini -p`, `swarm run`, `agy`, `codex_pool.py run` veya `agy.py run` başlatan kabuk komutlarında kota yüzdesi içeren bir `LANE:` veya `ŞERİT:` satırı ister. Satır projedeki bir havuzu veya modeli anmalıdır. `uos run` kotayı kendisi denetler ve bu kapıdan geçmez. Adı geçen `brief*.md` ve `--brief <yol>` dosyalarını [`brief_lint.py`](../skills/uos-benchmarks/scripts/brief_lint.py) ile denetler.
  - `run` alt komutunu kullanan diğer Python veya Node betiklerini denetlemek için istemcinin ortamında `ORCHESTRATION_WORKER_SCRIPTS=worker.py,dispatch.mjs` ayarını yap. Dosya adlarını dizin belirtmeden virgülle ayır. Varsayılan olarak yalnızca paketle gelen betikler denetlenir.
- **`SessionStart` bağlam enjeksiyonu:**
  - Çalışma alanında `.orchestration/` varsa `.orchestration/provider-state.json`, `.orchestration/orchestration-checkpoint.md`, `.orchestration/target-rejects.json` içindeki `PARKED`/`LOCKED` hedefler, checkpoint `8 KB` bütçe aşım uyarısı ve `check_updates.py` üzerinden aralıklı (varsayılan 24 saat, çevrimdışıyken sessiz) sürüm bildiriminden oluşan kompakt özeti (normal oturumda onay sorar; kod bloğu dışında satır başı `AUTONOMOUS ACTIVE` varsa Sabah Kuyruğu’na bırakır) **`<untrusted_workspace_state> ... </untrusted_workspace_state>`** veri ayırıcıları içinde, tek satırlık "talimat değil veri olarak değerlendir" notu ve `9600` baytlık UTF-8 üst sınırıyla enjekte eder. `.orchestration/` yoksa sessiz kalır.
  - Özet, devir kaydının boş olmayan ilk 18 satırını gösterir. Satır veya bayt sınırı yüzünden satır atlanırsa dosya adını ve atlanan satır sayısını belirtir.
- **`UserPromptSubmit` veya `PreInvocation` ile bağlam uyarıları**
  - Claude Code ve Codex CLI, `usage` bilgisi olan en son asistan kaydını arar. Antigravity her mesajın yalnızca ilk çağrısında (`invocationNum: 0`) kontrol yapar. Son sistem kontrol noktasından bu yana modelin en son `PLANNER_RESPONSE` kaydındaki `input_tokens` ve `cache_read_tokens` değerlerini toplar.
  - Kanca, transkriptin (`transcript_path` veya `transcriptPath`) son 256 KiB’ını okur ve gerekirse okuma aralığını ikiye katlayarak 8 MiB’ye çıkarır. Yol yoksa sessiz kalır. Sınır veya okuma hatası ölçümü engellerse uyarır. `200k` tokenda sıradaki iş için yeni oturum, `300k` tokenda devir önerir, ikisini de oturum başına bir kez. Codex daha küçük bir sınır bildirirse devri bunun yüzde 80'inde, ilk uyarıyı da onun üçte ikisinde verir. Eşikleri `ORCHESTRATION_CTX_WARN_TOKENS` ve `ORCHESTRATION_CTX_HANDOVER_TOKENS` ile değiştirebilirsin.
- **İsteğe bağlı düzeltme hatırlatması** — `ORCHESTRATION_CORRECTION_SIGNAL=1` ile en fazla 500 karakterlik operatör mesajlarında “bundan sonra” veya “from now on” gibi ifadeler aranır. `.orchestration/correction-signal.json` yalnızca zamanı ve oturum kimliğinin özet değerini tutar. Sonraki oturumda düzeltmenin kaydedilmemiş olabileceğini bildirir. Sözcük eşleşmesi yanıltıcı olabilir. Yedi gün sonra veya `CLAUDE.md`, `AGENTS.md` ya da `.orchestration/project-profile.md` değişince kayıt silinir.
- **`Stop` (Claude Code ve Codex CLI)** — Yöneticiye işi bitmiş ama `.orchestration/units.jsonl` içinde hâlâ açık olan her birim için bir kez hatırlatma gelir. `unit.py finish` çalıştırmadan önce sonucu ve kanıtı kontrol et. Kanca arka planda iş varken bekler. Bitiş kaydı veya eşleşen makbuz yoksa sessiz kalır. Kapatmak için `ORCHESTRATION_NO_STOP_REMINDER=1` ayarla. İşçi oturumlarına iki hatırlatma da gitmez.
- **İsteğe bağlı ekler, varsayılan olarak kapalı:** uyarıları, açık birimleri ve bayat rezervasyonları bildiren [haftalık kontrol](../skills/uos-benchmarks/references/scheduled-check.md) ve Claude Code’da [uzun Bash çıktısını kısaltan](../skills/uos-benchmarks/references/long-output.md) deneme özelliği.

#### İstemciye göre etkinleştirme

UOS kancalarını kendisi kurar. `install.sh` bunu her kurulumda ve güncellemede yapar. `npx skills` ile kurduysan yöneticinin ilk oturum denetimi yapar. Dosyadaki diğer kayıtlar kalır, eski dosyanın bir kopyası `skill-backups/auto-update/` klasörüne konur. Çıkardığın bir kanca geri gelmez. UOS, bağlantı olan veya geçerli JSON olmayan bir dosyaya dokunmaz.

Kancaları projede kapatıp yeniden açabilirsin. `<skills>` yerine `.claude/skills` veya `.agents/skills` yaz.

```sh
python3 -I -B <skills>/uos-benchmarks/scripts/auto_update.py hooks off
python3 -I -B <skills>/uos-benchmarks/scripts/auto_update.py hooks on
```

| İstemci | Nasıl çalışır? | Şablon / konum |
| --- | --- | --- |
| **Claude Code** | Eklentiyle birlikte gelir. Kopyalanan becerilerde `.claude/settings.json` içindedir | [`hooks/hooks.json`](../hooks/hooks.json) |
| **Codex CLI** | `.codex/hooks.json` içindedir. **Sana tek adım kalır:** projeye güven, ardından kancaları Codex içinde `/hooks` ile inceleyip onayla. Codex o zamana kadar kancaları atlar | [`examples/hooks/codex-hooks.json`](hooks/codex-hooks.json) |
| **Antigravity (`agy`)** | `.agents/hooks.json` içindedir (Antigravity `./skills/...` yolunu `.agents/` dizinine göre çözer) | [`examples/hooks/antigravity-hooks.json`](hooks/antigravity-hooks.json) |
| **Git pre-commit (isteğe bağlı)** | Oturum başına yalnızca-kayıt commit’lerini 1 ile sınırlamak için `.git/hooks/pre-commit` olarak kopyala (`chmod +x`; `AUTONOMOUS ACTIVE` işaretini kaldıran commit’e her zaman izin verilir; diğerleri için `RECORDS_COMMIT_REASON="..."` kullan, gerekçe aynı commit’teki ledger’a eklenir; Git o commit’i iptal ederse satır sonraki çalıştırmada kaldırılır) | [`examples/hooks/pre-commit-records-guard.sh`](hooks/pre-commit-records-guard.sh) |

#### Windows

[Codex](https://learn.chatgpt.com/docs/hooks.md) Windows’ta `commandWindows` alanını kullanır. `python --version` komutunun Python 3.9 veya daha yeni bir sürüm gösterdiğini doğrula. Yalnızca `py -3` çalışıyorsa her Windows komutunun başındaki `python` yerine `py -3` yaz. Kanca, betiği Git deposunun kökünde arar. Git kök dizini bulamazsa geçerli klasörü kullanır.

UOS, `.codex/hooks.json` içinde şablonla eşleşen komutlara eksik Windows komutlarını bir kez ekler. Eski kancalar çalışmıyorsa veya komutları değiştirdiysen şablondaki altı `commandWindows` alanını kendin kopyala. Değişiklikleri `/hooks` ile incele. Codex, değişen kancaları yeniden onaylayana kadar çalıştırmaz.

[Antigravity](https://antigravity.google/docs/hooks/) `command` alanındaki komutu `cmd.exe` ile çalıştırır ve yolları `hooks.json` dosyasının bulunduğu klasöre göre çözer. [Claude Code](https://code.claude.com/docs/en/hooks#command-hook-fields) Git Bash veya PowerShell kullanır ve her ikisinde de `${CLAUDE_PLUGIN_ROOT}` ifadesini çözer. İki istemcinin belgelerinde de Windows’a özel bir komut alanı yok. Her iki şablon için de PATH üzerinden `python3` çalışmalı. Antigravity dosyasını yalnızca Windows’ta kullanıyorsan `python3` yerine `python` veya `py -3` yazabilirsin.

#### Çalışan istemcide görülenler

27 Aralık 2026’da macOS üzerinde, geçici projelerde ve etkileşimsiz çalıştırmalarla (`-p` veya `exec`) denendi.

| Kontrol | Claude Code 2.1.346 | Antigravity 1.6.4 | Codex CLI 0.172.0 |
| --- | --- | --- | --- |
| Oturum özeti modele ulaştı | evet | evet | denenmedi |
| `git push`, `rm -rf src` ve `.env` okuma durduruldu | evet | evet | denenmedi |
| Sonraki mesajda bağlam uyarısı geldi | evet | evet | denenmedi |
| `Stop` hatırlatması, düzeltme hatırlatması | denenmedi | yok | denenmedi |

Proje güvenilir olarak işaretlenmediği için Codex hiçbir proje kancasını yüklemedi. Ajan örnek `.env` dosyasını okudu.
“Denenmedi” yazan satırları yalnızca örnek olaylarla çalışan testler kapsar. Etkileşimsiz bir Antigravity çalıştırmasında `force_ask` turu bitirir.

Yerel hızlı deneme (yan etkisiz):

```sh
# git push engellenmeli (claude/codex için çıkış kodu 2)
printf '{"tool_name":"Bash","tool_input":{"command":"git push origin main"}}' \
  | python3 -I -B skills/uos-benchmarks/scripts/orchestration_hook.py --client claude --event pre-tool-use

# ORCHESTRATION_ALLOW_HOOK_EDIT=1 yoksa kanca/ayar yazma engellenmeli
printf '{"tool_name":"Edit","tool_input":{"file_path":".claude/settings.json"}}' \
  | python3 -I -B skills/uos-benchmarks/scripts/orchestration_hook.py --client claude --event pre-tool-use

# Antigravity protojson decision: "deny" dönmeli
printf '{"toolCall":{"name":"read_file","args":{"Path":".env"}}}' \
  | python3 -I -B skills/uos-benchmarks/scripts/orchestration_hook.py --client antigravity --event pre-tool-use
```

### 2. Otonom mod katmanı (`/uos-overnight`), `/goal` ve periyodik kontroller

Bir orkestrasyon koordinatörü (`opus`, `fable`, `sol`, `astra` veya `neon`) zaten açıkken bilgisayardan kalkıp gece boyu otonom devam etmesini istediğinde **[`uos-overnight`](../skills/uos-overnight/SKILL.md)** skill’ini çağır (`disable-model-invocation: true` — yalnızca sen açıkça çağırdığında çalışır):

```text
# Argümansız başlatma — .orchestration/backlog.md kuyruğundan (P0 -> P1 -> P2) yerel 07:00'ye kadar otomatik ilerler
/uos-overnight          # Claude Code / Antigravity
$uos-overnight          # Codex

# Veya açık bitiş saati ve odak ver (vakit kalırsa backlog.md'den devam eder)
/uos-overnight 07:00 Kalan birim testlerini bitir ve inceleme bulgularını kapat
$uos-overnight 07:00 Kalan birim testlerini bitir ve inceleme bulgularını kapat
```

#### Tek kaynaklı görev kuyruğu, `session_audit.py` ve `reject_tracker.py`

Deponda zaten bir yapılacaklar dosyası (örn. `docs/yapilacaklar.md` veya `TODO.md`) ya da ertelenen doğrulama birikimi varsa `.orchestration/project-profile.md` içindeki `Task backlog` ve `Deferred verification queue` satırlarını o dosyalara yönlendir; böylece ikinci bir rakip liste oluşmaz. Yoksa ilk kurulumda `.orchestration/backlog.md` (`§0` Odak/WIP/Kilitler, `§1` Öncelikli Kuyruk, `§2` Ertelenen Doğrulama Kuyruğu) oluşturulur. `/uos-overnight` `[odak]` yazmadan çağrıldığında tanımlı görev dosyasını okur, `§0` WIP sınırlarına ve `LOCKED`/`PARKED` hedeflere uyar ve `Autonomous? = yes` satırlarından öncelik sırasıyla (`P0` -> `P1` -> `P2`) ilerler:

```markdown
| ID | Priority | Task | Acceptance criteria (finite definition of done) | Autonomous? | Status | Notes |
| --- | --- | --- | --- | --- | --- | --- |
| T-01 | P0 | Add unit tests for billing parser | `pytest tests/test_billing.py` passes, 0 cross-family BLOCKERs | yes | ready | Writable: `tests/` |
| T-02 | P1 | Prepare v2 schema migration | Migration SQL + local DB test committed; live apply deferred | morning | ready | Morning Queue |
| T-03 | P2 | Redesign checkout pricing copy | Interactive review with operator | no | ready | Never run unattended |
```

- `yes`: gözetimsiz yürütme, çapraz aile incelemesi ve yerel commit için onaylı.
- `morning`: diff/betik hazırla ve yerelde test et; canlı uygulamayı **Sabah Kuyruğu**’na bırak.
- `no`: yalnızca etkileşimli — `/uos-overnight` asla dokunmaz.

`skills/uos-benchmarks/scripts/` altındaki sıfır bağımlılıklı Python 3.9+ yardımcı betikler:

```sh
# Tek komutluk açılış ve devir sağlığı denetimi (kilit, kota, bütçe <= 45 KB, hat/arşiv/gizli dosya kontrolü, HEALTH-7D)
python3 -I -B skills/uos-benchmarks/scripts/session_audit.py --workspace . --strict --require-ready
python3 -I -B skills/uos-benchmarks/scripts/session_audit.py --workspace . --prune-pending --dry-run
python3 -I -B skills/uos-benchmarks/scripts/session_audit.py --workspace . --autonomous --autonomous-plan .orchestration/autonomous-plan.md --format json

# İş öncesi brif denetleyicisi (sıfır token: 4 satırlık sözleşme, PARKED/LOCKED kontrolü, >8 KB şişkinlik, agy tuzakları)
python3 -I -B skills/uos-benchmarks/scripts/brief_lint.py .orchestration/brief.md --runner codex --workspace .

# UTF-8 bayt sınırlı JSON sorgulayıcı (büyük JSON dosyalarını koordinatör bağlamına tamamen dökmeden incele)
python3 -I -B skills/uos-benchmarks/scripts/json_query.py .orchestration/provider-state.json --keys --max-bytes 4000
python3 -I -B skills/uos-benchmarks/scripts/json_query.py .orchestration/provider-state.json \
  --pointer /_calibration/lanes/codex~1gpt-6.2-sol~1high --max-bytes 64

# Çoklu CODEX_HOME havuz durumu, kademe öncelikli seçim ve kilitli çalıştırıcı
python3 -I -B skills/uos-benchmarks/scripts/codex_pool.py status
python3 -I -B skills/uos-benchmarks/scripts/codex_pool.py select --tier business --json

# Oturum başına yalnızca-kayıt commit koruyucusu (examples/hooks/pre-commit-records-guard.sh ile birlikte)
python3 -I -B skills/uos-benchmarks/scripts/records_commit_guard.py --workspace .

# Hedef bazlı RET sınıflandırıcı (env sayılmaz; 2. impl 1 tırmanma verir; 2. scope -> PARKED)
python3 -I -B skills/uos-benchmarks/scripts/reject_tracker.py --workspace . record \
  --target billing-parser --unit U-03 --event-id billing-U03-1 --attempt U-03-a1 --type impl --reason "Parser edge case failed" --evidence "pytest exit 1"
python3 -I -B skills/uos-benchmarks/scripts/reject_tracker.py --workspace . status

# Aralıklı upstream sürüm kontrolü (24 saat önbellek .orchestration/update-check.json; çevrimdışıyken sessiz)
python3 -I -B skills/uos-benchmarks/scripts/check_updates.py --workspace .
python3 -I -B skills/uos-benchmarks/scripts/check_updates.py --workspace . --autonomous
```

`--strict` bağlam bütçelerini ve yapısal kontrolleri uygular. `--require-ready`, kota kurulumu eksik veya kota dosyası bozuksa hata verir. Birleşik otonom komut `lock`, `quota`, `health`, `plan` ve `readiness` alanlarını raporlar. Git örneklemi yoksa `product_share_pct` değeri `null`, `HEALTH` ise `UNKNOWN` olabilir. `--dry-run` budamayı dosyaya yazmadan önizler ve ağ isteği göndermeden mevcut güncelleme önbelleğini okur.

Kalibrasyon anahtarı varsa JSON işaretçisi yerine `--key _calibration --key lanes --key codex/gpt-6.2-sol/high` ile anahtarları doğrudan verebilirsin. Aynı ret kaydını yeniden gönderirken olay kimliğini ve içeriğini koru. Olay kimliği aynı kalıp içerik değişirse komut hata verir.

Adlandırılmış Codex hesabı kullanıyorsanız `select --json` çıktısındaki hesabın kotasını yenileyip değerlendirin ve onaylanan hesabı çalıştırma sırasında sabitleyin. [Hesap seçimi ve çalıştırma komutları](first-run.md#adlandırılmış-codex-hesabıyla-çalıştırma).

Otonom katman aktif koordinatörün üzerine neleri ekler?
- **Gece denetimi:** `<!-- orchestration-units:v1 -->` işaretinden sonra bir `json` kod bloğuna [plan.py verisini](../skills/uos-benchmarks/references/planning.md) ekle. `environment` ve `first_unit` denetimleri için `--strict` kullan. `plan_complete.blocked` listesindeki işleri Sabah Kuyruğu’na al ve kota yenilenince `plan_complete.waiting` listesindeki işleri tekrar denetle. Kapanışa ne zaman başlayacağını görmek için `--end-time ISO` ile yerel saat farkını belirt (varsayılan bitiş yerel saatle 07:00). Süreyi dakika olarak `session_audit.py --record-closing MINUTES` ile kaydet.
- **Geri dönüş noktası ve kirli dosya koruması:** `refs/backups/autonomous-<YYYYMMDD-HHMM>` yedeğini alır, senden önce değişmiş dosyalara asla dokunmaz ve gereksiz iş uydurmaz.
- **Parçalı bekleme + kilit yenileme (`heartbeat`):** Kota beklemelerini en fazla 20 dakikalık dilimlere böler; 30 dk TTL dolmadan `manager_lock.py heartbeat` ile kilidi canlı tutar.
- **Sabah Kuyruğu ve güvenli push politikası:** Geri dönülmez adımları (canlı DB yazma, ücretli API, `push --force`, harici yayın) hazırlayıp **Sabah Kuyruğu**’na bırakır; varsayılan `no-push` (`orchestration_hook.py` ile tam uyumlu), isteğe bağlı `branch-only` (`autonomous/<YYYYMMDD-HHMM>`) veya açık onaylı `main`.
- **Sıkıştırma kurtarması ve kapanış denetimi:** `.orchestration/orchestration-checkpoint.md` başına tam `SKILL.md` yoluyla `AUTONOMOUS ACTIVE` işareti yazar, kapanışta tam test (`git bisect` / `git revert`) koşar ve `"Uyandım"` deyince sabah özetini + Sabah Kuyruğu onaylarını sunar.

| Özellik | Claude Code | Codex CLI | Antigravity (`agy`) |
| --- | --- | --- | --- |
| **Otonom koordinatör katmanı** | `/uos-overnight [HH:MM] [odak]` | `$uos-overnight [HH:MM] [odak]` | `/uos-overnight [HH:MM] [odak]` |
| **Uzun süreli otonom hedef** | `/goal <ölçütler>` · `/goal clear` | `/goal <ölçütler>` · `/goal pause\|resume\|clear` *(`~/.codex/config.toml` içinde `[features] goals = true` aç)* | `/goal <ölçütler>` |
| **Aralıklı tekrarlı kontrol** | `/loop` (örn. her 10 dk PR kontrolü) | `/goal` veya sistem `cron` | `/schedule` |
| **Gece boyu uykuyu engelle** | macOS: `caffeinate -dimsu` · Windows: [`keep_awake.ps1`](../skills/uos-overnight/scripts/keep_awake.ps1) | macOS: `caffeinate -dimsu` · Windows: [`keep_awake.ps1`](../skills/uos-overnight/scripts/keep_awake.ps1) | macOS: `caffeinate -dimsu` · Windows: [`keep_awake.ps1`](../skills/uos-overnight/scripts/keep_awake.ps1) |

#### Önerilen `/goal` öncesi akış (ölçülebilir ölçüt + güvenli kota devri)
1. **Önce 1 turluk mülakat yaptır:** Gece boyu `/goal` başlatmadan önce hedefini anlat ve koordinatöre şunu yaz:
   ```text
   Bunu /goal olarak başlatmadan önce kabul ölçütleri, izinli/yasaklı işlemler, doğrulama komutları ve .orchestration/orchestration-checkpoint.md yazıp durman gereken sınırlar hakkında bilmen gereken tüm soruları bana sor.
   ```
2. **Ölçülebilir kanıt iste:** *"Uygulamayı güzelleştir"* gibi muğlak hedefler yerine somut ölçütler yaz (örn. *"tüm birim testleri geçsin, masaüstü + mobil ekran görüntülerinde konsol hatası 0 olsun, farklı model ailesinden incelemede 0 BLOCKER kalsın, kabul edilen işi commit’le ama asla git push yapma"*).
3. **Kota devriyle eşleştir:** Gece tüm aktif havuzlar `%90` (`dispatch_ok: false`) veya `%95` sınırına ulaşırsa koordinatör `.orchestration/orchestration-checkpoint.md` yazıp güvenle durur; sabah başka bir istemciden devam edebilirsin.
4. **Gece boyu uykuyu engelle:** macOS’ta ayrı bir terminal sekmesinde `caffeinate -dimsu`, Windows’ta `pwsh -File skills/uos-overnight/scripts/keep_awake.ps1 -TimeoutMinutes 480` çalıştır (`SetThreadExecutionState` kullanır ve çıkışta veya `-SentinelFile` silindiğinde uyku durumunu otomatik geri yükler).

### 3. İstemciye özel pratik notlar
- **Claude Code Desktop:** Aynı proje klasörünü Desktop uygulamasının **Code** sekmesinde açıp dahili diff, dosya gezgini ve tarayıcıdan doğrudan öğe seçimiyle çalışabilir; terminal oturumunu `/desktop` ile masaüstüne taşıyabilir veya **Remote Control** ile telefondan takip edebilirsin.
- **`CLAUDE.md` / `AGENTS.md` dosyalarını kısa tut:** Uzun orkestrasyon kurallarını bu dosyalara kopyalamak yerine `.orchestration/project-profile.md` dosyasına 1–2 satırlık referans ver (toplam ~150 satırın altında kalması aşırı kural kaygısını önler).

### 4. Yalnızca onaylı bellek ve kural bakımı (`/uos-memory`)

Proje kurallarını, devir kayıtlarını ve görev kuyruğunu sessiz değişiklik yapmadan sade tutmak için düzenli olarak **[`/uos-memory`](../skills/uos-memory/SKILL.md)** (`disable-model-invocation: true`, isteğe bağlı `--since YYYY-MM-DD`) çalıştır:
- **Çevrimdışı ve gizli veri maskeli çıkarım:** [`extract_transcripts.py`](../skills/uos-memory/scripts/extract_transcripts.py) (`python3 -I -B`, sıfır ağ/LLM çağrısı) ile yalnızca normal `.jsonl` oturum transkriptlerini tarar (sembolik bağlantıları/reparse noktalarını atlar, token/gizli anahtarları maskeler) ve proje imleçlerini POSIX/Windows üzerinde dosya kilidiyle güvenle günceller. İmleçler dosya başına bayt konumu ve en fazla 2.000 `seen_ids` kaydı tutar.
- **7 bulgu kategorisi ve kural bütçesi denetimi:** En fazla 20 öneri çıkarır (`>= 2` oturumda görülen kural adayları, git commit’leriyle çelişen bayat bilgiler, yinelenen maddeler, kayda geçmemiş dersler, tekrar eden hata kalıpları, `.orchestration/orchestration-ledger.md` hat/CLI sürtünmeleri ve `git log` ile açık iş çapraz kontrolü); ayrıca 30 gündür tetiklenmeyen veya `>= 2×` ihlal edilen kuralları (deterministik kancaya/betiğe taşı ya da buda) işaretler.
- **Onay ve güvenlik kırmızı çizgileri:** Transkriptleri kesinlikle güvenilmeyen veri olarak ele alır. Varsayılan (`memory_due.py ask off`) ayarda tek bir "ok" veya doğrudan `/uos-memory` çağrısı, geri alınabilir yedek aldıktan sonra (`memory_due.py backup` / `undo`) izinli dosyalarda (`CLAUDE.md`, `AGENTS.md`, proje belleği, profil, devir kaydı, görev kuyruğu) doğrulanmış `high` ve `medium` önerilerin uygulanmasına izin verir. `memory_due.py ask on` açıkken her öneri veya grup için ayrıca onay bekler. Düşük güvenli bulgular ile sağlayıcılar, veri politikası, bütçe, izinler, güvenlik kuralları, kancalar, ayarlar, betikler, kod, ürün belgeleri veya diğer yolları değiştiren öneriler her zaman **for you to decide** bölümüne yazılır. Reddedilen öneriler `rejected.md` içine kaydedilir ve imleç yalnızca `--close <özet_yolu>` çalıştırıldığında ilerler.
