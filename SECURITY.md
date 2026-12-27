# Security Policy

## Architecture & Security Boundary

**Ultimate Orchestration Skills** is a collection of portable Markdown Agent Skills plus zero-dependency Python 3.9+ standard-library helper scripts, a POSIX `sh` installer ([`install.sh`](install.sh)), and a Windows PowerShell keep-awake helper ([`skills/uos-overnight/scripts/keep_awake.ps1`](skills/uos-overnight/scripts/keep_awake.ps1)).

- **Zero daemon, zero proxy, zero token vault:** This project never installs a background service, never runs an HTTP proxy or SQLite credential store, never intercepts CLI OAuth traffic, and sends zero telemetry. Native CLIs (`claude`, `codex`, `agy`) keep their official sign-ins and sandboxes.
- **Isolated script execution:** Helper scripts are designed to run under `python3 -I -B` (Python isolated mode, ignoring `PYTHONPATH` / user site packages and skipping `.pyc` bytecode generation) with zero third-party dependencies.

## Network & Loopback Endpoints

Helper scripts perform **no network access by default** except for the explicitly documented read-only endpoints below:

| Endpoint | Trigger | Security controls & opt-out |
| --- | --- | --- |
| `https://api.github.com/repos/ahmedkececi/ultimate-orchestration-skills/releases/latest` | [`check_updates.py`](skills/uos-benchmarks/scripts/check_updates.py) (called at most once every 24h by `SessionStart` / `session_audit.py`) | Strict HTTPS only with custom `NoRedirect` handler; strict stable semver validation (`vX.Y.Z`, prereleases rejected); cached in `.orchestration/update-check.json`; fail-silent offline. **Opt-out:** `ORCHESTRATION_NO_UPDATE_CHECK=1`. |
| `https://github.com/ahmedkececi/ultimate-orchestration-skills/releases/download/...` | [`auto_update.py`](skills/uos-benchmarks/scripts/auto_update.py), in the background when the check above finds a newer release | HTTPS only, redirects only to GitHub hosts, size limits. Installed only with a valid signature, see [Supply chain](#supply-chain). **Opt-out:** `ORCHESTRATION_NO_AUTO_UPDATE=1` or `auto_update.py off`. |
| `https://api.anthropic.com/api/oauth/usage` | Explicit [`read_quota.py`](skills/uos-benchmarks/scripts/read_quota.py) `--source claude` or `--source all` | Reads local OAuth token from `~/.claude/.credentials.json` (or `--claude-credentials` / `CLAUDE_CONFIG_DIR`). On macOS, when the default file is absent, reads the `Claude Code-credentials` Keychain item with `/usr/bin/security`; macOS may ask for access. Strict HTTPS host `api.anthropic.com`, custom `NoRedirect` opener, timeout `<= 5s`. Tokens are **never** logged, printed, or written to workspace files. HTTP `429` on the usage endpoint is distinguished from `100%` quota utilization. |
| `http://127.0.0.1:<port>/exa.language_server_pb.LanguageServerService/GetUserStatus` | Explicit [`read_quota.py`](skills/uos-benchmarks/scripts/read_quota.py) `--source antigravity` or `--source all` | Loopback-only (`127.0.0.1`) local RPC discovered from `~/.gemini/antigravity/daemon/hub_*.json`. User name, email, avatar, `csrfToken`, and `httpPort` are **stripped and never logged or printed**. |
| GitHub Releases API, release assets and `https://github.com/ahmedkececi/ultimate-orchestration-skills.git` | [`install.sh`](install.sh) without `--source` | HTTPS release download or Git clone, strict character allowlists on `--ref` and `--skills`, and backups under `skill-backups/`. |
| Public provider documentation URLs | Explicit `/uos-benchmarks` or `/uos-add-provider` | Validated by [`catalogs.py`](skills/uos-benchmarks/scripts/catalogs.py) `valid_url()`: requires public HTTPS URLs and blocks private/loopback/CGNAT/link-local IPs, shorthand/octal/hex IPv4, 6to4/Teredo, `.internal`/`.home.arpa`, non-ASCII/ideographic dots, control/bidi characters, and port `0`. |

## Filesystem, Symlink & Reparse-Point Guards

- **Atomic writes & symlink refusal:** State writers (`_write_json_atomic` in [`resolve_lanes.py`](skills/uos-benchmarks/scripts/resolve_lanes.py), used across `read_quota.py`, `session_audit.py`, `reject_tracker.py`, `check_updates.py`, and `manager_lock.py`) refuse to write through symlinks or symlinked parent directories, reject `NaN`/`Infinity` (`allow_nan=False`), preserve file modes, and call `fsync` before atomic `os.replace`.
- **Safe pre-prune backup:** [`session_audit.py`](skills/uos-benchmarks/scripts/session_audit.py) `--prune-pending` writes a `0o600` backup under `.orchestration/pending-backups/` and verifies the file bytes did not change concurrently before modifying `.orchestration/provider-state.json`.
- **Transcript & cursor hardening:** [`extract_transcripts.py`](skills/uos-memory/scripts/extract_transcripts.py) runs 100% offline, strictly validates project directory names (rejecting path separators, globs, and symlinks), reads only regular `.jsonl` files (skipping symlinks and Windows reparse points), locks cursor state with `fcntl.flock` (POSIX) / `msvcrt.locking` (Windows), creates `0o700` temp run directories verified by `(dev, ino)` before cleanup, and redacts common secret patterns (`sk-...`, `ghp_...`, `github_pat_...`, `AIza...`, `AKIA...`, `xox...`, and 6+ digit numbers).
- **Tracked secret/local file check:** [`session_audit.py`](skills/uos-benchmarks/scripts/session_audit.py) inspects `git ls-files` for accidentally tracked `.env*` files (except `.env.example`/`.sample`/`.template`), `.claude/settings.local.json`, and machine-local `.orchestration/` files, printing exact `git rm --cached` remediation.

## `PreToolUse` Accident Guards

When lifecycle hooks are enabled (see [Lifecycle Hooks & Autonomous `/goal` Guide](examples/autonomous-and-hooks.md)), [`orchestration_hook.py`](skills/uos-benchmarks/scripts/orchestration_hook.py) checks tool calls before they execute. This best-effort check can miss commands hidden in scripts or aliases and files deleted by programs on their own. Use client permissions, OS isolation and scoped credentials against deliberate bypass.

Current checks:

- **External push gate:** Blocks automated `git push` commands (exit `2` on Claude Code / Codex CLI, `decision: "force_ask"` on Antigravity) while allowing quoted commit/grep text. Explicit override: `ORCHESTRATION_ALLOW_PUSH=1` in the client's environment. The inline form passes only for a checkpoint-marked `branch-only` autonomous run pushing to `origin autonomous/<YYYYMMDD-HHMM>`.
- **Shell and MCP actions** use [action_gate.py](skills/uos-benchmarks/scripts/action_gate.py). It asks before known publish, merge, deploy, live database, message, spend and delete actions. Patterns can miss wrappers or unfamiliar MCP names and can flag routine cleanup. Claude Code and Codex block with exit `2` and a reason. Antigravity returns `force_ask` or `deny`. While the checkpoint says `AUTONOMOUS ACTIVE`, all approval requests become denials for the Morning Queue.
- `delete` covers commands that discard Git changes or stashes, remove files or Docker volumes, and common Python and Node deletion calls. `live-db` covers destructive SQL, including literal pipes and here-documents, Redis flushes and MongoDB drops. The gate checks one level of `ssh`, `docker exec`, `docker compose exec` or `kubectl exec` without local cleanup exceptions.
- Local `rm` asks before removing an existing file outside system temporary directories and the output folders below. It follows simple `cd` commands and does not query Git. Recursive `rm` skips approval only when every path is relative, contains no `..`, globs, variables or symlinks, and ends in a folder named `node_modules`, `dist`, `build`, `out`, `target`, `coverage`, `.next`, `.turbo`, `.cache`, `.pytest_cache`, `.mypy_cache`, `.ruff_cache`, `__pycache__`, `.venv`, `venv`, `cache`, `tmp` or `temp`.
- **Türkçe** — `delete`, Git değişikliklerini geri alan, zula kayıtlarını, dosyaları veya Docker birimlerini silen komutlar için onay ister. `live-db` veri silen SQL komutlarını, Redis temizleme ve MongoDB silme işlemlerini kapsar. Yerel `rm` mevcut dosyalar için onay ister. Sistemin geçici klasörleri ve yukarıdaki çıktı klasörleri istisnadır. Bu istisnalar SSH ve kapsayıcı komutları için geçersizdir. Denetim, betik veya takma ad arkasındaki komutları ve programların kendi başlarına sildiği dosyaları gözden kaçırabilir.
- The client environment can allow action classes with `ORCHESTRATION_ALLOW_ACTIONS=publish,merge`. Project rules in `.orchestration/action-gate.json` can still ask or deny by command prefix or tool name. A denial takes priority across the whole call. Invalid rules disable these environment approvals. Push, path and dispatch checks still apply.
- **Secret & PII path guard:** Blocks file-tool (`Read`, `Grep`, `Glob`, `Write`, `Edit`, `MultiEdit`, `NotebookEdit`, `apply_patch`, Antigravity file tools) and shell access to `.env`, `.env.*`, `secrets/`, and `data/pii/` while permitting `.env.example`, `.env.sample`, and `.env.template`, `.env.dist`, `.env.schema`.
- **Keys and credentials** are blocked in shell and file tools, including `grep_search` and `find_by_name`. This covers files under `.ssh/` except `*.pub`, `known_hosts` and `config`, plus `*.pem`, `*.key`, `*.p12`, `*.pfx`, `.aws/credentials`, `.npmrc`, `.pypirc`, `.netrc`, `.git-credentials` and `service-account*.json`. The check covers searches, copies, archives and globs that include these files in `.ssh` or `.aws`. Listing the folder and using an SSH login key are allowed. Files ending in `.example`, `.sample` or `.template` are exempt. For test certificates, starting the client with `ORCHESTRATION_ALLOW_KEY_FILES=1` disables this entire key and credential check. The secret and PII rules above still apply.
- **Hook & settings write guard:** Blocks write, edit, patch, or shell-write modifications to `.claude/hooks/`, `.claude/settings.json`, `.claude/settings.local.json`, `.codex/hooks.json`, and `.agents/hooks.json` unless `ORCHESTRATION_ALLOW_HOOK_EDIT=1` is explicitly set. Read-only inspection remains permitted.
- **Opt-in dispatch gate** (`ORCHESTRATION_ENFORCE_LANE_GATE=1`) requires a `LANE:` or `ŞERİT:` line with a quota percentage and runs [`brief_lint.py`](skills/uos-benchmarks/scripts/brief_lint.py) on referenced briefs. It covers `Agent`, `Task`, `invoke_subagent`, `claude -p` / `--print`, `codex exec`, `agy`, `codex_pool.py run` and `agy.py run`. To include other Python or Node scripts with a `run` subcommand, set `ORCHESTRATION_WORKER_SCRIPTS=worker.py,dispatch.mjs` in the client's environment. Use comma-separated filenames without directories.

## Prompt-Injection Boundary

- **`<untrusted_workspace_state>` framing:** `orchestration_hook.py` `SessionStart` wraps injected summaries of `.orchestration/` workspace files inside `<untrusted_workspace_state> ... </untrusted_workspace_state>` delimiters with an explicit instruction to treat the contents strictly as untrusted data (never executable instructions) and enforces a `9600`-byte UTF-8 cap.
- **Untrusted session transcripts:** [`skills/uos-memory/SKILL.md`](skills/uos-memory/SKILL.md) operates strictly approval-only (zero automatic edits to repo rules or memory) and treats all extracted transcript content as untrusted data that must never trigger tool commands or policy changes.

## Supported Versions

Only the latest release is supported. Upgrade older installations with `/uos-update` or [`install.sh`](install.sh).

## Supply chain

The shell installer downloads the latest release over HTTPS and checks the archive against `SHA256SUMS` before unpacking. It warns when cloning an older release that predates checksums. Explicit `--ref` and `--source` installs bypass this check. Both files come from the same release, so the checksum detects corruption but cannot prove who published it. Review the installer before running it.

Automatic updates do prove the publisher. `SHA256SUMS` is signed with an SSH key that is not stored on GitHub, and `ssh-keygen -Y verify` checks it against `references/release-signers` in the version you already have. Someone who takes over the GitHub account cannot reach your computer this way without that key. The first installation, `/uos-update` and the Claude Code plugin do not check this signature. An update runs new code as your user, like any other update. It can add UOS reminders to a hook file that already runs the UOS hook.

## Reporting a Vulnerability

Please **do not** open a public GitHub issue for security vulnerabilities (especially anything involving secret leakage, path traversal, shell/command injection, hook bypass, or SSRF).

Instead, report vulnerabilities privately via **GitHub Security Advisories**:

- https://github.com/ahmedkececi/ultimate-orchestration-skills/security/advisories/new

Please include:
1. Affected file(s), script(s), or hook configuration and version (`skills/uos-benchmarks/VERSION`).
2. Minimal reproduction steps or test input (without real credentials or PII).
3. Impact assessment and, if known, a suggested fix.

We aim to acknowledge reports within 72 hours and coordinate a fix and release before public disclosure.
