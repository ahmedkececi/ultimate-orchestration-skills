---
name: uos-protect
argument-hint: "claude|chatgpt|gemini|deepseek|off [hours, such as 5h]"
description: >-
  Save one subscription's quota during orchestration: /uos-protect claude, chatgpt or gemini moves delegated work to the other pools, and /uos-protect off ends it. Use only when the operator asks to protect or spare a pool.
---

# Protect a quota pool

The operator decides which pool to save. Never turn protection on or off yourself. A coordinator may suggest it in one line.

`<skills>` is the folder that holds this skill. The script belongs to `uos-benchmarks`, which must be installed beside it. Run it from the project root.

This changes one preference of this project, in `.orchestration/pool-limits.json`. It does not touch the subscription, its sign-in or workers that already run, and `off` ends it.

| Operator writes | Command |
| --- | --- |
| `/uos-protect claude` (or `chatgpt`, `gemini`, `deepseek`) | `python3 -I -B <skills>/uos-benchmarks/scripts/pool_limits.py --workspace . protect claude` |
| `/uos-protect claude 5h` | the same with `--hours 5` |
| `/uos-protect off` or `/uos-protect off claude` | `... unprotect` or `... unprotect claude` |
| `/uos-protect` | `... status` |

Then tell the operator in one line what is protected and until when.

- Lanes of a protected pool come last. The gate refuses them while a healthy lane in another pool can take the work.
- The pool still gets work that nothing else can take, such as restricted data that only Claude may see. To stop that too, the operator uses `/uos-close`.
- An independent review stays independent: a reviewer from the author's own model family never replaces a protected one.
- The coordinator's own session keeps using its pool.
- A closed pool refuses protection. The operator must first reopen it with `/uos-close off claude` (use the pool's name) or wait for the closure to expire. Closing a protected pool replaces the protection.

The setting is local to the project, in `.orchestration/pool-limits.json`. Keep that file in `.gitignore`.
