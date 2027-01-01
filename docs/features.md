# All features

[Türkçe](features.tr.md) · [Back to the README](../README.md)

Each of the 48 features links to its guide. Commands that you type in the terminal start with `uos`. Commands with `/` go into the chat. In Codex, use `$` in place of `/`.

<details><summary>Choosing the model (9) · Find a model with enough quota for your job.</summary>

- [Quota check before every task](../skills/uos-benchmarks/references/quota-routing.md#use-current-readings). UOS checks actual and projected five-hour and weekly usage. At 90% it looks elsewhere. At 95% it stops new assignments to that account. Finished jobs help it estimate the next one.
- [Choice by results](../skills/uos-benchmarks/references/quota-routing.md#scores-and-outcomes). Published test scores and the quota left decide which model gets the task. With enough history, a model that keeps failing in your project moves down.
- [Reasons and preview](../skills/uos-benchmarks/references/quota-routing.md#read-the-decision). `uos why NAME` shows the score, remaining quota and up to three alternatives for a task. Add `--role` and `--unit-size` to see which model has room before you start.
- [Easy and high-stakes work](../skills/uos-benchmarks/references/quota-routing.md#read-the-decision). `--difficulty easy` accepts a model that is good enough. Use it only for clear, non-sensitive work. `--high-stakes` requires an independent review. Workers start only when `decision.can_start` is true.
- [Expiring quota first](../skills/uos-benchmarks/references/quota-routing.md#read-the-decision). Among equally good models, the one whose weekly quota restarts within 48 hours goes first if enough is left.
- [Protect or close a subscription](../skills/uos-protect/SKILL.md). `/uos-protect claude` saves Claude for jobs only it can take. `/uos-close claude` stops new assignments. Add `5h` to end either by itself.
- [Your own pick](../skills/uos-benchmarks/references/run.md). `--candidate MODEL:EFFORT` names the model and effort. UOS does not replace it unless you add `--or-other`.
- [Track record](../skills/uos-benchmarks/references/quota-routing.md#scores-and-outcomes). `outcomes.py report` shows how often each model’s first delivery was accepted here, with the usual time and quota.
- [Plan for several tasks](../skills/uos-benchmarks/references/planning.md). `uos plan` (`plan.py`) orders up to twelve tasks. It shows which fit in your remaining quota and which need the same files.
</details>
<details><summary>Doing the work (10) · Start several jobs and take back just one.</summary>

- [One task from start to finish](../skills/uos-benchmarks/references/run.md). `uos run start` checks your brief, selects a worker and runs your tests before and after the edits. If a test fails afterwards, the worker can get one correction. Preview the choice with `--dry-run`.
- [Small edits without a handoff](../skills/uos-opus/SKILL.md#the-manager-rule). Your own chat can make small, clear edits itself if it can check them. Security, live data and similar work still go to another model.
- [Workers you start yourself](../skills/uos-benchmarks/references/unit-workflow.md). `unit.py start` reserves quota and files for them. `unit.py finish` checks the result and records whether you accept, reject or cancel it.
- [Handoff of unfinished work](../skills/uos-benchmarks/references/run.md). If quota, login or time runs out, another allowed model can continue with the same files. UOS can hand off a task at most twice.
- [Recovery from errors](../skills/uos-benchmarks/references/run.md). UOS retries network and server errors. After ten minutes of silence from a Claude or Codex subscription worker, it looks for a replacement. Use `uos run resume` after a crash.
- [Undo and redo](../skills/uos-benchmarks/references/run.md). `uos undo --unit NAME` restores the task’s files from before the work. `--redo` reverses that. If you changed them after the checks, it stops. Files that Git ignores are not covered.
- [Separate copies](../skills/uos-benchmarks/references/run.md). Use `--copy` alone to review a worker’s changes before bringing them back with `uos run land`. Use `uos run combine` to check several copies together for conflicts. Connected API workers must work in the project.
- [Queue and overnight work](../skills/uos-overnight/SKILL.md). `uos queue work` runs tasks in order, up to four at a time. A task can wait for another. No new tasks start after the hour you set. `/uos-overnight` saves open decisions for the morning.
- [One task list](../skills/uos-benchmarks/references/todo.md). Your project has one Markdown task list. Use `uos todo` or either panel to see, add or finish tasks, or send them to the manager.
- [Cloud workers](../skills/uos-benchmarks/references/cloud-units.md). `cloud_unit.py` hands a task to a provider’s cloud. With Claude and Antigravity you run one command yourself. The change comes back as a patch that you test on your computer.
</details>
<details><summary>When quota runs out or you are away (5) · Keep the project moving from your phone.</summary>

- [Next manager](../skills/uos-benchmarks/references/relay.md). In **Managers**, turn on automatic handover and choose how much quota to leave in each account. Set your own order or tick **Automatic** to check quotas afresh and choose by renewal time and quota left. **Hand over now** switches immediately.
- [Chat in the panel](../skills/uos-benchmarks/references/relay.md). Turn on **Write to your chat from here** with or without handover. Reply to quotes, edit messages and answer permission requests from Claude Code or Codex in **Chat**. Antigravity permissions stay in the app.
- [You choose when it asks](../skills/uos-benchmarks/references/relay.md). **Ask me** is the default. With **Approve for me**, the manager decides and commits but asks before pushing or publishing. **Full access** also allows pushes and releases on the current linked branch for eight hours, then returns to **Approve for me**.
- [UOS on your phone](../skills/uos-benchmarks/references/relay.md#phone). Connect both devices to Tailscale and scan the QR code in **Settings** once. Keep the computer on. A paired phone can receive notices, switch projects and approve a push or release.
- [`/uos-awake`](../skills/uos-awake/SKILL.md). Tell your manager you are leaving or use this command. Your computer stays awake for 12 hours so phone messages can reach it. Keep your laptop lid open.
</details>
<details><summary>Proving the result (5) · See what changed and which tests passed.</summary>

- [Checks before and after](../skills/uos-benchmarks/references/unit-workflow.md). UOS runs your checks itself. It names a check that already passed before the work, common signs of weakened tests and results that are out of date.
- [Agreed files only](../skills/uos-benchmarks/references/unit-workflow.md). Each task names its files. A change outside them blocks acceptance, and two tasks cannot hold the same file.
- [Independent review](../skills/uos-benchmarks/references/run.md). By default, a model from another family must approve high-stakes work. This also applies to file or folder names that include words like login, payment or migration. `uos review off` turns the rule off for your project.
- [Limit on repeated failure](../skills/uos-opus/references/delegation-and-verification.md). After repeated rejections a task is parked until you decide.
- [Project check recipe](../skills/uos-benchmarks/scripts/recipe.py). `recipe.py draft` suggests how to start the project, use it, prove a change and clean up. Reviewers get a short part of it.
</details>
<details><summary>Accounts and sharing (3) · See who has reserved quota or files.</summary>

- [Several accounts](../skills/uos-benchmarks/references/accounts.md). UOS lists your logins and keeps their quotas separate. When one account lacks room for a new job, UOS can switch to a spare you added. Check each provider’s terms first.
- [Several projects and computers](../skills/uos-benchmarks/references/shared-work.md#one-subscription-several-computers). Once you turn it on, `shared_quota.py` counts work that your other projects and computers have already reserved.
- [Teamwork](../skills/uos-benchmarks/references/shared-work.md#one-project-several-people). `team_work.py` uses a synced folder to show who is working on each file. It blocks new tasks on those files. A late sync can miss a conflict.
</details>
<details><summary>More models and cost (5) · Bring your own models and set a budget.</summary>

- [API and local models](../skills/uos-benchmarks/references/connect-ai.md). On your computer, choose **Add with an API key** in **General** or **Managers**. Pick a provider or enter a compatible address, such as a local model’s URL. Claude Code handles Anthropic Messages and Codex handles Responses. Check the cost before the file test, which can incur charges even if it fails. Enable the account in **Managers** to let it manage.
- [API budgets](../skills/uos-benchmarks/references/connect-ai.md). Set a total in tokens or, for models with prices, dollars. Managers and workers share it. The panel lets you change the limit or replace the key. For monthly or shared budgets use `connect_ai.py`. Check usage with `uos budget`. Running jobs can overshoot, so set a hard cap with the provider.
- [New models and scores](../skills/uos-benchmarks/references/collection.md). `/uos-benchmarks` looks for new models, their scores and API prices, and imports your own measurements. `refresh.py --preview` shows the effect first. `/uos-add-provider` adds a provider.
- [What your use is worth](../examples/live-panel.md#spend). The Spend tab and `spend.py` price your local token use as if you had paid for the API. The Gemini part is an estimate.
- [With and without UOS](../evals/README.md). `evals/run.py` and `evals/grade.py` compare a model’s decisions with and without UOS, or two models, with time and tokens. It uses your quota.
</details>
<details><summary>Monitoring (3) · Spot jobs that need you across projects.</summary>

- [Live panel](../examples/live-panel.md). Open each project once with `uos`, then switch projects at the top left on your computer or phone. **Update quotas** reads all accounts without spending AI quota. In **Jobs**, filter by waiting, running or late and open a job for files, checks and cost. Use `uos t` (`panel.py`) for the terminal view.
- [Notices](../examples/live-panel.md#terminal-panel). The terminal panel can notify you on the computer. Off at first.
- [Health checks](../skills/uos-benchmarks/references/scheduled-check.md). `uos doctor` finds setup problems and their repair step. `session_audit.py` checks readiness before unattended work, context size, tracked local files and old reservations. It can run weekly.
</details>
<details><summary>Memory and safety (8) · Carry decisions forward and keep private files out of briefs.</summary>

- [Memory review](../skills/uos-memory/SKILL.md). A memory review looks for corrections, decisions and unfinished tasks in your local Claude Code, Codex and Antigravity chats. Saying “ok” to the offer uses Claude quota and can update notes and rules. Use `uos memory ask on` to approve changes individually, `uos memory undo` to reverse them or `uos memory auto off` to stop offers.
- [Continue in a new chat](../examples/autonomous-and-hooks.md#english). A checkpoint keeps track of open work. In Claude Code or Codex, **Refresh now** starts a new conversation with the same model, recent messages and open work. UOS checks saved decisions against your words and can retrieve older messages. [Automatic refresh](../skills/uos-benchmarks/references/relay.md#model-thinking-level-and-context) is optional.
- [Decisions and sources](../skills/uos-close/references/records.md). Ask the chat to save a project decision or a useful link. It is read only when needed.
- [Action checks](../examples/autonomous-and-hooks.md#english). The installer sets up hooks for Claude Code, Codex and Antigravity by default. In Codex, trust them in `/hooks`. After `npx`, the manager sets them up at startup. `orchestration_hook.py` checks common risky commands and key files but can miss others. Add rules in `.orchestration/action-gate.json`.
- [Reminders](../examples/autonomous-and-hooks.md#english). The hook reminds the manager of finished tasks that are still open. You can also turn on reminders about unsaved corrections and limit commits that change only records.
- [Limits for private data](../skills/uos-opus/references/cli-lanes-and-ledger.md). Work that you mark as restricted goes only to models your project profile allows for it. UOS does not recognise private files by itself.
- [Shorter command output](../skills/uos-benchmarks/references/long-output.md). An experimental Claude Code feature shortens very long Bash output. It hides common secrets and saves a copy locally. It is off by default. `json_query.py` reads only the part of a large JSON file you need.
- [Signed updates](../examples/workspace-and-faq.md#updating-installed-skills). For copied skills, new versions install between sessions when no work is open. If its start check fails, the old one comes back. Your own notes in `.orchestration/skill-local/` stay as they are.
</details>

## Size of the skill text
**Upfront skill text** is **87.3–88.0% smaller** when the five managers load references as needed. The comparison uses UTF-8 bytes in each `SKILL.md` alone and with its `references/*.md` files (2026-12-30).

File size alone cannot predict token use. To estimate how long your subscription quota will last, consider your plan, model and the files your chat reads. [Model scores](../skills/uos-benchmarks/references/model-measurements.md#historical-routing-reference)
