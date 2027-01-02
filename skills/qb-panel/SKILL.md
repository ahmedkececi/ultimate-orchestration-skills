---
name: qb-panel
argument-hint: "[t]"
description: >-
  Open the Quebee panel with quota, accounts, units and spend: /qb-panel in the browser, /qb-panel t in a terminal. Use only when the operator asks to open or see the panel.
---

# Open the panel

`<skills>` is the folder that holds this skill. The script belongs to `qb-benchmarks`, which must be installed beside it. Run one command from the project root. Read nothing else first.

| Operator writes | Command |
| --- | --- |
| `/qb-panel` | `python3 -I -B <skills>/qb-benchmarks/scripts/qb.py` |
| `/qb-panel t` | `python3 -I -B <skills>/qb-benchmarks/scripts/qb.py t --window` |

Add `--lang tr` or `--lang en` for the language of this chat. It is remembered for the next time.

- The browser panel runs on its own and stops ten minutes after its page is closed. Give the operator the printed link, because a remote or sandboxed session may not open a browser. The link works only on this computer and only until the panel stops. It holds the panel's own access key, so write it nowhere else.
- If this client can run a command in a terminal panel beside the chat, run the second command there without `--window`.
- The Codex sandbox blocks the panel's local server and its window. So in Codex, ask the operator from the start to approve this one command outside the sandbox. Without that approval the panel does not open.
- The script also writes the short command `qb` for the operator's own terminal: one small file that they can delete at any time. If the output names it, pass that line on once.
- If the operator's terminal does not find `qb`, run the script with `--setup`. It prints the folder that is missing in `PATH`. Offer to add that folder to the shell profile. Leave the profile as it is unless the operator says yes. If it prints nothing, another program already has this name.

Then say in one line that the panel is open. Do not describe its content.
