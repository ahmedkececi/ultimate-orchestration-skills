---
name: qb-awake
argument-hint: "[hours, such as 5h | off]"
description: >-
  Keep the computer awake while the operator is away, so messages from the phone still arrive: /qb-awake, and /qb-awake off ends it. Use when the operator asks for it, or says they are leaving the computer while work goes on or that they will continue from the phone.
---

# Keep the computer awake

`<skills>` is the folder that holds this skill. The script belongs to `qb-benchmarks`, which must be installed beside it.

| Operator writes | Command |
| --- | --- |
| `/qb-awake`, or says they are leaving | `python3 -I -B <skills>/qb-benchmarks/scripts/awake.py` |
| `/qb-awake 5h` | the same with `--hours 5` |
| `/qb-awake off`, or is back at the computer | `... off` |

Add `--lang tr` or `--lang en` for the language of this chat. In Codex, run the command outside the sandbox with a request for approval.

- When the operator says they are leaving, run it without asking and tell them the printed line. Do not run it for a short break or if they want the computer to sleep.
- It is a temporary request to the computer, not a setting. It ends with `off` or by itself after 12 hours. It changes no system setting and the screen may still turn off.
- Never say it works with a closed laptop lid.
