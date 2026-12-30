# All features

[Türkçe](features.tr.md) · [Back to the README](../README.md)

Each of the 48 features links to its guide. Commands that you type in the terminal start with `uos`. Commands with `/` go into the chat. In Codex, use `$` in place of `/`.

<details><summary>Choosing the model (9)</summary>

- [Quota check before every task](../skills/uos-benchmarks/references/quota-routing.md#use-current-readings). UOS reads your five-hour and weekly quota. At 90% it looks for another model. At 95% it stops assigning new work to that account. Finished tasks improve the estimates.
- [Choice by results](../skills/uos-benchmarks/references/quota-routing.md#scores-and-outcomes). Published test scores and the quota left decide which model gets the task. With enough history, a model that keeps failing in your project moves down.
- [Reasons and preview](../skills/uos-benchmarks/references/quota-routing.md#read-the-decision). `uos why NAME` shows the score, remaining quota and up to three alternatives for a task. Add `--role` and `--unit-size` to see which model has room before you start.
- [Easy and high-stakes work](../skills/uos-benchmarks/references/quota-routing.md#read-the-decision). `--difficulty easy` accepts a model that is good enough. Use it only for clear, non-sensitive work. `--high-stakes` requires an independent review. Workers start only when `decision.can_start` is true.
- [Expiring quota first](../skills/uos-benchmarks/references/quota-routing.md#read-the-decision). Among equally good models, the one whose weekly quota restarts within 48 hours goes first if enough is left.
- [Protect or close a subscription](../skills/uos-protect/SKILL.md). `/uos-protect` keeps one for work nobody else can take. `/uos-close` gives it no new work. Add `5h` to end either by itself.
- [Your own pick](../skills/uos-benchmarks/references/run.md). `--candidate MODEL:EFFORT` names the model and effort. UOS does not replace it unless you add `--or-other`.
- [Track record](../skills/uos-benchmarks/references/quota-routing.md#scores-and-outcomes). `outcomes.py report` shows how often each model’s first delivery was accepted here, with the usual time and quota.
- [Plan for several tasks](../skills/uos-benchmarks/references/planning.md). `uos plan` (`plan.py`) orders up to twelve tasks. It shows which fit in your remaining quota and which need the same files.
</details>
<details><summary>Doing the work (10)</summary>

- [One task from start to finish](../skills/uos-benchmarks/references/run.md). `uos run start` checks the brief, picks a model, starts it, runs your checks and allows one correction. `--dry-run` shows the model without starting.
- [Small edits without a handoff](../skills/uos-opus/SKILL.md#the-manager-rule). The coordinator may make a small, clear edit itself if a check can prove it. Security, live data and similar work still go to another model.
- [Workers you start yourself](../skills/uos-benchmarks/references/unit-workflow.md). `unit.py start` reserves quota and files for them. `unit.py finish` checks the result and records whether you accept, reject or cancel it.
- [Handoff of unfinished work](../skills/uos-benchmarks/references/run.md). If quota, login or time runs out, another allowed model can continue with the same files. UOS can hand off a task at most twice.
- [Recovery from errors](../skills/uos-benchmarks/references/run.md). UOS retries after network or server errors. If a Claude or Codex worker stays silent for ten minutes, UOS stops it and looks for a replacement. `uos run resume` continues after a crash.
- [Undo and redo](../skills/uos-benchmarks/references/run.md). `uos undo --unit NAME` restores the task’s files from before the work. `--redo` reverses that. If you changed them after the checks, it stops. Files that Git ignores are not covered.
- [Separate copies](../skills/uos-benchmarks/references/run.md). With `--copy` your files stay untouched until `uos run land`. `uos run combine` puts several copies together, runs the checks you name and lists conflicts.
- [Queue and overnight work](../skills/uos-overnight/SKILL.md). `uos queue work` runs tasks in order, up to four at a time. A task can wait for another. No new tasks start after the hour you set. `/uos-overnight` saves open decisions for the morning.
- [One task list](../skills/uos-benchmarks/references/todo.md). Your project has one Markdown task list. Use `uos todo` or either panel to see, add or finish tasks, or send them to the coordinator.
- [Cloud workers](../skills/uos-benchmarks/references/cloud-units.md). `cloud_unit.py` hands a task to a provider’s cloud. With Claude and Antigravity you run one command yourself. The change comes back as a patch that you test on your computer. *Not yet tried with a real cloud task.*
</details>
<details><summary>When quota runs out or you are away (5)</summary>

- [Next coordinator](../skills/uos-benchmarks/references/relay.md). Turn on automatic handover in the panel and set the order. When your chat runs out of quota, the next eligible AI can use the handover note to take over, start tasks and check them. “Hand over now” switches managers immediately. *Not yet tried with a quota that really ran out.*
- [Chat with the new coordinator](../skills/uos-benchmarks/references/relay.md). In **Chat**, you can follow the manager’s work, write to it and edit sent messages. You can also continue your Claude Code, Codex or Antigravity chat here. Allow or deny steps in Claude Code and Codex (tried with Claude Code only). Antigravity permissions stay in the app. Take the project back at any time.
- [You choose when it asks](../skills/uos-benchmarks/references/relay.md). “Ask me” is the default. In “Approve for me” the manager decides and commits on its own. It asks before pushing or publishing. “Full access” lets it do those too for eight hours.
- [UOS on your phone](../skills/uos-benchmarks/references/relay.md#phone). Pair once with a QR code. The panel becomes a phone app with notifications. Tailscale keeps the connection private. The panel stays off the public internet. *Tried on an iPhone, not yet on Android.*
- [`/uos-awake`](../skills/uos-awake/SKILL.md). Tell your manager you are leaving or use this command. Your computer stays awake for 12 hours so phone messages can reach it. Keep your laptop lid open.
</details>
<details><summary>Proving the result (5)</summary>

- [Checks before and after](../skills/uos-benchmarks/references/unit-workflow.md). UOS runs your checks itself. It names a check that already passed before the work, common signs of weakened tests and results that are out of date.
- [Agreed files only](../skills/uos-benchmarks/references/unit-workflow.md). Each task names its files. A change outside them blocks acceptance, and two tasks cannot hold the same file.
- [Independent review](../skills/uos-benchmarks/references/run.md). By default, a model from another family must approve high-stakes work. This also applies to file or folder names that include words like login, payment or migration. `uos review off` turns the rule off for your project.
- [Limit on repeated failure](../skills/uos-opus/references/delegation-and-verification.md). After repeated rejections a task is parked until you decide, whichever model tried it.
- [Project check recipe](../skills/uos-benchmarks/scripts/recipe.py). `recipe.py draft` suggests how to start the project, use it, prove a change and clean up. Reviewers get a short part of it.
</details>
<details><summary>Accounts and sharing (3)</summary>

- [Several accounts](../skills/uos-benchmarks/references/accounts.md). UOS finds your logins, keeps their quotas apart and uses another listed account when one is full. You can also switch by hand. *Switching was not yet tried with a second real Claude or Gemini account.*
- [Several projects and computers](../skills/uos-benchmarks/references/shared-work.md#one-subscription-several-computers). Once you turn it on, `shared_quota.py` counts work that your other projects and computers have already reserved. *Not yet tried on two real computers.*
- [Teamwork](../skills/uos-benchmarks/references/shared-work.md#one-project-several-people). `team_work.py` uses a synced folder to show who is working on each file. It blocks new tasks on those files. A late sync can miss a conflict. *Not yet tried on two real computers.*
</details>
<details><summary>More models and cost (5)</summary>

- [Your own API models](../skills/uos-benchmarks/references/connect-ai.md). `connect_ai.py` connects models such as DeepSeek, or a local one, through a compatible API after a small trial. The key stays in your environment. `uos rename` gives the connection a name. *Not yet tried with a real provider account.*
- [API budgets](../skills/uos-benchmarks/references/connect-ai.md). A connection can have a monthly or total budget in dollars or tokens, also shared by several projects. `uos budget` shows or changes it. New work stops at 95%. A running job can still go over.
- [New models and scores](../skills/uos-benchmarks/references/collection.md). `/uos-benchmarks` looks for new models, their scores and API prices, and imports your own measurements. `refresh.py --preview` shows the effect first. `/uos-add-provider` adds a provider.
- [What your use is worth](../examples/live-panel.md#spend). The Spend tab and `spend.py` price your local token use as if you had paid for the API. The Gemini part is an estimate.
- [With and without UOS](../evals/README.md). `evals/run.py` and `evals/grade.py` compare a model’s decisions with and without UOS, or two models, with time and tokens. It uses your quota.
</details>
<details><summary>Monitoring (3)</summary>

- [Live panel](../examples/live-panel.md). Open the panel in a browser with `uos` or in a terminal with `uos t` (`panel.py`). See accounts, quota, checks and cost per task. The panel estimates how long your quota will last at this pace and shows what happened while it was closed. The browser also has a task board.
- [Notices](../examples/live-panel.md#terminal-panel). The terminal panel can notify you on the computer. Off at first.
- [Health checks](../skills/uos-benchmarks/references/scheduled-check.md). `uos doctor` finds setup problems and their repair step. `session_audit.py` checks readiness before unattended work, context size, tracked local files and old reservations. It can run weekly.
</details>
<details><summary>Memory and safety (8)</summary>

- [Memory review](../skills/uos-memory/SKILL.md). UOS suggests saving corrections and decisions from your Claude Code, Codex and Antigravity chats as project notes. It finds forgotten tasks and outdated rules. Say “ok” to start a review using your Claude quota. `uos memory undo` reverses it. `uos memory auto off` stops the offers.
- [Continue in a new chat](../examples/autonomous-and-hooks.md#english). A checkpoint file keeps the state of the work, and a lock allows one coordinator at a time. In long chats the hook suggests a new one.
- [Decisions and sources](../skills/uos-close/references/records.md). Ask the chat to save a project decision or a useful link. It is read only when needed.
- [Action checks](../examples/autonomous-and-hooks.md#english). `orchestration_hook.py` asks before common risky commands and keeps common key files closed. Add your own rules in `.orchestration/action-gate.json`. It can miss some commands.
- [Reminders](../examples/autonomous-and-hooks.md#english). The hook reminds the coordinator of finished tasks that are still open. You can also turn on reminders about unsaved corrections and limit commits that change only records.
- [Limits for private data](../skills/uos-opus/references/cli-lanes-and-ledger.md). Work that you mark as restricted goes only to models your project profile allows for it. UOS does not recognise private files by itself.
- [Shorter command output](../skills/uos-benchmarks/references/long-output.md). An experimental Claude Code feature shortens very long Bash output. It hides common secrets and saves a copy locally. It is off by default. `json_query.py` reads only the part of a large JSON file you need.
- [Signed updates](../examples/workspace-and-faq.md#updating-installed-skills). For copied skills, new versions install between sessions when no work is open. If its start check fails, the old one comes back. Your own notes in `.orchestration/skill-local/` stay as they are.
</details>

## Size of the skill text
**Upfront skill text** is **87.3–88.0% smaller** across the five coordinators when they read reference files only as needed. Measured 2026-12-30 by counting UTF-8 bytes in each `SKILL.md` alone and with its `references/*.md` files. [Reproduce the measurement](../tests/test_matrix.py).

This measures file size. Token use depends on what the chat reads. Subscription quota depends on the plan and model. The quota numbers in the demo are sample starting estimates. [Model scores](../skills/uos-benchmarks/references/model-measurements.md#historical-routing-reference)
