# Security Policy

## Architecture & Security Boundary

**Ultimate Orchestration Skills** is a collection of portable Markdown Agent Skills plus zero-dependency Python 3.9+ standard-library helper scripts, a POSIX `sh` installer ([`install.sh`](install.sh)), and a Windows PowerShell keep-awake helper ([`skills/autonomous-orchestration/scripts/keep_awake.ps1`](skills/autonomous-orchestration/scripts/keep_awake.ps1)).

- **Zero daemon, zero proxy, zero token vault:** This project never installs a background service, never runs an HTTP proxy or SQLite credential store, never intercepts CLI OAuth traffic, and sends zero telemetry. Native CLIs (`claude`, `codex`, `agy`) keep their official sign-ins and sandboxes.
- **Isolated script execution:** Helper scripts are designed to run under `python3 -I -B` (Python isolated mode, ignoring `PYTHONPATH` / user site packages and skipping `.pyc` bytecode generation) with zero third-party dependencies.

## Network & Loopback Endpoints

Helper scripts perform **no network access by default** except for the explicitly documented read-only endpoints below:

| Endpoint | Trigger | Security controls & opt-out |
| --- | --- | --- |
| `https://api.github.com/repos/ahmedkececi/ultimate-orchestration-skills/releases/latest` | [`check_updates.py`](skills/update-orchestration-skills/scripts/check_updates.py) (called at most once every 24h by `SessionStart` / `session_audit.py`) | Strict HTTPS only with custom `NoRedirect` handler; strict stable semver validation (`vX.Y.Z`, prereleases rejected); cached in `.orchestration/update-check.json`; fail-silent offline. **Opt-out:** `ORCHESTRATION_NO_UPDATE_CHECK=1`. |
| `https://api.anthropic.com/api/oauth/usage` | Explicit [`read_quota.py`](skills/update-orchestration-skills/scripts/read_quota.py) `--source claude` or `--source all` | Reads local OAuth token from `~/.claude/.credentials.json` (or `--claude-credentials` / `CLAUDE_CONFIG_DIR`). On macOS, when the default file is absent, reads the `Claude Code-credentials` Keychain item with `/usr/bin/security`; macOS may ask for access. Strict HTTPS host `api.anthropic.com`, custom `NoRedirect` opener, timeout `<= 5s`. Tokens are **never** logged, printed, or written to workspace files. HTTP `429` on the usage endpoint is distinguished from `100%` quota utilization. |
| `http://127.0.0.1:<port>/exa.language_server_pb.LanguageServerService/GetUserStatus` | Explicit [`read_quota.py`](skills/update-orchestration-skills/scripts/read_quota.py) `--source antigravity` or `--source all` | Loopback-only (`127.0.0.1`) local RPC discovered from `~/.gemini/antigravity/daemon/hub_*.json`. User name, email, avatar, `csrfToken`, and `httpPort` are **stripped and never logged or printed**. |
| `https://github.com/ahmedkececi/ultimate-orchestration-skills.git` | [`install.sh`](install.sh) without `--source` | HTTPS clone with strict character allowlists on `--ref` and `--skills`, `set -f` glob-expansion protection, and non-destructive backup to `skill-backups/` (never deletes existing skill folders). |
| Public provider documentation URLs | Explicit `/update-orchestration-skills` or `/add-provider-orchestration-skills` | Validated by [`catalogs.py`](skills/update-orchestration-skills/scripts/catalogs.py) `valid_url()`: requires public HTTPS URLs and blocks private/loopback/CGNAT/link-local IPs, shorthand/octal/hex IPv4, 6to4/Teredo, `.internal`/`.home.arpa`, non-ASCII/ideographic dots, control/bidi characters, and port `0`. |

## Filesystem, Symlink & Reparse-Point Guards

- **Atomic writes & symlink refusal:** State writers (`_write_json_atomic` in [`resolve_lanes.py`](skills/update-orchestration-skills/scripts/resolve_lanes.py), used across `read_quota.py`, `session_audit.py`, `reject_tracker.py`, `check_updates.py`, and `manager_lock.py`) refuse to write through symlinks or symlinked parent directories, reject `NaN`/`Infinity` (`allow_nan=False`), preserve file modes, and call `fsync` before atomic `os.replace`.
- **Safe pre-prune backup:** [`session_audit.py`](skills/update-orchestration-skills/scripts/session_audit.py) `--prune-pending` writes a `0o600` backup under `.orchestration/pending-backups/` and verifies the file bytes did not change concurrently before modifying `.orchestration/provider-state.json`.
- **Transcript & cursor hardening:** [`extract_transcripts.py`](skills/memory-audit/scripts/extract_transcripts.py) runs 100% offline, strictly validates project directory names (rejecting path separators, globs, and symlinks), reads only regular `.jsonl` files (skipping symlinks and Windows reparse points), locks cursor state with `fcntl.flock` (POSIX) / `msvcrt.locking` (Windows), creates `0o700` temp run directories verified by `(dev, ino)` before cleanup, and redacts common secret patterns (`sk-...`, `ghp_...`, `github_pat_...`, `AIza...`, `AKIA...`, `xox...`, and 6+ digit numbers).
- **Tracked secret/local file check:** [`session_audit.py`](skills/update-orchestration-skills/scripts/session_audit.py) inspects `git ls-files` for accidentally tracked `.env*` files (except `.env.example`/`.sample`/`.template`), `.claude/settings.local.json`, and machine-local `.orchestration/` files, printing exact `git rm --cached` remediation.

## `PreToolUse` Accident Guards

When lifecycle hooks are enabled (see [Lifecycle Hooks & Autonomous `/goal` Guide](examples/autonomous-and-hooks.md)), [`orchestration_hook.py`](skills/update-orchestration-skills/scripts/orchestration_hook.py) checks tool calls before they execute. These checks catch accidental commands. They analyse text and are not a sandbox: code run by an interpreter, build tool or alias can still reach the same files or remotes. Use client permissions, OS isolation and scoped credentials against deliberate bypass.

Current checks:

- **External push gate:** Blocks automated `git push` commands (exit `2` on Claude Code / Codex CLI, `decision: "force_ask"` on Antigravity) while allowing quoted commit/grep text. Explicit override: `ORCHESTRATION_ALLOW_PUSH=1` in the client's environment. The inline form passes only for a checkpoint-marked `branch-only` autonomous run pushing to `origin autonomous/<YYYYMMDD-HHMM>`. Package publishing and other remote commands are not checked.
- **Secret & PII path guard:** Blocks file-tool (`Read`, `Grep`, `Glob`, `Write`, `Edit`, `MultiEdit`, `NotebookEdit`, `apply_patch`, Antigravity file tools) and shell access to `.env`, `.env.*`, `secrets/`, and `data/pii/` while permitting `.env.example`, `.env.sample`, and `.env.template`, `.env.dist`, `.env.schema`.
- **Hook & settings write guard:** Blocks write, edit, patch, or shell-write modifications to `.claude/hooks/`, `.claude/settings.json`, `.claude/settings.local.json`, `.codex/hooks.json`, and `.agents/hooks.json` unless `ORCHESTRATION_ALLOW_HOOK_EDIT=1` is explicitly set. Read-only inspection remains permitted.
- **Opt-in `LANE:` / `ŞERİT:` dispatch gate:** Setting `ORCHESTRATION_ENFORCE_LANE_GATE=1` requires worker dispatches (`Agent`/`Task` and `Bash` calls invoking `codex exec`, `agy`, or `codex_pool.py run`) to declare a `LANE:`/`ŞERİT:` quota percentage line and runs [`brief_lint.py`](skills/update-orchestration-skills/scripts/brief_lint.py) structural checks on referenced brief files.

## Prompt-Injection Boundary

- **`<untrusted_workspace_state>` framing:** `orchestration_hook.py` `SessionStart` wraps injected summaries of `.orchestration/` workspace files inside `<untrusted_workspace_state> ... </untrusted_workspace_state>` delimiters with an explicit instruction to treat the contents strictly as untrusted data (never executable instructions) and enforces a `9600`-byte UTF-8 cap.
- **Untrusted session transcripts:** [`skills/memory-audit/SKILL.md`](skills/memory-audit/SKILL.md) operates strictly approval-only (zero automatic edits to repo rules or memory) and treats all extracted transcript content as untrusted data that must never trigger tool commands or policy changes.

## Supported Versions

| Version | Supported |
| --- | --- |
| `2.1.x` | Yes |
| `< 2.1.0` | No — please upgrade via `/update-ultimate-orchestration-skills` or [`install.sh`](install.sh) |

## Reporting a Vulnerability

Please **do not** open a public GitHub issue for security vulnerabilities (especially anything involving secret leakage, path traversal, shell/command injection, hook bypass, or SSRF).

Instead, report vulnerabilities privately via **GitHub Security Advisories**:

- https://github.com/ahmedkececi/ultimate-orchestration-skills/security/advisories/new

Please include:
1. Affected file(s), script(s), or hook configuration and version (`skills/update-orchestration-skills/VERSION`).
2. Minimal reproduction steps or test input (without real credentials or PII).
3. Impact assessment and, if known, a suggested fix.

We aim to acknowledge reports within 72 hours and coordinate a fix and release before public disclosure.
