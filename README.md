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
| **You want to sleep** | `uos queue work` works through your list. Pushing, publishing and spending wait for you. |

There is no always-on service, proxy or extra package. UOS uses the clients you already signed in to.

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
  --skill uos-memory --skill uos-benchmarks --skill uos-update --skill uos-protect --skill uos-close --skill uos-panel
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
| Ask why a model was chosen | `uos why` |
| See the next step for each unit | `uos status` |
| Check the independent review setting | `uos review` |
| Find setup problems without changing anything | `uos doctor` |

In **chat**, `/uos-protect claude` saves Claude for work other accounts can’t take. `/uos-close claude` stops all new assignments to Claude. Use `/uos-protect off claude` or `/uos-close off claude` to reverse the matching setting. **Codex** uses `$` in place of `/`. Your chat and workers already running can continue.

<details>
<summary>Explore without signing in</summary>

If you have a copy of this repository, run this from its top folder to see the panel with sample data. Stop it with <kbd>Ctrl</kbd>+<kbd>C</kbd>. Keep the printed link private. It includes an access token.

```sh
python3 -I -B skills/uos-benchmarks/scripts/web_panel.py --demo
```

[Replay a model choice from sample files](examples/first-run.md#resolve-lanes-deterministically-offline) · [Open the standalone simulator file](docs/index.html) in a browser after downloading it.

</details>

<details>
<summary>For scripts and larger projects</summary>

- [`unit.py`](skills/uos-benchmarks/references/unit-workflow.md) reserves files and quota for a worker you launch yourself. [`plan.py`](skills/uos-benchmarks/references/planning.md) checks which tasks fit and in what order without reserving anything. [`panel.py`](examples/live-panel.md#terminal-panel) shows progress.
- [`shared_quota.py`](skills/uos-benchmarks/references/shared-work.md) counts reservations across projects. [`session_audit.py`](examples/autonomous-and-hooks.md#english) checks readiness before unattended work.
- With [the model selector](skills/uos-benchmarks/references/quota-routing.md#read-the-decision), start only if `decision.can_start` is true. Use `--difficulty easy` only for clear, cheap-to-check, non-sensitive tasks. Exclude authentication, security, live data, migrations and restricted decisions. Use `--high-stakes` for costly mistakes.
- Preview a [model data import](skills/uos-benchmarks/references/collection.md) with the `refresh.py --preview` option. [Project results](skills/uos-benchmarks/references/quota-routing.md#scores-and-outcomes) can influence later choices.

</details>

## What is measured and what is not

**Decisions.** In 28 written situations with three answers each, Sol chose as expected in **80 of 84** with UOS and 72 without. Astra did so in **81 of 84** and 71 without. The gain comes from UOS’s own rules, such as who may read a client file. Elsewhere there was none. UOS adds about 19,000 input tokens to such a decision. [Method and limits](evals/README.md#result-of-27-december-2026)

**Longer work (estimate).** Three plans of equal size give up to **2.7 times** the five-hour quota of one. That is 3 plans × the 90% at which UOS moves on. It assumes any of the three can do the task.

**Upfront skill text** is **87.2–87.9% smaller** across the five coordinators when they read reference files only as needed. Measured 2026-12-28 by counting UTF-8 bytes in each `SKILL.md` alone and with its `references/*.md` files. [Reproduce the measurement](tests/test_matrix.py).

This measures file size. Token use depends on what the chat reads. Subscription quota depends on the plan and model. The quota numbers in the demo are sample starting estimates.

[Model scores](skills/uos-benchmarks/references/model-measurements.md#historical-routing-reference)

## Safety

- Approved providers receive the work you send them. Keep secrets out of briefs and check commands. Keep [local files](examples/workspace-and-faq.md#workspace-files) such as test records, usage readings and locks out of Git. Also ignore `.orchestration/runs/`, which holds task instructions and model output.
- Worker instructions forbid pushing, publishing, spending and changing live systems. Keep approval prompts and the client’s file and command restrictions on. The Claude plugin includes [hooks](examples/autonomous-and-hooks.md#english) that check actions as you work. The shell installer leaves them off. `orchestration_hook.py` catches common commands and can miss others. [Security policy](SECURITY.md)

<details>
<summary>Lines for your <code>.gitignore</code></summary>

These files describe one computer. Everything else in `.orchestration/` can be committed. The last two lines are optional.

```gitignore
.orchestration/provider-state.json
.orchestration/units.jsonl
.orchestration/cloud-units.json
.orchestration/receipts/
.orchestration/runs/
.orchestration/work-queue.json
.orchestration/manager-lock.json
.orchestration/.*.lock
.orchestration/manager-claims/
.orchestration/update-check.json
.orchestration/session-stamp.json
.orchestration/pool-limits.json
.orchestration/closing-times.json
.orchestration/team-work.json
.orchestration/ai-connections.json
.orchestration/ai-spend.json
.orchestration/scheduled-check.json
.orchestration/correction-signal.json
.orchestration/stop-reminders/
.orchestration/autonomous-*.md
.orchestration/pending-backups/
.orchestration/memory-audit/
.orchestration/codex-pool.json
.orchestration/accounts.json
```

</details>

## Updates

For the Claude plugin, use Claude Code’s plugin manager. For copied skills, use `/uos-update` in chat (`$uos-update` in Codex). It previews changes and asks before applying them. With the session hook or session audit, signed updates can also install between sessions when work is idle. [Disable automatic updates or restore a backup](examples/workspace-and-faq.md#updating-installed-skills).

## Removal

Stop active work. Press Ctrl+C in a running queue and `q` in `uos t`. Close the panel tab. Back up `.orchestration/`. Uninstall the plugin in Claude Code, or remove the UOS folders you installed from `.agents/skills/` or `.claude/skills/`. Remove only UOS hook entries. Keep the `uos` command if other projects use it. Leave account files alone. The [removal checklist](examples/start-remove-safety.md#3-remove-uos) covers plugins, shared files and backups.

## License

[MIT](LICENSE) · [Release notes](CHANGELOG.md) · [Contribute](CONTRIBUTING.md) · [Türkçe](README.tr.md)
