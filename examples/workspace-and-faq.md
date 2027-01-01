# Workspace Files, Updates, Comparison & FAQ

[English](#english) · [Türkçe](#türkçe) · [README](../README.md) · [Türkçe README](../README.tr.md) · [First-run walkthrough](first-run.md)

## English

### Updating installed skills

`install.sh`, `/uos-update` and the update check follow the latest published GitHub release. The installer uses curl or wget and Python 3 to verify the archive's SHA-256 before unpacking. Through v4.3.1 it clones the tag and warns that there is no checksum. For later releases, missing files or a failed check stop the install. Use `--ref main` for development or `--ref TAG` for a specific tag. Both clone directly without checking release assets.

- **By itself (default after v4.3.1):** A new release is downloaded in the background and installed when the next session starts. Its signature must match the key in the version you have. It waits while a manager session, a unit or unattended work is open in any project that uses this install. The old files go to `skill-backups/`, and if the new version does not run, the old one comes back. Afterwards the manager tells you what is new and, if something is left for you, each step. See `auto_update.py status`. Turn it off with `auto_update.py off` or `ORCHESTRATION_NO_AUTO_UPDATE=1`.
  - It does not touch files that you changed by hand, linked folders or linked Git worktrees. Then it says why, and you use `/uos-update`. It needs `sh` and `ssh-keygen`. On Windows both come with Git for Windows.
  - It adds new UOS reminders to `.codex/hooks.json` and `.agents/hooks.json`, once, if UOS hooks are already there, and keeps a copy. Codex asks you to approve them in `/hooks`.
  - Without a session hook, the update happens when `session_audit.py` runs.
  - Version 4.3.1 and older cannot do this. Run `/uos-update` one last time.
- **In chat:** Run `/uos-update` in Claude Code or Antigravity, or `$uos-update` in Codex. It detects installed skill folders (or the Claude Code plugin), previews changes and backups under `skill-backups/` (`--dry-run`), asks for approval, updates without touching `.orchestration/`, and verifies the helper scripts. *(Separate from `uos-benchmarks`, which refreshes model benchmarks.)*
- **Throttled update check:** `SessionStart` and `session_audit.py` run `check_updates.py` at most once every 24 hours, cached in `.orchestration/update-check.json` and fail-silent offline. Override the interval with `ORCHESTRATION_UPDATE_INTERVAL_HOURS` or disable it with `ORCHESTRATION_NO_UPDATE_CHECK=1`. The check starts once `.orchestration/` exists. This also stops automatic updates.
- **Claude Code native plugin:** Turn on auto-update once: `/plugin`, Marketplaces, `ultimate-orchestration-skills`. Claude Code then updates it from the `main` branch, without the signature check above. By hand: run `/plugin marketplace update ahmedkececi/ultimate-orchestration-skills`, then `/plugin update ultimate-orchestration-skills`.
- **Shell installer (`install.sh`):** Re-run `install.sh` (or `npx skills add`). `install.sh` stages and applies changes as a transaction and stores replaced folders in `skill-backups/by-target/<destination-name>/<backup-group>/<skill>/` beside the destination, outside the skills directory. Use `--dry-run` to preview, `--dir <path>` (or `--target <path>`) to choose the destination, and `--rollback [skill]` to restore the latest backup after saving the current copy first:
  ```sh
  curl -fsSL https://raw.githubusercontent.com/ahmedkececi/ultimate-orchestration-skills/main/install.sh | sh -s -- --rollback --dir <skills-dir>
  # or from a local clone:
  sh install.sh --rollback --dir <skills-dir>
  ```
- **Update-safe local overrides:** Keep project-specific skill notes in `.orchestration/skill-local/<skill>.md` so upstream updates leave them untouched (`session_audit.py` reports active overrides).
- **Updating to v3 from an older version:** Run the existing `/update-ultimate-orchestration-skills` command. It moves an `install.sh` or `npx skills` install to the `uos-` names and keeps old hook paths working. Do not use `npx skills update` for this step because it looks up skills by folder name and cannot follow a rename. If you never installed the update skill, remove the old folders with `npx skills remove` and install the `uos-` names.

### CLI install and sign-in reference

Your coordinator checks installed CLIs on first run, or you can check and sign in beforehand in your terminal (never paste tokens into chat):

```sh
# 1. Check installed binaries and sign-in status
command -v claude codex agy
CI=true claude auth status --text
codex login status
agy --help

# 2. Install only the CLIs you plan to use
npm install -g @anthropic-ai/claude-code                             # Claude Code
npm install -g @openai/codex                                         # Codex
curl -fsSL https://antigravity.google/cli/install.sh | bash          # Antigravity (macOS/Linux)
# Windows PowerShell: irm https://antigravity.google/cli/install.ps1 | iex

# 3. Sign in interactively in your terminal
claude             # then run /login (or: claude auth login)
codex login        # or: codex login --device-auth
agy auth login     # or launch: agy (use --no-browser over SSH)
```

### How this compares to frameworks and proxies

| Approach | Built for | Trade-off compared to Ultimate Orchestration Skills |
| --- | --- | --- |
| **Agent frameworks** (`LangGraph`, `CrewAI`) | Custom multi-agent backend apps | Requires SDKs, orchestration code, state storage and API keys instead of running inside existing Claude Code, Codex or Antigravity CLI sessions. |
| **Local AI gateways / proxies** (`OmniRoute`, `LiteLLM`) | Unifying API keys and OAuth tokens behind a local HTTP proxy with `429` failover | Runs a local daemon, routes CLI traffic through a proxy/token store, and swaps raw HTTP requests reactively on `429` rather than keeping native CLI tools, proactive subscription thresholds, benchmark-profile routing, cross-family review, and file-based handoffs. |
| **Hosted API routers** (`OpenRouter`) | Pay-per-token cloud API routing | Optimizes metered per-token API calls rather than rolling 5-hour/weekly subscription windows, native CLI agents, or cross-family verification. |
| **Single-client subagents** (default `Claude Code` / `Codex`) | Parallel work within one provider pool | Shares one quota pool and usually reviews with the same model family; stalls when that pool reaches its cap. |
| **Ultimate Orchestration Skills** | Daily engineering across existing subscriptions | No daemon, proxy or token vault; native CLI sessions (`claude`, `codex`, `agy`) keep their own sign-ins and sandboxes, while units are scoped by writable paths, routed by task profile and live quota headroom (90% move / 95% stop), verified across model families, and handed off through `.orchestration/` files. |

Portable Markdown skills also work with other Agent Skills clients (Cursor, Windsurf, OpenCode, OMP).

### Refreshing model data and adding a provider

- **Refresh benchmarks:** Run `/uos-benchmarks` in Claude Code or Antigravity (`$uos-benchmarks` in Codex). With no model name, it lists verified releases newer than the reference models and asks which to add (reporting any incomplete catalog coverage). With a model name (for example `/uos-benchmarks Claude Opus 4.8`), it checks that model regardless of release date. Verified results merge into `.orchestration/model-measurements.md`, with `-` for any unverified test. Run `refresh.py --preview` to see which routing recommendations an import would change before writing. See [model-measurements.md](../skills/uos-benchmarks/references/model-measurements.md) and [collection.md](../skills/uos-benchmarks/references/collection.md).
- **Add a provider:** Install [uos-add-provider](../skills/uos-add-provider/) (`--with-provider` in `install.sh` or `--skill uos-add-provider` in `npx skills add`) and run `/uos-add-provider PROVIDER` (`$uos-add-provider PROVIDER` in Codex). Provider catalog sources and setup details are saved in `.orchestration/provider-catalogs.json`; `.orchestration/project-profile.md` still governs which runners can receive work.

### Workspace files

All runtime files live under `.orchestration/`:

| File | Git status | Purpose |
| --- | --- | --- |
| `.orchestration/project-profile.md` | **Commit** | Authorized runners, data policy, writable paths, budget, verification commands, and configurable `Task backlog` / `Deferred verification queue` paths (no secret values) |
| `.orchestration/backlog.md` | **Commit** | Default single-source task queue (`§0` WIP/locks, `§1` `P0`→`P2` with `Autonomous?` opt-in, `§2` deferred verification); skipped if `project-profile.md` points to an existing repo tracker |
| `.orchestration/target-rejects.json` | **Commit** | Target-scoped rejection classifier and circuit breaker (`reject_tracker.py`: `env` / `impl` / `scope`, `PARKED` / `LOCKED` states) |
| `.orchestration/model-measurements.md` | **Commit** | Verified benchmark snapshot refreshed for this workspace |
| `.orchestration/provider-catalogs.json` | **Commit** | Registered provider catalog sources added via `uos-add-provider` |
| `.orchestration/lane-outcomes.json` | **Commit** | First-delivery results per lane (`outcomes.py`), counted beside public scores. `lane-outcome-details.json` holds the pool and corrections |
| `.orchestration/action-gate.json` | **Commit** | Optional project-specific `ask` / `deny` command and tool rules for `orchestration_hook.py` |
| `.orchestration/skill-local/` | **Commit** | Update-safe repo-local overrides (`.orchestration/skill-local/<skill>.md`) that survive upstream updates |
| `.orchestration/archive/` | **Commit** | Lossless archive for completed checkpoint, backlog, and verification entries referenced by links |
| `.orchestration/decisions/` | **Commit** | [Project decisions](../skills/uos-close/references/records.md#decisions) and their reasons, read only when needed |
| `.orchestration/sources/` | **Commit** | [Links and short summaries](../skills/uos-close/references/records.md#sources) saved on request, read only when needed |
| `.orchestration/orchestration-checkpoint.md` | **Commit** (recommended so handoff history survives across clients; ignore only if you keep handoffs local) | Active session handoff state; the coordinator commits it before a handover |
| `.orchestration/orchestration-ledger.md` | **Commit** (recommended; ignore only if you keep handoffs local) | Sanitized routing history |
| `.orchestration/provider-state.json` | **Ignore** | Local account quota readings, reset windows, pending unit snapshots (`_pending`), and EWMA burn history (`_calibration`) |
| `.orchestration/units.jsonl` | **Ignore** | Local unit lifecycle log written by `unit.py` (omits briefs and check output) |
| `.orchestration/cloud-units.json` | **Ignore** | Local cloud task IDs, result branches and unit states |
| `.orchestration/receipts/` | **Ignore** | Local check receipts written by `receipt.py` / `unit.py finish` |
| `.orchestration/manager-lock.json` | **Ignore** | Local single-manager claim/lock (`manager_lock.py`) preventing concurrent coordinators |
| `.orchestration/manager-claims/` | **Ignore** (ignores itself) | Private per-session claim files read by `manager_lock.py` |
| `.orchestration/update-check.json` | **Ignore** | Local throttled upstream release check cache (`check_updates.py`, 24h cooldown) |
| `.orchestration/session-stamp.json` | **Ignore** | Local session `HEAD` stamp written by `session_audit.py` for `records_commit_guard.py` |
| `.orchestration/pool-limits.json` | **Ignore** | Pools protected with `/uos-protect` or closed with `/uos-close`, with optional end time |
| `.orchestration/closing-times.json` | **Ignore** | Recorded autonomous closing durations (`session_audit.py --record-closing`) |
| `.orchestration/team-work.json` | **Ignore** | Your name and the synced team folder on this computer (`team_work.py`) |
| `.orchestration/ai-connections.json`, `.orchestration/ai-spend.json` | **Ignore** | Connected models with the name of the key variable (never the key), and their estimated spending (`connect_ai.py`) |
| `.orchestration/scheduled-check.json` | **Ignore** | Counts from the last scheduled check (`session_audit.py --scheduled`) |
| `.orchestration/correction-signal.json`, `.orchestration/stop-reminders/` | **Ignore** | Times and markers for the reminders of `orchestration_hook.py`, without message text |
| `.orchestration/autonomous-*.md` | **Ignore** | Local overnight autonomous plans and scratch notes |
| `.orchestration/pending-backups/` | **Ignore** | Pre-prune `0o600` backups of `provider-state.json` created by `session_audit.py --prune-pending` |
| `.orchestration/memory-audit/` | **Ignore** | Review notes and transcript cursors of `/uos-memory`, which contain session excerpts |
| `.orchestration/codex-pool.json` | **Ignore (local-optional)** | Multi-seat `CODEX_HOME` pool config for `codex_pool.py` (ignore when paths/expiry dates are machine-local) |
| `.orchestration/accounts.json` | **Ignore (local-optional)** | Which Claude or Gemini login this project uses (`accounts.py`); holds names and folders, no credentials |

#### Lines for your `.gitignore`

These files describe one computer. Everything else in `.orchestration/` can be committed. The last two lines are optional.

```gitignore
.orchestration/provider-state.json
.orchestration/units.jsonl
.orchestration/cloud-units.json
.orchestration/receipts/
.orchestration/runs/
.orchestration/work-queue.json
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
.orchestration/codex-pool.json
.orchestration/accounts.json
```

### Operational notes

- **Quota readings, reservations and Codex accounts:** See [quota-routing.md](../skills/uos-benchmarks/references/quota-routing.md) for current-reading rules, `read_quota.py --source all --write` exit codes, Antigravity `pool_map` / `unmapped:` buckets, named Codex accounts (`select` -> `read_quota.py --codex-pool` -> `--account` -> `run --home`), reservations, `--finish-unit`, `--finished-at`, `--cancel-unit`, and post-unit `--record-burn` reconciliation.
- **Audit and readiness:** `session_audit.py --strict` enforces context budgets (`<= 45 KB` startup / `<= 8 KB` checkpoint) and structural checks. `--require-ready` fails on missing/empty (`setup_required`) or unreadable/malformed (`invalid`) quota state. `--autonomous` also checks `manager-lock.json`, `target-rejects.json`, and whether at least one authorized lane can take an `xs` unit now. `--prune-pending` prunes attempts 48 hours after `created_at` (use `--dry-run` to preview without writes or update fetches). With no Git sample, `HEALTH` reports `UNKNOWN` unless rejection evidence makes it `RED` (`product_share_pct: null` with `sample_state`).
- **Rejections, transcripts and JSON:** `reject_tracker.py record --event-id <id> --attempt <attempt>` deduplicates identical retries and rejects conflicting payloads. `extract_transcripts.py` resumes via per-file byte offsets and up to 2,000 `seen_ids`. `orchestration_hook.py` grows its transcript tail read from 256 KiB up to 8 MiB and warns if the cap or a read error blocks measurement. `json_query.py --max-bytes` enforces UTF-8 byte caps even at 1–64 bytes (excluding trailing newline) and supports repeatable literal `--key` segments or RFC 6901 `--pointer`.
- **Concurrent writes:** Bundled helpers take local OS locks on hidden sibling `.lock` files. Leave those `.lock` files in place even after release; they do not mean a manager is active (check `manager_lock.py status`). Update all writers together and avoid hand-editing state JSON while helpers run.

### FAQ

- **Do I need all four model providers?** No. Start with 1–2 pools and record the permitted model, effort, pool and roles in `.orchestration/project-profile.md`. Without an authorization block, `resolve_lanes.py` prints an advisory ranking and leaves its recommendation empty.
- **Can I use metered API keys instead of subscriptions?** Yes. The default 90% move / 95% stop thresholds target rolling five-hour and weekly subscription windows, and you can record API spending caps in `.orchestration/project-profile.md`.
- **How does pre-dispatch quota protection adapt to my plan?** The coordinator claims single-manager ownership with `manager_lock.py claim --who <label>`, which stores a per-session secret in `.orchestration/manager-claims/` and prints only its path (`--claim-file`). Before each unit, `unit.py start` (or `read_quota.py` + `resolve_lanes.py --unit-size <xs|s|m|l|xl> --unit <id>`) checks live usage and projects `current + reserved + est_burn × safety_margin`, blocking `projected-overflow` (`>= 95%`) and refusing deprioritized lanes (`>= 90%`). After the unit finishes, `unit.py finish` (or `--record-burn --unit <id>`) updates per-window EWMA calibration for your plan.
- **Why did my client not detect the skill?** Verify the folder name stayed unchanged (`uos-sol`, `uos-opus`, etc.) under `.claude/skills/` (Claude Code) or `.agents/skills/` (Codex / Antigravity), keep the full folder including `references/`, and start a new session.
- **How do I enable lifecycle hooks or overnight mode?** UOS sets the hooks up by itself. See [autonomous-and-hooks.md](autonomous-and-hooks.md#english) for [`hooks/hooks.json`](../hooks/hooks.json), Codex/Antigravity hook templates, [`skills/uos-overnight/SKILL.md`](../skills/uos-overnight/SKILL.md), `/uos-memory`, `caffeinate` / `keep_awake.ps1`, and Claude Desktop notes.

---

## Türkçe

### Güncelleme ve v3 geçişi

`install.sh`, `/uos-update` ve güncelleme kontrolü GitHub’da yayımlanan son sürümü izler. Kurucu arşivi curl veya wget ile indirir ve açmadan önce Python 3 ile SHA-256 değerini doğrular. v4.3.1 ve öncesinde etiketi klonlar ve sağlama toplamı olmadığını bildirir. Sonraki sürümlerde dosya eksikse veya doğrulama başarısız olursa kurulum durur. Geliştirme sürümü için `--ref main`, belirli bir etiket için `--ref TAG` kullan. İkisi de sürüm dosyalarını doğrulamadan doğrudan klonlar.

- **Kendiliğinden (v4.3.1’den sonra varsayılan):** Yeni sürüm arka planda iner ve bir sonraki oturum açılırken kurulur. İmzası, sendeki sürümle gelen anahtara uymak zorundadır. Bu kurulumu kullanan herhangi bir projede yönetici oturumu, iş veya gözetimsiz çalışma açıksa bekler. Eski dosyalar `skill-backups/` altına gider, yeni sürüm çalışmazsa eskisi geri gelir. Ardından yönetici sana yenilikleri ve varsa sana kalan adımları tek tek söyler. Durum için `auto_update.py status`, kapatmak için `auto_update.py off` veya `ORCHESTRATION_NO_AUTO_UPDATE=1` kullan.
  - Elle değiştirdiğin dosyalara, bağlantı olan klasörlere ve bağlı Git çalışma ağaçlarına dokunmaz. Nedenini söyler, o zaman `/uos-update` kullanırsın. `sh` ve `ssh-keygen` gerekir. Windows’ta ikisi de Git for Windows ile gelir.
  - UOS kancaları zaten kuruluysa yeni UOS hatırlatmalarını `.codex/hooks.json` ve `.agents/hooks.json` dosyalarına bir kez ekler ve eski dosyanın kopyasını saklar. Codex, `/hooks` ekranında onayını ister.
  - Oturum kancası yoksa güncelleme `session_audit.py` çalışınca yapılır.
  - 4.3.1 ve daha eski sürümler bunu yapamaz. Son bir kez `/uos-update` çalıştır.
- **Sohbet içinden:** Claude Code veya Antigravity’de `/uos-update`, Codex’te `$uos-update` çalıştır. Kurulu skill klasörlerini (veya Claude Code eklentisini) bulur, değişiklikleri ve `skill-backups/` yedeklerini önizler (`--dry-run`), onayını alıp `.orchestration/` dizinine dokunmadan günceller ve yardımcı betikleri doğrular. *(Model benchmark’larını yenileyen `uos-benchmarks` komutundan ayrıdır.)*
- **Aralıklı sürüm kontrolü:** `SessionStart` kancası ve `session_audit.py`, en fazla 24 saatte bir `check_updates.py` çalıştırır (`.orchestration/update-check.json` içinde önbelleklenir, çevrimdışıyken sessizce geçer). Süreyi `ORCHESTRATION_UPDATE_INTERVAL_HOURS` ile değiştirebilir veya `ORCHESTRATION_NO_UPDATE_CHECK=1` ile kapatabilirsin. Kontrol `.orchestration/` klasörü oluştuktan sonra başlar. Bu ayar otomatik güncellemeyi de durdurur.
- **Claude Code yerel eklentisi:** Otomatik güncellemeyi bir kez aç: `/plugin`, Marketplaces, `ultimate-orchestration-skills`. Sonra Claude Code onu `main` dalından, yukarıdaki imza kontrolü olmadan günceller. Elle güncellemek için `/plugin marketplace update ahmedkececi/ultimate-orchestration-skills`, ardından `/plugin update ultimate-orchestration-skills` çalıştır.
- **Kabuk kurucusu (`install.sh`):** `install.sh` (veya `npx skills add`) komutunu yeniden çalıştır. `install.sh` değişiklikleri hazırlayıp tek işlemde uygular ve eski klasörleri hedef dizinin dışındaki `skill-backups/by-target/<hedef-adı>/<yedek-grubu>/<skill>/` altında saklar. Önizleme için `--dry-run`, hedef dizin için `--dir <yol>` (veya `--target <yol>`), önceki kopyayı saklayarak geri almak için `--rollback [skill]` kullan:
  ```sh
  curl -fsSL https://raw.githubusercontent.com/ahmedkececi/ultimate-orchestration-skills/main/install.sh | sh -s -- --rollback --dir <skills-dizini>
  # veya yerel bir klondan:
  sh install.sh --rollback --dir <skills-dizini>
  ```
- **Güncellemeye dayanıklı yerel notlar:** Projeye özel skill uyarlamalarını `.orchestration/skill-local/<skill>.md` altında tut; güncellemeler bunlara dokunmaz (`session_audit.py` aktif dosyaları raporlar).
- **Eski sürümden v3’e geçiş:** Kurulu olan `/update-ultimate-orchestration-skills` komutunu çalıştır. Hem `install.sh` hem `npx skills` kurulumunu `uos-` adlarına taşır ve eski kanca yollarını çalışır tutar. Bu adımda `npx skills update` kullanma; klasör adıyla eşleştiği için ad değişikliğini izleyemez. Güncelleme skill’i kurulu değilse eski klasörleri `npx skills remove` ile kaldırıp `uos-` adlarını kur.

### CLI kurulum ve oturum açma başvurusu

Koordinatör ilk çalıştırmada kurulu CLI’ları denetler; istersen önceden kendi terminalinde kontrol edip oturum açabilirsin (sohbete asla anahtar veya token yapıştırma):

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

# 3. Kendi terminalinde etkileşimli oturum aç
claude             # ardından /login yaz (veya: claude auth login)
codex login        # veya: codex login --device-auth
agy auth login     # veya başlat: agy (SSH üzerinde --no-browser kullan)
```

### Framework ve proxy araçlarıyla karşılaştırma

| Yaklaşım | Ne için tasarlandı | Ultimate Orchestration Skills’e göre farkı |
| --- | --- | --- |
| **Ajan framework’leri** (`LangGraph`, `CrewAI`) | Özel çoklu ajan arka uç uygulamaları | Mevcut Claude Code, Codex veya Antigravity oturumlarında çalışmak yerine SDK, orkestrasyon kodu, durum deposu ve API anahtarı gerektirir. |
| **Yerel AI gateway / proxy’ler** (`OmniRoute`, `LiteLLM`) | API anahtarlarını ve OAuth oturumlarını yerel bir HTTP proxy arkasında toplayıp `429` yedeği sunmak | Yerel arka plan servisi ve token deposu çalıştırır, CLI trafiğini proxy’den geçirir ve `429` geldiğinde ham HTTP isteğini tepkisel olarak değiştirir; yerel CLI araçlarını, proaktif abonelik eşiklerini, görev profili yönlendirmesini, çapraz aile incelemesini ve dosya tabanlı devri sağlamaz. |
| **Bulut API yönlendiricileri** (`OpenRouter`) | Token başına ücretli bulut API yönlendirme | Dönen 5 saatlik/haftalık abonelik pencereleri, yerel CLI ajanları veya çapraz aile doğrulaması yerine ücretli API çağrılarında token maliyetini optimize eder. |
| **Tek istemcili alt ajanlar** (varsayılan `Claude Code` / `Codex`) | Tek sağlayıcı havuzunda paralel çalışma | Tek kota havuzunu paylaşır ve genelde aynı model ailesiyle inceleme yapar; o havuz dolduğunda durur. |
| **Ultimate Orchestration Skills** | Mevcut aboneliklerle günlük mühendislik akışı | Arka plan servisi, proxy veya token kasası yok; resmî CLI oturumları (`claude`, `codex`, `agy`) kendi giriş ve sandbox sınırlarını korur; iş birimleri yazılabilir yollarla ayrılır, görev profili ve kalan kotaya göre (%90 taşı / %95 dur) yönlendirilir, farklı model ailesince doğrulanır ve `.orchestration/` dosyalarıyla devredilir. |

Taşınabilir Markdown skill’leri diğer Agent Skills istemcilerinde de (Cursor, Windsurf, OpenCode, OMP) çalışır.

### Model verilerini yenileme ve sağlayıcı ekleme

- **Benchmark yenileme:** Claude Code veya Antigravity’de `/uos-benchmarks`, Codex’te `$uos-benchmarks` çalıştır. Model adı verilmezse referans sürümlerden yeni doğrulanmış modelleri listeler ve hangilerini eklemek istediğini sorar (eksik taramaları bildirir). Model adı verilirse (örn. `/uos-benchmarks Claude Opus 4.8`) yayın tarihine bakmadan o modeli kontrol eder. Doğrulanan sonuçlar `.orchestration/model-measurements.md` dosyasına yazılır; doğrulanamayan testler `-` görünür. Kaydetmeden önce hangi yönlendirme kararlarının değişeceğini görmek için `refresh.py --preview` kullan. Bkz. [model-measurements.md](../skills/uos-benchmarks/references/model-measurements.md) ve [collection.md](../skills/uos-benchmarks/references/collection.md).
- **Sağlayıcı ekleme:** [uos-add-provider](../skills/uos-add-provider/) skill’ini kur (`install.sh --with-provider` veya `npx skills add --skill uos-add-provider`) ve `/uos-add-provider SAĞLAYICI` (`$uos-add-provider SAĞLAYICI`) çalıştır. Katalog kaynakları `.orchestration/provider-catalogs.json` içine kaydedilir; hangi çalıştırıcıların görev alacağını yine `.orchestration/project-profile.md` belirler.

### Çalışma alanı dosyaları

Tüm çalışma zamanı dosyaları `.orchestration/` altında tutulur:

| Dosya | Git durumu | Amaç |
| --- | --- | --- |
| `.orchestration/project-profile.md` | **Commit et** | Yetkili çalıştırıcılar, veri politikası, yazılabilir yollar, bütçe, doğrulama komutları ve `Task backlog` / `Deferred verification queue` yolları (gizli anahtar olmadan) |
| `.orchestration/backlog.md` | **Commit et** | Varsayılan görev kuyruğu (`§0` WIP/kilitler, `§1` `P0`→`P2` + `Autonomous?`, `§2` ertelenen doğrulamalar); `project-profile.md` mevcut bir takip dosyasını gösteriyorsa açılmaz |
| `.orchestration/target-rejects.json` | **Commit et** | Hedef bazlı ret sınıflandırıcı ve devre kesici (`reject_tracker.py`: `env` / `impl` / `scope`, `PARKED` / `LOCKED`) |
| `.orchestration/model-measurements.md` | **Commit et** | Bu çalışma alanı için yenilenmiş doğrulanmış benchmark özeti |
| `.orchestration/provider-catalogs.json` | **Commit et** | `uos-add-provider` ile eklenen sağlayıcı katalog kaynakları |
| `.orchestration/lane-outcomes.json` | **Commit et** | Şerit başına ilk teslim sonuçları (`outcomes.py`); genel puanların yanında sayılır. Havuz ve düzeltme bilgisi `lane-outcome-details.json` içindedir |
| `.orchestration/action-gate.json` | **Commit et** | `orchestration_hook.py` için projeye özel isteğe bağlı `ask` / `deny` komut ve araç kuralları |
| `.orchestration/skill-local/` | **Commit et** | Upstream güncellemelerinden etkilenmeyen yerel skill uyarlamaları (`.orchestration/skill-local/<skill>.md`) |
| `.orchestration/archive/` | **Commit et** | Bağlantılarla atıf yapılan tamamlanmış devir, kuyruk ve doğrulama kayıtları arşivi |
| `.orchestration/decisions/` | **Commit et** | [Proje kararları](../skills/uos-close/references/records.md#decisions) ve gerekçeleri yalnızca gerektiğinde okunur |
| `.orchestration/sources/` | **Commit et** | İstek üzerine kaydedilen [bağlantılar ve kısa özetler](../skills/uos-close/references/records.md#sources) yalnızca gerektiğinde okunur |
| `.orchestration/orchestration-checkpoint.md` | **Commit et** (önerilir: devir geçmişi istemciler arasında korunur; yalnızca yerelde tutuyorsan yoksay) | Aktif oturum devir kaydı; koordinatör devirden önce commit eder |
| `.orchestration/orchestration-ledger.md` | **Commit et** (önerilir; yalnızca yerelde tutuyorsan yoksay) | Temizlenmiş yönlendirme geçmişi |
| `.orchestration/provider-state.json` | **Yoksay** | Yerel hesap kota okumaları, sıfırlanma pencereleri, bekleyen iş rezervasyonları (`_pending`) ve EWMA tüketim geçmişi (`_calibration`) |
| `.orchestration/units.jsonl` | **Yoksay** | `unit.py` tarafından yazılan yerel iş birimi günlüğü (brif ve kontrol çıktısı içermez) |
| `.orchestration/cloud-units.json` | **Yoksay** | Yerel bulut görev kimlikleri, sonuç dalları ve birim durumları |
| `.orchestration/receipts/` | **Yoksay** | `receipt.py` / `unit.py finish` tarafından yazılan yerel doğrulama makbuzları |
| `.orchestration/manager-lock.json` | **Yoksay** | Aynı çalışma alanında eşzamanlı koordinatör çakışmasını önleyen yerel tek yönetici kilidi (`manager_lock.py`) |
| `.orchestration/manager-claims/` | **Yoksay** (kendini yoksayar) | `manager_lock.py`’nin okuduğu oturuma özel kilit dosyaları |
| `.orchestration/update-check.json` | **Yoksay** | Aralıklı sürüm kontrolü önbelleği (`check_updates.py`, 24 saat bekleme) |
| `.orchestration/session-stamp.json` | **Yoksay** | `session_audit.py` tarafından `records_commit_guard.py` için yazılan oturum `HEAD` damgası |
| `.orchestration/pool-limits.json` | **Yoksay** | `/uos-protect` veya `/uos-close` ile sınırlandırılan havuzlar ve isteğe bağlı bitiş saati |
| `.orchestration/closing-times.json` | **Yoksay** | Kaydedilen otonom kapanış süreleri (`session_audit.py --record-closing`) |
| `.orchestration/team-work.json` | **Yoksay** | Bu bilgisayardaki adın ve eşitlenen ekip klasörü (`team_work.py`) |
| `.orchestration/ai-connections.json`, `.orchestration/ai-spend.json` | **Yoksay** | Bağlanan modeller, anahtar değişkeninin adı (anahtarın kendisi asla yazılmaz) ve tahmini harcama (`connect_ai.py`) |
| `.orchestration/scheduled-check.json` | **Yoksay** | Son zamanlanmış kontrolün sayıları (`session_audit.py --scheduled`) |
| `.orchestration/correction-signal.json`, `.orchestration/stop-reminders/` | **Yoksay** | `orchestration_hook.py` hatırlatmaları için zamanlar ve işaretler, mesaj metni içermez |
| `.orchestration/autonomous-*.md` | **Yoksay** | Yerel gece boyu otonom plan ve çalışma notları |
| `.orchestration/pending-backups/` | **Yoksay** | `session_audit.py --prune-pending` öncesi alınan `0o600` `provider-state.json` yedekleri |
| `.orchestration/memory-audit/` | **Yoksay** | `/uos-memory` inceleme notları ve oturum alıntıları içeren transkript imleçleri |
| `.orchestration/codex-pool.json` | **Yoksay (yerel-isteğe bağlı)** | `codex_pool.py` için çoklu `CODEX_HOME` havuz yapılandırması (yollar makineye özelse yoksay) |
| `.orchestration/accounts.json` | **Yoksay (yerel-isteğe bağlı)** | Projenin hangi Claude veya Gemini hesabını kullandığı (`accounts.py`); ad ve klasör içerir, kimlik bilgisi içermez |

#### `.gitignore` dosyana eklenecek satırlar

Bu dosyalar tek bir bilgisayara aittir. `.orchestration/` içindeki diğer dosyaları commit edebilirsin. Son iki satır isteğe bağlıdır.

```gitignore
.orchestration/provider-state.json
.orchestration/units.jsonl
.orchestration/cloud-units.json
.orchestration/receipts/
.orchestration/runs/
.orchestration/work-queue.json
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
.orchestration/codex-pool.json
.orchestration/accounts.json
```

### İşletim notları

- **Kota okumaları, rezervasyonlar ve Codex hesapları:** Güncel ölçüm kuralları, `read_quota.py --source all --write` çıkış kodları, Antigravity `pool_map` / `unmapped:` grupları, adlandırılmış Codex hesapları ([komut örneği](first-run.md#adlandırılmış-codex-hesabıyla-çalıştırma)), rezervasyonlar, `--finish-unit`, `--finished-at`, `--cancel-unit` ve iş sonrası `--record-burn` eşitlemesi için [quota-routing.md](../skills/uos-benchmarks/references/quota-routing.md) dosyasına bak.
- **Denetim ve hazırlık:** `session_audit.py --strict` bağlam bütçelerini (`<= 45 KB` açılış / `<= 8 KB` checkpoint) ve yapısal kontrolleri uygular. `--require-ready` eksik/boş (`setup_required`) ya da bozuk (`invalid`) kota durumunda hata verir. `--autonomous` ayrıca `manager-lock.json`, `target-rejects.json` ve en az bir yetkili şeridin `xs` iş alıp alamadığını kontrol eder. `--prune-pending`, `created_at` zamanından 48 saat geçen kayıtları budar (yazmadan ve ağ isteği atmadan önizlemek için `--dry-run`). Git örneklemi yoksa ret kayıtları `RED` gerektirmediği sürece `HEALTH` sonucu `UNKNOWN` olur (`product_share_pct: null`, `sample_state`).
- **Ret kayıtları, transkriptler ve JSON:** `reject_tracker.py record --event-id <id> --attempt <deneme>` aynı kaydın tekrarını tek sayar, değişen içeriği reddeder. `extract_transcripts.py` dosya bayt konumu ve en fazla 2.000 `seen_ids` ile kaldığı yerden devam eder. `orchestration_hook.py` bağlam ölçümünde transkript sonunu gerektiğinde 256 KiB’den 8 MiB’ye çıkarır ve ölçümü engelleyen durumlarda uyarır. `json_query.py --max-bytes` 1–64 baytta da UTF-8 sınırına uyar (sondaki satır sonu hariç) ve `--key` ya da RFC 6901 `--pointer` destekler.
- **Eşzamanlı yazma:** Paket araçları aynı dizindeki gizli `.lock` dosyalarına işletim sistemi kilidi uygular. Kilit bırakıldığında bu `.lock` dosyalarını silme; aktif yönetici olduğunu göstermez (`manager_lock.py status` ile kontrol et). Tüm araçları birlikte güncelle ve çalışırken durum JSON’ını elle düzenleme.

### SSS

- **Dört model sağlayıcısının hepsine ihtiyacım var mı?** Hayır. 1–2 havuzla başlayıp izin verdiğin model, efor, havuz ve rolleri `.orchestration/project-profile.md` içine yazabilirsin. Yetki bloğu yoksa `resolve_lanes.py` bilgi amaçlı sıralama gösterir ve öneri alanını boş bırakır.
- **Abonelik yerine ücretli API anahtarları kullanabilir miyim?** Evet. Varsayılan %90 taşıma / %95 durdurma eşikleri dönen beş saatlik ve haftalık abonelik pencerelerine göredir; `.orchestration/project-profile.md` içine API harcama sınırları da ekleyebilirsin.
- **İş öncesi kota koruması planıma nasıl uyum sağlar?** Koordinatör oturum başında `manager_lock.py claim --who <etiket>` ile tek yönetici kilidini alır; oturuma özel gizli anahtarı `.orchestration/manager-claims/` altında tutar ve yalnızca yolunu (`--claim-file`) yazdırır. Her birimden önce `unit.py start` (veya `read_quota.py` + `resolve_lanes.py --unit-size <xs|s|m|l|xl> --unit <id>`) canlı kullanımı okur ve `mevcut + ayrılan + tahmini_tüketim × güvenlik_payı` hesabıyla `projected-overflow` (`>= %95`) veya önceliği düşmüş (`>= %90`) şeritleri engeller. İş bitince `unit.py finish` (veya `--record-burn --unit <id>`) her pencere için EWMA kalibrasyonunu günceller.
- **İstemcim skill’i neden görmüyor?** Klasör adının değiştirilmediğini (`uos-sol`, `uos-opus` vb.), Claude Code için `.claude/skills/`, Codex / Antigravity için `.agents/skills/` altında `references/` dahil tam klasörün bulunduğunu doğrula ve yeni oturum başlat.
- **Güvenlik kancalarını veya gece modunu nasıl açarım?** UOS kancaları kendisi kurar. [`hooks/hooks.json`](../hooks/hooks.json), Codex/Antigravity kanca şablonları, [`skills/uos-overnight/SKILL.md`](../skills/uos-overnight/SKILL.md), `/uos-memory`, `caffeinate` / `keep_awake.ps1` ve Claude Desktop notları için [autonomous-and-hooks.md](autonomous-and-hooks.md#türkçe) rehberine bak.
