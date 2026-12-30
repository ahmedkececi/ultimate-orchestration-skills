# UOS

**Ultimate Orchestration Skills**

[Türkçe](README.tr.md) · [Install](#quick-install) · [First run](#first-run) · [Commands](#everyday-commands) · [Safety](#safety)

## Your quota runs out. Your work goes on.

When Claude’s quota runs out, UOS goes on from the same files with another AI that you allow and that has quota left. It runs your test itself, and you have the last word.

No extra server or packages. UOS uses your own accounts. You can start with one account. A handoff needs a second eligible model.

<p><a href="https://ahmedkececi.github.io/ultimate-orchestration-skills/"><picture>
  <source media="(prefers-color-scheme: dark)" srcset="assets/handoff-en-dark.svg">
  <img src="assets/handoff-en-light.svg" width="560" alt="The cart shows $30 instead of $60. Claude stops at 95% quota use. Codex takes over the work and the project. UOS runs your test and catches the $50 total. Codex corrects it to $60. The test passes, Gemini reviews the fix and you decide on your phone whether to upload to GitHub.">
</picture></a></p>

[**Try it live**](https://ahmedkececi.github.io/ultimate-orchestration-skills/) · Let Claude run out of quota, then [mark the file private](https://ahmedkececi.github.io/ultimate-orchestration-skills/?case=private#lab). If only Claude can read it and its quota is too low, the job waits. Both simulations run in your browser with invented data. The timings are for illustration. They use no accounts, files or models.

| When this happens | UOS does this |
| --- | --- |
| **Your chat runs out of quota** | If you enable automatic handover, another AI can manage the whole project. *Automatic handover has not yet been tried with a quota that really ran out.* You can chat with the manager in the panel, even from your phone. |
| **A worker runs out of quota** | Another model you allow can pick up the half-finished files. |
| **A change could break something important** | UOS saves an undo point. By default, a different model family must review the change before you accept it. In the simulation, Gemini reviews the work of Claude and Codex. |
| **A model says “done”** | UOS runs your test itself, both before and after the edit. |
| **Weekly quota is about to expire** | Among equally good models, UOS uses that quota first. |

## Quick install
UOS turns your **Claude Code, Codex or Antigravity** chat into a coordinator. Its chat instructions and Python scripts use the client you already signed in to. There is no proxy. A small program stays on in the background only if you enable manager handover or pair a phone.

Open a Git project with at least one commit. You need Python 3.9 or newer and one signed-in client. Pick **one** command. For terminal installs, run it in the project folder (Git Bash on Windows).

**Claude Code** · Paste in chat to install the plugin.
```text
/plugin install ultimate-orchestration-skills --marketplace ahmedkececi/ultimate-orchestration-skills
```
**Codex** · Run in the terminal.
```sh
curl -fsSL https://raw.githubusercontent.com/ahmedkececi/ultimate-orchestration-skills/main/install.sh | sh -s -- --client codex
```
**Antigravity** · Run in the terminal.
```sh
curl -fsSL https://raw.githubusercontent.com/ahmedkececi/ultimate-orchestration-skills/main/install.sh | sh -s -- --client antigravity
```

[Inspect the installer](install.sh) before running it. It checks the latest release archive’s SHA-256, copies the skills and tries to add the `uos` command. Look for **Done!**

<details><summary>Other options, including npx for Codex</summary>

If you already use the Skills CLI with Node.js, you can install the Codex skills with this command.
```sh
npx skills add ahmedkececi/ultimate-orchestration-skills --agent codex --copy \
  --skill uos-sol --skill uos-astra --skill uos-overnight \
  --skill uos-memory --skill uos-benchmarks --skill uos-update --skill uos-protect --skill uos-close --skill uos-panel --skill uos-awake
```

The plugin and Skills CLI use the repository. To install the verified release in Claude Code, replace `--client codex` with `--client claude` in the Codex terminal command. Add `--dry-run` to preview the installer’s choices. The development option `--ref main` skips the release check.

[Client setup and sign-in](examples/workspace-and-faq.md#cli-install-and-sign-in-reference) · [One-message walkthrough with a local copy](examples/start-remove-safety.md#english)

</details>

## First run
Start a **new chat** in your project. Pick the line for your client and send it as a message.

**Claude Code**
```text
/uos-opus Set up UOS here. Show me the accounts, allowed files and checks before saving the profile. Wait before starting work.
```
**Codex**
```text
$uos-sol Set up UOS here. Show me the accounts, allowed files and checks before saving the profile. Wait before starting work.
```
**Antigravity**
```text
/uos-neon Set up UOS here. Show me the accounts, allowed files and checks before saving the profile. Wait before starting work.
```

Sign in through the client yourself. Approve only the accounts and files you want. Setup records the rules in `.orchestration/project-profile.md` and local usage in `.orchestration/provider-state.json`.

**Set up `uos`.** If you used the plugin or `npx`, open `/uos-panel` once in chat (`$uos-panel` in Codex). Keep the panel link private. If something looks wrong, run `uos doctor`. If the terminal cannot find `uos`, ask the chat to [check your command path](examples/live-panel.md#open-it).

**Preview the choice.** `uos why --role coding --unit-size m` shows which model has room for a medium coding task before you start.

**Give it a real task.** Pick a failing test in your project. Try this in the same chat.

> Show me the failing test and the files you plan to change. Once I approve, use UOS to delegate the fix in a separate copy. Keep the test intact. Show the changed lines and both test results before bringing the change back. Leave acceptance and commits to me.

### Choose a coordinator
The coordinator is the model that manages your project in chat. Use the command for the model you chose in the client. Your project profile lists the models it can ask for help.

| Client | Chat command and model |
| --- | --- |
| Claude Code | [`/uos-opus`](skills/uos-opus/SKILL.md) for Claude Opus 5.6 · [`/uos-fable`](skills/uos-fable/SKILL.md) for Mythos or Fable |
| Codex | [`$uos-sol`](skills/uos-sol/SKILL.md) for `gpt-6.2-sol` · [`$uos-astra`](skills/uos-astra/SKILL.md) for `gpt-6.3-astra` |
| Antigravity | [`/uos-neon`](skills/uos-neon/SKILL.md) for `gemini-4-neon` |

## How it works
1. **Choose.** You choose which models can work and which test must pass. UOS checks your rules, model scores and quota. At 90% actual or estimated use of a five-hour or weekly limit, it looks for another option. At 95% it blocks new work on that option.
2. **Run.** UOS saves an undo point and flags tests that already pass. If quota runs out mid-edit, the next eligible model gets the files and the last message. If a test fails after the edit, the model can get one correction. A pass proves only what the test covers.
3. **Review.** For risky changes such as sign-in code, a reviewer from another model family checks two things by default. Did the model do only what you asked? Does the fix work? Editing the files invalidates the review.
4. **Decide.** The run stays open for acceptance by default. You can inspect the changes, resume an interrupted run or undo the work. Undo skips files Git ignores.

[Run, resume, separate copies and undo](skills/uos-benchmarks/references/run.md) · [Plan several tasks](skills/uos-benchmarks/references/planning.md) · [Overnight work](skills/uos-overnight/SKILL.md)

### See it live
Type `uos` in your project. Quota, running work and everything that waits for you are on one page.

[![The UOS panel with invented sample data. Eight of nine accounts have room. Bars show five-hour and weekly quota for Claude, Codex and Gemini.](docs/panel-web.png)](examples/live-panel.md)

## Everyday commands
Run these in the **project terminal**. UOS calls each task a *unit*. It has a name, a list of files and a check.

| I want to… | Command |
| --- | --- |
| See quota, tasks and checks | `uos` in a browser · `uos t` in the terminal · [Panel guide](examples/live-panel.md) |
| List tasks or add one | `uos todo` · `uos todo "Check the last CSV row"` · [Task list](skills/uos-benchmarks/references/todo.md) |
| Run one task from start to checked result | `uos run start` · [Guide with an example](skills/uos-benchmarks/references/run.md) |
| Take a task back | `uos undo --unit NAME` |
| Work through a list, also overnight | `uos queue add`, then `uos queue work` · in chat [`/uos-overnight`](skills/uos-overnight/SKILL.md) |
| Let another AI go on when my chat’s quota ends | **Managers** in the panel, or `uos relay on` · [Guide, also for the phone](skills/uos-benchmarks/references/relay.md) |
| Ask why a model was chosen, or what comes next for each unit | `uos why` · `uos status` |
| Find setup problems, or check the review setting, without changing anything | `uos doctor` · `uos review` |

In **chat**, `/uos-protect claude` saves Claude for work other accounts can’t take. `/uos-close claude` stops all new assignments to Claude. Use `/uos-protect off claude` or `/uos-close off claude` to reverse the matching setting. **Codex** uses `$` in place of `/`. Your chat and workers already running can continue.

**Explore without signing in.** In a copy of this repository, `python3 -I -B skills/uos-benchmarks/scripts/web_panel.py --demo` shows the panel with sample data. Stop it with <kbd>Ctrl</kbd>+<kbd>C</kbd> and keep the printed link private. You can also [replay a model choice](examples/first-run.md#resolve-lanes-deterministically-offline) or download the [standalone simulator](docs/index.html) and open it in a browser.

## While you are away
- **Queue.** `uos queue work` runs the tasks on your list while you sleep. Pushing, publishing and spending wait for you.
- **Change of manager.** If you turn on handover, another AI can take over the project when your chat runs out of quota.
- **Phone.** Pair once to chat and answer permission requests away from your desk. Your computer must stay on.

## All features
Each of the 48 features links to its guide.

<details><summary>Choosing the model (9)</summary>

- [Quota check before every task](skills/uos-benchmarks/references/quota-routing.md#use-current-readings). UOS reads your five-hour and weekly quota. At 90% it looks for another model. At 95% it stops assigning new work to that account. Finished tasks improve the estimates.
- [Choice by results](skills/uos-benchmarks/references/quota-routing.md#scores-and-outcomes). Published test scores and the quota left decide which model gets the task. With enough history, a model that keeps failing in your project moves down.
- [Reasons and preview](skills/uos-benchmarks/references/quota-routing.md#read-the-decision). `uos why NAME` shows the score, remaining quota and up to three alternatives for a task. Add `--role` and `--unit-size` to see which model has room before you start.
- [Easy and high-stakes work](skills/uos-benchmarks/references/quota-routing.md#read-the-decision). `--difficulty easy` accepts a model that is good enough. Use it only for clear, non-sensitive work. `--high-stakes` requires an independent review. Workers start only when `decision.can_start` is true.
- [Expiring quota first](skills/uos-benchmarks/references/quota-routing.md#read-the-decision). Among equally good models, the one whose weekly quota restarts within 48 hours goes first if enough is left.
- [Protect or close a subscription](skills/uos-protect/SKILL.md). `/uos-protect` keeps one for work nobody else can take. `/uos-close` gives it no new work. Add `5h` to end either by itself.
- [Your own pick](skills/uos-benchmarks/references/run.md). `--candidate MODEL:EFFORT` names the model and effort. UOS does not replace it unless you add `--or-other`.
- [Track record](skills/uos-benchmarks/references/quota-routing.md#scores-and-outcomes). `outcomes.py report` shows how often each model’s first delivery was accepted here, with the usual time and quota.
- [Plan for several tasks](skills/uos-benchmarks/references/planning.md). `uos plan` (`plan.py`) orders up to twelve tasks. It shows which fit in your remaining quota and which need the same files.
</details>
<details><summary>Doing the work (10)</summary>

- [One task from start to finish](skills/uos-benchmarks/references/run.md). `uos run start` checks the brief, picks a model, starts it, runs your checks and allows one correction. `--dry-run` shows the model without starting.
- [Small edits without a handoff](skills/uos-opus/SKILL.md#the-manager-rule). The coordinator may make a small, clear edit itself if a check can prove it. Security, live data and similar work still go to another model.
- [Workers you start yourself](skills/uos-benchmarks/references/unit-workflow.md). `unit.py start` reserves quota and files for them. `unit.py finish` checks the result and records whether you accept, reject or cancel it.
- [Handoff of unfinished work](skills/uos-benchmarks/references/run.md). If quota, login or time runs out, another allowed model can continue with the same files. UOS can hand off a task at most twice.
- [Recovery from errors](skills/uos-benchmarks/references/run.md). UOS retries after network or server errors. If a Claude or Codex worker stays silent for ten minutes, UOS stops it and looks for a replacement. `uos run resume` continues after a crash.
- [Undo and redo](skills/uos-benchmarks/references/run.md). `uos undo --unit NAME` restores the task’s files from before the work. `--redo` reverses that. If you changed them after the checks, it stops. Files that Git ignores are not covered.
- [Separate copies](skills/uos-benchmarks/references/run.md). With `--copy` your files stay untouched until `uos run land`. `uos run combine` puts several copies together, runs the checks you name and lists conflicts.
- [Queue and overnight work](skills/uos-overnight/SKILL.md). `uos queue work` runs tasks in order, up to four at a time. A task can wait for another. No new tasks start after the hour you set. `/uos-overnight` saves open decisions for the morning.
- [One task list](skills/uos-benchmarks/references/todo.md). Your project has one Markdown task list. Use `uos todo` or either panel to see, add or finish tasks, or send them to the coordinator.
- [Cloud workers](skills/uos-benchmarks/references/cloud-units.md). `cloud_unit.py` hands a task to a provider’s cloud. With Claude and Antigravity you run one command yourself. The change comes back as a patch that you test on your computer. *Not yet tried with a real cloud task.*
</details>
<details><summary>When quota runs out or you are away (5)</summary>

- [Next coordinator](skills/uos-benchmarks/references/relay.md). Turn on automatic handover in the panel and set the order. When your chat runs out of quota, the next eligible AI can use the handover note to take over, start tasks and check them. “Hand over now” switches managers immediately. *Not yet tried with a quota that really ran out.*
- [Chat with the new coordinator](skills/uos-benchmarks/references/relay.md). In **Chat**, you can follow the manager’s work, write to it and edit sent messages. You can also continue your Claude Code, Codex or Antigravity chat here. Allow or deny steps in Claude Code and Codex. Antigravity permissions stay in the app. Take the project back at any time.
- [You choose when it asks](skills/uos-benchmarks/references/relay.md). “Ask me” is the default. In “Approve for me” the manager decides and commits on its own. It asks before pushing or publishing. “Full access” lets it do those too for eight hours.
- [UOS on your phone](skills/uos-benchmarks/references/relay.md#phone). Pair once with a QR code. The panel becomes a phone app with notifications. Tailscale keeps the connection private. The panel stays off the public internet. *Tried on an iPhone, not yet on Android.*
- [`/uos-awake`](skills/uos-awake/SKILL.md). Tell your manager you are leaving or use this command. Your computer stays awake for 12 hours so phone messages can reach it. Keep your laptop lid open.
</details>
<details><summary>Proving the result (5)</summary>

- [Checks before and after](skills/uos-benchmarks/references/unit-workflow.md). UOS runs your checks itself. It names a check that already passed before the work, common signs of weakened tests and results that are out of date.
- [Agreed files only](skills/uos-benchmarks/references/unit-workflow.md). Each task names its files. A change outside them blocks acceptance, and two tasks cannot hold the same file.
- [Independent review](skills/uos-benchmarks/references/run.md). By default, a model from another family must approve high-stakes work. This also applies to file or folder names that include words like login, payment or migration. `uos review off` turns the rule off for your project.
- [Limit on repeated failure](skills/uos-opus/references/delegation-and-verification.md). After repeated rejections a task is parked until you decide, whichever model tried it.
- [Project check recipe](skills/uos-benchmarks/scripts/recipe.py). `recipe.py draft` suggests how to start the project, use it, prove a change and clean up. Reviewers get a short part of it.
</details>
<details><summary>Accounts and sharing (3)</summary>

- [Several accounts](skills/uos-benchmarks/references/accounts.md). UOS finds your logins, keeps their quotas apart and uses another listed account when one is full. You can also switch by hand. *Switching was not yet tried with a second real Claude or Gemini account.*
- [Several projects and computers](skills/uos-benchmarks/references/shared-work.md#one-subscription-several-computers). Once you turn it on, `shared_quota.py` counts work that your other projects and computers have already reserved. *Not yet tried on two real computers.*
- [Teamwork](skills/uos-benchmarks/references/shared-work.md#one-project-several-people). `team_work.py` uses a synced folder to show who is working on each file. It blocks new tasks on those files. A late sync can miss a conflict. *Not yet tried on two real computers.*
</details>
<details><summary>More models and cost (5)</summary>

- [Your own API models](skills/uos-benchmarks/references/connect-ai.md). `connect_ai.py` connects models such as DeepSeek, or a local one, through a compatible API after a small trial. The key stays in your environment. `uos rename` gives the connection a name. *Not yet tried with a real provider account.*
- [API budgets](skills/uos-benchmarks/references/connect-ai.md). A connection can have a monthly or total budget in dollars or tokens, also shared by several projects. `uos budget` shows or changes it. New work stops at 95%. A running job can still go over.
- [New models and scores](skills/uos-benchmarks/references/collection.md). `/uos-benchmarks` looks for new models, their scores and API prices, and imports your own measurements. `refresh.py --preview` shows the effect first. `/uos-add-provider` adds a provider.
- [What your use is worth](examples/live-panel.md#spend). The Spend tab and `spend.py` price your local token use as if you had paid for the API. The Gemini part is an estimate.
- [With and without UOS](evals/README.md). `evals/run.py` and `evals/grade.py` compare a model’s decisions with and without UOS, or two models, with time and tokens. It uses your quota.
</details>
<details><summary>Monitoring (3)</summary>

- [Live panel](examples/live-panel.md). Open the panel in a browser with `uos` or in a terminal with `uos t` (`panel.py`). See accounts, quota, checks and cost per task. The panel estimates how long your quota will last at this pace and shows what happened while it was closed. The browser also has a task board.
- [Notices](examples/live-panel.md#terminal-panel). The terminal panel can notify you on the computer. Off at first.
- [Health checks](skills/uos-benchmarks/references/scheduled-check.md). `uos doctor` finds setup problems and their repair step. `session_audit.py` checks readiness before unattended work, context size, tracked local files and old reservations. It can run weekly.
</details>
<details><summary>Memory and safety (8)</summary>

- [Memory review](skills/uos-memory/SKILL.md). UOS suggests saving corrections and decisions from your Claude Code, Codex and Antigravity chats as project notes. It finds forgotten tasks and outdated rules. Say “ok” to start a review using your Claude quota. `uos memory undo` reverses it. `uos memory auto off` stops the offers.
- [Continue in a new chat](examples/autonomous-and-hooks.md#english). A checkpoint file keeps the state of the work, and a lock allows one coordinator at a time. In long chats the hook suggests a new one.
- [Decisions and sources](skills/uos-close/references/records.md). Ask the chat to save a project decision or a useful link. It is read only when needed.
- [Action checks](examples/autonomous-and-hooks.md#english). `orchestration_hook.py` asks before common risky commands and keeps common key files closed. Add your own rules in `.orchestration/action-gate.json`. It can miss some commands.
- [Reminders](examples/autonomous-and-hooks.md#english). The hook reminds the coordinator of finished tasks that are still open. You can also turn on reminders about unsaved corrections and limit commits that change only records.
- [Limits for private data](skills/uos-opus/references/cli-lanes-and-ledger.md). Work that you mark as restricted goes only to models your project profile allows for it. UOS does not recognise private files by itself.
- [Shorter command output](skills/uos-benchmarks/references/long-output.md). An experimental Claude Code feature shortens very long Bash output. It hides common secrets and saves a copy locally. It is off by default. `json_query.py` reads only the part of a large JSON file you need.
- [Signed updates](examples/workspace-and-faq.md#updating-installed-skills). For copied skills, new versions install between sessions when no work is open. If its start check fails, the old one comes back. Your own notes in `.orchestration/skill-local/` stay as they are.
</details>

## What is measured and what is not
**Decisions.** In 28 written situations with three answers each, Sol chose as expected in **80 of 84** with UOS and 72 without. Astra did so in **81 of 84** and 71 without. The gain comes from UOS’s own rules, such as who may read a client file. Elsewhere there was none. UOS adds about 19,000 input tokens to such a decision. [Method and limits](evals/README.md#result-of-27-december-2026)

With three equal plans you get close to **3 times** the quota of one. Every further account adds to it. This is an estimate: UOS moves new work on at 90% and stops at 95%, so 2.7 to 2.85 times. It assumes any of them can do the task.

**Upfront skill text** is **87.3–88.0% smaller** across the five coordinators when they read reference files only as needed. Measured 2026-12-30 by counting UTF-8 bytes in each `SKILL.md` alone and with its `references/*.md` files. [Reproduce the measurement](tests/test_matrix.py).

This measures file size. Token use depends on what the chat reads. Subscription quota depends on the plan and model. The quota numbers in the demo are sample starting estimates. [Model scores](skills/uos-benchmarks/references/model-measurements.md#historical-routing-reference)

## Safety
- Approved providers receive the work you send them. Keep secrets out of briefs and check commands. Keep [local files](examples/workspace-and-faq.md#workspace-files) private and out of Git. These include task instructions, model output, logs, check results, quota readings and locks. [Lines for your `.gitignore`](examples/workspace-and-faq.md#lines-for-your-gitignore)
- Worker instructions forbid pushing, publishing, spending and changing live systems. Keep approval prompts and the client’s file and command restrictions on. The Claude plugin includes [hooks](examples/autonomous-and-hooks.md#english) that check actions as you work. The shell installer leaves them off. `orchestration_hook.py` catches common commands and can miss others. [Security policy](SECURITY.md)

## Updates
For the Claude plugin, use Claude Code’s plugin manager. For copied skills, use `/uos-update` in chat (`$uos-update` in Codex). It previews changes and asks before applying them. With the session hook or session audit, signed updates can also install between sessions when work is idle. [Disable automatic updates or restore a backup](examples/workspace-and-faq.md#updating-installed-skills).

## Removal
Stop active work. Press Ctrl+C in a running queue and `q` in `uos t`. Close the panel tab. Back up `.orchestration/`. Uninstall the plugin in Claude Code, or remove the UOS folders you installed from `.agents/skills/` or `.claude/skills/`. Remove only UOS hook entries. Keep the `uos` command if other projects use it. Leave account files alone. The [removal checklist](examples/start-remove-safety.md#3-remove-uos) covers plugins, shared files and backups.

## License
[Update](#updates) · [Remove](#removal) · [MIT](LICENSE) · [Release notes](CHANGELOG.md) · [Contribute](CONTRIBUTING.md) · [Türkçe](README.tr.md)
