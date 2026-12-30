# Ultimate Orchestration Skills

[Türkçe](README.tr.md) · **[Try a handoff](https://ahmedkececi.github.io/ultimate-orchestration-skills/)** · [Install](#quick-install) · [First run](#first-run) · [Commands](#everyday-commands) · [Update](#updates) · [Remove](#removal) · [Safety](#safety) · [MIT](LICENSE)

**Out of quota halfway through a fix? Another model can pick up the same files.**

UOS turns your **Claude Code, Codex or Antigravity** chat into a coordinator. You choose which models can work on a task and which test must pass. UOS checks the remaining quota, assigns the work and runs the test before and after the edit.

[![Sample CSV fix. Opus runs out of quota. Sol finishes the edit in export.py. Neon reviews it. You decide whether to accept.](assets/handoff.svg)](https://ahmedkececi.github.io/ultimate-orchestration-skills/)

[**Simulate a handoff →**](https://ahmedkececi.github.io/ultimate-orchestration-skills/) Run Claude out of quota, then [make the CSV private](https://ahmedkececi.github.io/ultimate-orchestration-skills/?case=private#lab). If only Claude has permission and its quota is low, the job waits. Both examples use invented data in your browser.

UOS is a set of chat instructions and Python scripts. Start with one account. A handoff needs another eligible model. By default, risky changes also need a reviewer from a different model family.

| When this happens | UOS does this |
| --- | --- |
| **Quota runs out mid-task** | Another model you allow continues with the same half-finished files. |
| **A change could break something important** | It saves an undo point. A model from another company has to review the result before you accept it. |
| **A model says “done”** | It runs your check itself, before and after the edit. |
| **Weekly quota is about to expire** | Among equally good models, it uses that one first. |
| **The quota of your chat runs out** | If you turned this on, another AI takes over the whole project. You can talk to it in the panel, also from your phone. |
| **You want to sleep** | `uos queue work` works through your list. Pushing, publishing and spending wait for you. |

There is no proxy or extra package. A small program stays on in the background only if you turn on the handover to another coordinator or pair a phone. UOS uses the clients you already signed in to.

## How it works

1. **Choose.** UOS checks your rules, model scores and quota. If actual or estimated use reaches 90% of a five-hour or weekly limit, UOS looks elsewhere. At 95% it blocks new work on that option.
2. **Run.** UOS saves an undo point and flags tests that already pass. If quota runs out mid-edit, the next eligible model gets the files and the last message. If a test fails after the edit, the model can get one correction round.
3. **Review.** For risky changes such as sign-in code, a reviewer from another model family checks two things by default. Did the model do only what you asked? Does the fix work? Editing the files invalidates the review.
4. **Decide.** The run stays open for acceptance by default. You can inspect the changes, resume an interrupted run or undo the work. Undo skips files Git ignores.

[Run, resume, separate copies and undo](skills/uos-benchmarks/references/run.md) · [Plan several tasks](skills/uos-benchmarks/references/planning.md) · [Overnight work](skills/uos-overnight/SKILL.md)

### See it live

Type `uos` in your project. Quota, running work and everything that waits for you are on one page.

[![The UOS panel with invented sample data. Eight of nine accounts have room. Bars show five-hour and weekly quota for Claude, Codex and Gemini.](docs/panel-web.png)](examples/live-panel.md)

## Quick install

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

<details>
<summary>Other options, including npx for Codex</summary>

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

**See a choice before any work starts.** `uos why --role coding --unit-size m` shows which model has room for a medium coding task. After the plugin or `npx`, open `/uos-panel` in chat (`$uos-panel` in Codex) once to set up the `uos` command. Keep the panel link private. If something looks wrong, run `uos doctor`. If the terminal cannot find `uos`, ask the chat to [check your command path](examples/live-panel.md#open-it).

**Give it a real task.** Pick a failing test in your project. Try this in the same chat.

> Show me the failing test and the files you plan to change. Once I approve, use UOS to delegate the fix in a separate copy. Keep the test intact. Show the changed lines and both test results before bringing the change back. Leave acceptance and commits to me.

### Choose a coordinator

The coordinator is the model in your chat. Match its instructions to the model you selected in the client. The project profile lists the models it may ask for help.

| Client | Chat command and model |
| --- | --- |
| Claude Code | [`/uos-opus`](skills/uos-opus/SKILL.md) for Claude Opus 5.6 · [`/uos-fable`](skills/uos-fable/SKILL.md) for Mythos or Fable |
| Codex | [`$uos-sol`](skills/uos-sol/SKILL.md) for `gpt-6.2-sol` · [`$uos-astra`](skills/uos-astra/SKILL.md) for `gpt-6.3-astra` |
| Antigravity | [`/uos-neon`](skills/uos-neon/SKILL.md) for `gemini-4-neon` |

## Everyday commands

Run these in the **project terminal**. UOS calls a task with a name, a list of files and a check a *unit*.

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

## All features

<details>
<summary>List of 47 features, each with a short description and its guide</summary>

| Feature | What it does |
| --- | --- |
| **Choosing the model** | |
| [Quota check before every task](skills/uos-benchmarks/references/quota-routing.md#use-current-readings) | UOS reads your five-hour and weekly quota. At 90% new work goes to another model, at 95% nothing new starts there. Estimates improve with your finished tasks. |
| [Choice by results](skills/uos-benchmarks/references/quota-routing.md#scores-and-outcomes) | Published test scores and the quota left decide which model gets the task. With enough history, a model that keeps failing in your project moves down. |
| [Reasons and preview](skills/uos-benchmarks/references/quota-routing.md#read-the-decision) | `uos why NAME` shows the score, the quota left and up to three alternatives of a task. With `--role` and `--unit-size` it tells you before the start whether a model has room. |
| [Easy and high-stakes work](skills/uos-benchmarks/references/quota-routing.md#read-the-decision) | `--difficulty easy` accepts a model that is good enough. Use it only for clear, non-sensitive work. `--high-stakes` requires an independent review. Workers start only when `decision.can_start` is true. |
| [Expiring quota first](skills/uos-benchmarks/references/quota-routing.md#read-the-decision) | Among equally good models, the one whose weekly quota restarts within 48 hours goes first if enough is left. |
| [Protect or close a subscription](skills/uos-protect/SKILL.md) | `/uos-protect` keeps one for work nobody else can take. `/uos-close` gives it no new work. Add `5h` to end either by itself. |
| [Your own pick](skills/uos-benchmarks/references/run.md) | `--candidate MODEL:EFFORT` names the model and effort. UOS does not replace it unless you add `--or-other`. |
| [Track record](skills/uos-benchmarks/references/quota-routing.md#scores-and-outcomes) | `outcomes.py report` shows how often each model’s first delivery was accepted here, with the usual time and quota. |
| [Plan for several tasks](skills/uos-benchmarks/references/planning.md) | `uos plan` (`plan.py`) orders up to twelve tasks, says which fit in the quota now and names tasks whose file lists overlap. |
| **Doing the work** | |
| [One task from start to finish](skills/uos-benchmarks/references/run.md) | `uos run start` checks the brief, picks a model, starts it, runs your checks and allows one correction. `--dry-run` shows the model without starting. |
| [Small edits without a handoff](skills/uos-opus/SKILL.md#the-manager-rule) | The coordinator may make a small, clear edit itself if a check can prove it. Security, live data and similar work still go to another model. |
| [Workers you start yourself](skills/uos-benchmarks/references/unit-workflow.md) | `unit.py start` reserves quota and files for them. `unit.py finish` checks the result and records whether you accept, reject or cancel it. |
| [Handoff of unfinished work](skills/uos-benchmarks/references/run.md) | When quota, login or time runs out, another allowed model continues with the same files, at most twice. |
| [Recovery from errors](skills/uos-benchmarks/references/run.md) | Network and server errors are tried again. Claude and Codex workers that are silent for ten minutes are stopped and the task moves on. `uos run resume` continues after a crash. |
| [Undo and redo](skills/uos-benchmarks/references/run.md) | `uos undo --unit NAME` restores the task’s files from before the work. `--redo` reverses that. If you changed them after the checks, it stops. Files that Git ignores are not covered. |
| [Separate copies](skills/uos-benchmarks/references/run.md) | With `--copy` your files stay untouched until `uos run land`. `uos run combine` puts several copies together, runs the checks you name and lists conflicts. |
| [Queue and overnight work](skills/uos-overnight/SKILL.md) | `uos queue work` runs your list in order, up to four tasks at a time, and starts nothing new after the hour you set. A task can wait for another. `/uos-overnight` leaves open decisions for the morning. |
| [One task list](skills/uos-benchmarks/references/todo.md) | `uos todo` and both panels show, add and finish the tasks of the project’s one Markdown file, or hand them to the coordinator. |
| [Cloud workers](skills/uos-benchmarks/references/cloud-units.md) | `cloud_unit.py` hands a task to a provider’s cloud. With Claude and Antigravity you run one command yourself. The change comes back as a patch that you test on your computer. *Not yet tried with a real cloud task.* |
| **When your quota ends or you are away** | |
| [Next coordinator](skills/uos-benchmarks/references/relay.md) | Turn this on in the panel. When the quota of your chat ends, another AI from the order you set takes over with a handover note, starts work, checks it and goes on. “Hand over now” does it at once. *Not yet tried with a quota that really ran out.* |
| [Chat with the new coordinator](skills/uos-benchmarks/references/relay.md) | The Chat tab shows what it does and takes your messages. Your own Claude Code, Codex or Antigravity chat goes on there too: write to it, edit what you sent, and allow or deny a step. You can take the project back at any time. |
| [You choose when it asks](skills/uos-benchmarks/references/relay.md) | Choose “Ask me”, “Approve for me” or “Full access”. With the second it decides and commits by itself and asks only before it pushes or publishes. The third allows that too, for eight hours. |
| [UOS on your phone](skills/uos-benchmarks/references/relay.md#phone) | The panel becomes an app on your phone with notices. You pair it once with a QR code. It runs over Tailscale, so nothing is open to the internet. *Tried on an iPhone, not yet on Android.* Tell your manager that you are leaving, or write [`/uos-awake`](skills/uos-awake/SKILL.md), and the computer stays awake for 12 hours. |
| **Proving the result** | |
| [Checks before and after](skills/uos-benchmarks/references/unit-workflow.md) | UOS runs your checks itself. It names a check that already passed before the work, common signs of weakened tests and results that are out of date. |
| [Agreed files only](skills/uos-benchmarks/references/unit-workflow.md) | Each task names its files. A change outside them blocks acceptance, and two tasks cannot hold the same file. |
| [Independent review](skills/uos-benchmarks/references/run.md) | Work marked high-stakes, or in files or folders with names such as login, payment or migration, needs a passing review by a model of another family. `uos review off` turns this rule off for a project. |
| [Limit on repeated failure](skills/uos-opus/references/delegation-and-verification.md) | After repeated rejections a task is parked until you decide, whichever model tried it. |
| [Project check recipe](skills/uos-benchmarks/scripts/recipe.py) | `recipe.py draft` suggests how to start the project, use it, prove a change and clean up. Reviewers get a short part of it. |
| **Accounts and sharing** | |
| [Several accounts](skills/uos-benchmarks/references/accounts.md) | UOS finds your logins, keeps their quotas apart and uses another listed account when one is full. You can also switch by hand. *Switching was not yet tried with a second real Claude or Gemini account.* |
| [Several projects and computers](skills/uos-benchmarks/references/shared-work.md#one-subscription-several-computers) | Once you turn it on, `shared_quota.py` counts work that your other projects and computers have already reserved. *Not yet tried on two real computers.* |
| [Teamwork](skills/uos-benchmarks/references/shared-work.md#one-project-several-people) | `team_work.py` shows who works on which files through a synced folder and refuses a new task on them. A late sync can miss one. *Not yet tried on two real computers.* |
| **More models and cost** | |
| [Your own API models](skills/uos-benchmarks/references/connect-ai.md) | `connect_ai.py` connects models such as DeepSeek, or a local one, through a compatible API after a small trial. The key stays in your environment. `uos rename` gives the connection a name. *Not yet tried with a real provider account.* |
| [API budgets](skills/uos-benchmarks/references/connect-ai.md) | A connection can have a monthly or total budget in dollars or tokens, also shared by several projects. `uos budget` shows or changes it. New work stops at 95%. A running job can still go over. |
| [New models and scores](skills/uos-benchmarks/references/collection.md) | `/uos-benchmarks` looks for new models, their scores and API prices, and imports your own measurements. `refresh.py --preview` shows the effect first. `/uos-add-provider` adds a provider. |
| [What your use is worth](examples/live-panel.md#spend) | The Spend tab and `spend.py` price your local token use as if you had paid for the API. The Gemini part is an estimate. |
| [With and without UOS](evals/README.md) | `evals/run.py` and `evals/grade.py` compare a model’s decisions with and without UOS, or two models, with time and tokens. It uses your quota. |
| **Keeping an eye on it** | |
| [Live panel](examples/live-panel.md) | `uos` opens it in the browser, `uos t` (`panel.py`) in the terminal. It shows quota, accounts, each task with its checks and cost, how long the quota lasts at this pace and what happened while it was closed. The browser also has a board. |
| [Notices](examples/live-panel.md#terminal-panel) | The terminal panel can notify you on the computer. Off at first. |
| [Health checks](skills/uos-benchmarks/references/scheduled-check.md) | `uos doctor` finds setup problems and their repair step. `session_audit.py` checks readiness before unattended work, context size, tracked local files and old reservations. It can run weekly. |
| **Memory and safety** | |
| [Memory review](skills/uos-memory/SKILL.md) | UOS offers to turn corrections and decisions from your Claude Code, Codex and Antigravity chats into project notes, and finds forgotten work and outdated rules. One “ok” starts it on your Claude quota. `uos memory undo` takes it back and `uos memory auto off` stops the offers. |
| [Continue in a new chat](examples/autonomous-and-hooks.md#english) | A checkpoint file keeps the state of the work, and a lock allows one coordinator at a time. In long chats the hook suggests a new one. |
| [Decisions and sources](skills/uos-close/references/records.md) | Ask the chat to save a project decision or a useful link. It is read only when needed. |
| [Action checks](examples/autonomous-and-hooks.md#english) | `orchestration_hook.py` asks before common risky commands and keeps common key files closed. Add your own rules in `.orchestration/action-gate.json`. It can miss some commands. |
| [Reminders](examples/autonomous-and-hooks.md#english) | The hook reminds the coordinator of finished tasks that are still open. Two more are optional: corrections that were not saved, and a limit on commits that change only records. |
| [Limits for private data](skills/uos-opus/references/cli-lanes-and-ledger.md) | Work that you mark as restricted goes only to models your project profile allows for it. UOS does not recognise private files by itself. |
| [Shorter command output](skills/uos-benchmarks/references/long-output.md) | An experiment for Claude Code shortens very long Bash output and keeps a local copy with common secrets hidden. Off by default. `json_query.py` reads only the needed part of a large JSON file. |
| [Signed updates](examples/workspace-and-faq.md#updating-installed-skills) | For copied skills, new versions install between sessions when no work is open. If its start check fails, the old one comes back. Your own notes in `.orchestration/skill-local/` stay as they are. |

</details>

## What is measured and what is not

**Decisions.** In 28 written situations with three answers each, Sol chose as expected in **80 of 84** with UOS and 72 without. Astra did so in **81 of 84** and 71 without. The gain comes from UOS’s own rules, such as who may read a client file. Elsewhere there was none. UOS adds about 19,000 input tokens to such a decision. [Method and limits](evals/README.md#result-of-27-december-2026)

**Longer work (estimate).** Three plans of equal size give up to **2.7 times** the five-hour quota of one. That is 3 plans × the 90% at which UOS moves on. It assumes any of the three can do the task.

**Upfront skill text** is **87.2–87.9% smaller** across the five coordinators when they read reference files only as needed. Measured 2026-12-29 by counting UTF-8 bytes in each `SKILL.md` alone and with its `references/*.md` files. [Reproduce the measurement](tests/test_matrix.py).

This measures file size. Token use depends on what the chat reads. Subscription quota depends on the plan and model. The quota numbers in the demo are sample starting estimates.

[Model scores](skills/uos-benchmarks/references/model-measurements.md#historical-routing-reference)

## Safety

- Approved providers receive the work you send them. Keep secrets out of briefs and check commands. Keep [local files](examples/workspace-and-faq.md#workspace-files) such as task instructions, model output, usage readings and locks out of Git. [Lines for your `.gitignore`](examples/workspace-and-faq.md#lines-for-your-gitignore)
- Worker instructions forbid pushing, publishing, spending and changing live systems. Keep approval prompts and the client’s file and command restrictions on. The Claude plugin includes [hooks](examples/autonomous-and-hooks.md#english) that check actions as you work. The shell installer leaves them off. `orchestration_hook.py` catches common commands and can miss others. [Security policy](SECURITY.md)

## Updates

For the Claude plugin, use Claude Code’s plugin manager. For copied skills, use `/uos-update` in chat (`$uos-update` in Codex). It previews changes and asks before applying them. With the session hook or session audit, signed updates can also install between sessions when work is idle. [Disable automatic updates or restore a backup](examples/workspace-and-faq.md#updating-installed-skills).

## Removal

Stop active work. Press Ctrl+C in a running queue and `q` in `uos t`. Close the panel tab. Back up `.orchestration/`. Uninstall the plugin in Claude Code, or remove the UOS folders you installed from `.agents/skills/` or `.claude/skills/`. Remove only UOS hook entries. Keep the `uos` command if other projects use it. Leave account files alone. The [removal checklist](examples/start-remove-safety.md#3-remove-uos) covers plugins, shared files and backups.

## License

[MIT](LICENSE) · [Release notes](CHANGELOG.md) · [Contribute](CONTRIBUTING.md) · [Türkçe](README.tr.md)
