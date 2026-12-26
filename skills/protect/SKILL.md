---
name: protect
description: >-
  Save one subscription's quota during orchestration: /protect claude, /protect chatgpt or /protect gemini moves work to the other pools, and /protect off ends it. Use only when the operator asks to protect or spare a pool.
---

# Protect a quota pool

The operator decides which pool to save. Never turn protection on or off yourself. A coordinator may suggest it in one line.

`<skills>` is the folder that holds this skill. The script belongs to `update-orchestration-skills`, which must be installed beside it.

| Operator writes | Run from the project root |
| --- | --- |
| `/protect claude` (or `chatgpt`, `gemini`, `deepseek`) | `python3 -I -B <skills>/update-orchestration-skills/scripts/protect.py --workspace . on claude` |
| `/protect claude 5h` | the same with `--hours 5` |
| `/protect off` or `/protect off claude` | `... protect.py --workspace . off` or `... off claude` |
| `/protect` | `... protect.py --workspace . status` |

Then tell the operator in one line what is protected and until when.

## What it changes

- `resolve_lanes.py` puts lanes of a protected pool last and refuses to dispatch to them while a healthy lane in another pool can take the work.
- A protected pool still gets work that nothing else can take, such as restricted data that only Claude may see.
- An independent review stays independent: a reviewer from the author's own model family never replaces a protected one.
- It does not limit the coordinator's own session, which keeps using its pool.
- With no protection, lanes are chosen by measured score, then by headroom among equal scores.

The setting is local to the project, in `.orchestration/protected-pools.json`. Add that file to `.gitignore`.
