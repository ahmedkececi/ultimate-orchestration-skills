# Project orchestration profile example (Neon in Antigravity)

Copy this file to `.orchestration/project-profile.md` in your repository and replace the sample values with the lanes, paths and commands approved for your project. Keep the pools you use and list their approved worker configurations below. Store secret values in your project's secret manager or environment variables, never in this file.

Reference the saved profile from your repository instructions (`AGENTS.md` or `CLAUDE.md`):

```markdown
## Orchestration
Read `.orchestration/project-profile.md` before delegating or switching pools.
```

| Setting | Example configuration (edit for your project) |
| --- | --- |
| Project instruction files | `AGENTS.md`, `CONTRIBUTING.md` |
| Manager | Orchestrator (Neon), or `gemini-4-neon` at `high` effort when selectable in Antigravity |
| Authorized workers | 1) **Codex pool (`codex-sub`)**: `gpt-6.2-sol` (`high`/`xhigh`) via `codex exec`, read/write code, internal data allowed.<br>2) **Claude pool (`claude-sub`)**: `Claude Opus 5.6` (`medium`/`high`) and `Claude Sonnet 5.6` (`medium`/`high`, confirm exact IDs in client) via `claude -p`, read/write code, restricted data allowed.<br>3) **Antigravity/Gemini pool (`agy-sub`)**: `gemini-4-neon` (`high`) and `gemini-4-hydrogen` (`high`) via Native Swarm or `agy` for PDFs, media, screenshots, wide reading, factual checks and isolated cross-family review of GPT/Claude edits. *(Add metered DeepSeek API lanes here only if authorized.)* |
| Default execution | Codex `gpt-6.2-sol` (`high`) for clear-spec coding, paired with Claude Opus (`medium`) or Claude Sonnet (`high`) so Antigravity quota stays reserved for the manager and cross-family reviews |
| Measurement data | `.orchestration/model-measurements.md` (refresh via `/uos-benchmarks`). Override: require verified coding scores on the same cohort before swapping primary implementation lane. |
| Independent review | Fresh worker from a different model family than the author (e.g., Claude Opus `high` reviews Gemini/Neon or GPT edits). Add a separate worker lane for an isolated Neon review of GPT/Claude edits if you authorize it. Same-family fallback allowed only with explicit `same-family review` label. |
| Data policy | **Public/Internal**: Antigravity, Codex and Claude pools. **Restricted/PII**: Claude pool only (or local only). **Publishable only**: metered third-party APIs (e.g., DeepSeek). |
| Workspace | Writable paths: `src/`, `tests/`, `docs/`. Read-only: `infra/prod/`, `.github/workflows/`. Branch convention: `feat/<topic>` or `fix/<topic>`. Local dev server allowed on `127.0.0.1` only. |
| Restricted paths | Paths excluded from external/non-Claude runners (e.g., `.env*`, `secrets/`, `data/pii/`). Strip secrets from every brief regardless of destination. |
| Verification | Lint: `ruff check .` · Focused tests: `pytest tests/unit` · Full suite: `pytest` · Build: `npm run build` |
| End-to-end verification | `.agents/skills/verify/SKILL.md` *(how to start the app, use the changed part, try something that should fail and show the output; or name a command)* |
| Principles | *(optional, short, read when relevant)* `docs/PRODUCT.md`, `docs/DESIGN.md`, `docs/SECURITY.md` (what matters, what does not, threat model) |
| Usage and spending | Refresh pool readings with `read_quota.py --source all --write` when all three readers (Codex, Claude, Antigravity) are authorized — otherwise `--source codex\|claude\|antigravity --write` per authorized pool — or `--source manual` for pools it cannot read, then check `.orchestration/provider-state.json` right before dispatching each unit (`resolve_lanes.py --unit-size <xs\|s\|m\|l\|xl>`) and right after it finishes (`--record-burn`). **Unified thresholds (both 5-hour and weekly)**: move at `90%`, stop at `95%` (block `projected-overflow` >= `95%`). Metered API cap: `$0` (subscriptions only; if enabling an API, name the env var e.g. `DEEPSEEK_API_KEY` and set a hard monthly cap). |
| Decision gates | Maintainer approval required for DB schema migrations, auth/security changes, dependency major bumps, production deploys and force-pushes. |
| External actions | Forbidden for workers (`git push`, package publish, external API mutations, live DB migrations, destructive deletes outside writable paths, sending email or messages, spending money or credits); coordinator + explicit operator approval only. |
| Handoff | Checkpoint: `.orchestration/orchestration-checkpoint.md` (commit it, `<= 8 KB`) · Ledger: `.orchestration/orchestration-ledger.md` (commit it) · Target rejects: `.orchestration/target-rejects.json` (commit it) · Update-safe local overrides: `.orchestration/skill-local/<skill>.md` · Git-ignored local state: `.orchestration/provider-state.json`, `.orchestration/manager-lock.json`, `.orchestration/update-check.json`, `.orchestration/session-stamp.json`, and `.orchestration/autonomous-*.md` · First check after transfer: `session_audit.py --workspace .`, `manager_lock.py status` / `claim`, and focused test command from checkpoint. |
| Task backlog | `.orchestration/backlog.md` *(default if the repo has no existing tracker; if the repo already maintains a single source of truth such as `docs/TODO.md`, `ROADMAP.md`, or `docs/backlog.md`, point here instead — never create a duplicate list)* |
| Deferred verification queue | *(optional, e.g., `docs/verification-queue.md` or `§2` inside the task backlog)* — live-environment checks, visual audits, and batched cross-family reviews deferred to milestone/pre-release; per-unit checks run only targeted tests/lint/build. |
| Source control | Manager reviews diffs and decides when to commit; workers never run `git commit` or `git push`. Preserve unrelated working-tree changes. |

For any new lane, check the installed runner's `--help` and run one read-only verification task before assigning file edits or batches. A credential reference may name an environment variable (such as `DEEPSEEK_API_KEY`); keep its value out of this file.

## Machine-readable worker authorization

`resolve_lanes.py` reads this block from the project's saved profile. Replace
the sample entries with workers you have explicitly approved. Use an exact
catalog model ID and an effort verified in the selected runner. Set `pool` to
the matching quota pool. `runner` describes the approved launcher and the
resolver only reports it. List the permitted `roles` from `coding`,
`reasoning`, `accuracy`, `knowledge`, and `review`. Set
`"restricted_data": true` only if your project allows that worker to receive
restricted data. Omitting it keeps restricted data out of that lane.

Use `pool: "codex"` for Codex model entries. For a named Codex home, pass its `codex-<name>` state key as `--account`. A configured `codex` state entry adds a shared quota check. Use `--candidate-pool` when `MODEL:EFFORT` matches several pools. Declare the optional `"family": "claude"` on a Claude model when the model ID is an alias or the hosting pool could obscure its family.

Include only worker configurations suitable for delegation. Keep workspace
access, data handling and billing rules in the profile above. A profile
without this block produces an advisory ranking. An empty array explicitly
authorizes zero workers.

To follow the shared list instead of keeping your own, use an object in place of the
array. A skill update then brings new models and efforts for the pools you authorize,
and never adds a pool:

```text
{"extends": "default", "pools": ["claude", "codex", "gemini"],
 "restricted_data_pools": ["claude"], "remove": ["gemini-4-hydrogen"],
 "runners": {"gemini": "agy"}, "add": []}
```

`remove` takes `MODEL` or `MODEL:EFFORT`. A row in `add` replaces the shared row with the
same model and effort. `resolve_lanes.py --list-lanes` prints the result.

<!-- orchestration-lanes:v1 -->
```json
[
  {"model": "gpt-6.2-sol", "effort": "high", "pool": "codex", "runner": "codex exec", "roles": ["coding", "review"]},
  {"model": "gpt-6.2-sol", "effort": "xhigh", "pool": "codex", "runner": "codex exec", "roles": ["reasoning"]},
  {"model": "claude-opus-5-6", "effort": "medium", "pool": "claude", "runner": "claude -p", "roles": ["coding"], "restricted_data": true},
  {"model": "claude-opus-5-6", "effort": "high", "pool": "claude", "runner": "claude -p", "roles": ["coding", "reasoning", "review"], "restricted_data": true},
  {"model": "claude-sonnet-5-6", "effort": "medium", "pool": "claude", "runner": "claude -p", "roles": ["coding"], "restricted_data": true},
  {"model": "claude-sonnet-5-6", "effort": "high", "pool": "claude", "runner": "claude -p", "roles": ["coding"], "restricted_data": true},
  {"model": "gemini-4-neon", "effort": "high", "pool": "gemini", "runner": "Native Swarm", "roles": ["knowledge", "accuracy", "review"]},
  {"model": "gemini-4-hydrogen", "effort": "high", "pool": "gemini", "runner": "Native Swarm", "roles": ["knowledge", "accuracy"]}
]
```

For easy work, this optional block sets a score floor of 75 and favors lanes outside the manager's pool. Set `easy_floor` to `null` to turn the floor off.

<!-- orchestration-routing:v1 -->
```json
{"easy_floor": 75, "manager_pool": "gemini"}
```
