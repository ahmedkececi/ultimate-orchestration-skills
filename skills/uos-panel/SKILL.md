---
name: uos-panel
argument-hint: "[t]"
description: >-
  Open the UOS panel with quota, accounts, units and spend: /uos-panel in the browser, /uos-panel t in a terminal. Use only when the operator asks to open or see the panel.
---

# Open the panel

`<skills>` is the folder that holds this skill. The script belongs to `uos-benchmarks`, which must be installed beside it. Run one command from the project root. Read nothing else first.

| Operator writes | Command |
| --- | --- |
| `/uos-panel` | `python3 -I -B <skills>/uos-benchmarks/scripts/uos.py` |
| `/uos-panel t` | `python3 -I -B <skills>/uos-benchmarks/scripts/uos.py t --window` |

Add `--lang tr` or `--lang en` for the language of this chat. It is remembered for the next time.

- The browser panel runs on its own and stops ten minutes after its page is closed. Give the operator the printed link, because a remote or sandboxed session may not open a browser. The link holds an access token, so write it nowhere else.
- If this client can run a command in a terminal panel beside the chat, run the second command there without `--window`.
- In Codex, run the command outside the sandbox from the start, with a request for approval. The sandbox blocks the panel's local server and its window.
- The script also writes the short command `uos` for the operator's own terminal. If the output names it, repeat that line once. If not, do not mention it.
- If the operator's terminal does not find `uos`, run the script with `--setup`. It prints the folder that is missing in `PATH`. Offer to add that folder to the shell profile and do it only after a yes. If it prints nothing, another program already has this name.

Then say in one line that the panel is open. Do not describe its content.
