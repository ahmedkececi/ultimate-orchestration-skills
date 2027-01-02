---
name: qb-close
argument-hint: "claude|chatgpt|gemini|deepseek|off [hours, such as 5h]"
description: >-
  Stop all delegated work to one subscription during orchestration: /qb-close claude, chatgpt or gemini, and /qb-close off opens it again. Use only when the operator asks to close or reopen a pool.
---

# Close a quota pool

The operator decides which pool to close. Never close or open one yourself. A coordinator may suggest it in one line.

`<skills>` is the folder that holds this skill. The script belongs to `qb-benchmarks`, which must be installed beside it. Run it from the project root.

This changes one preference of this project, in `.orchestration/pool-limits.json`. It does not touch the subscription, its sign-in or workers that already run, and `off` ends it.

| Operator writes | Command |
| --- | --- |
| `/qb-close claude` (or `chatgpt`, `gemini`, `deepseek`) | `python3 -I -B <skills>/qb-benchmarks/scripts/pool_limits.py --workspace . close claude` |
| `/qb-close claude 5h` | the same with `--hours 5` |
| `/qb-close off` or `/qb-close off claude` | `... open` or `... open claude` |
| `/qb-close` | `... status` |

Then tell the operator in one line what is closed and until when.

- A closed pool gets no delegated work at all: no sub-agents, no CLI workers, no reviews, no fallback.
- The coordinator's own session is not affected, even when it runs on that pool. It keeps thinking, writing briefs and reviewing, and sends the work elsewhere.
- Workers that already run may finish. Ask the operator before stopping one.
- Some work may have no lane left, for example restricted data when Claude is closed. Hold that unit and tell the operator. Do not send it to a pool that may not see it.

`/qb-close` and `/qb-protect` share `.orchestration/pool-limits.json`. Closing a protected pool replaces the protection. To protect a closed pool, the operator must first reopen it with `/qb-close off claude` (use the pool's name) or wait for the closure to expire.

See [project decisions and saved sources](references/records.md) only when needed.
