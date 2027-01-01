# UOS
**Ultimate Orchestration Skills**

[**Try the simulation**](https://ahmedkececi.github.io/ultimate-orchestration-skills/) · [Install](#quick-install) · [Commands](#everyday-commands) · [What was tried](#what-is-measured-and-what-is-not) · [Türkçe](README.tr.md)

## Your quota runs out. Your work goes on.

UOS runs **Claude Code, Codex and Antigravity** (Gemini) on the same project, with your own accounts. When one runs out of quota, another that you allow goes on from the same files. UOS runs your test itself, and by default you have the last word.

https://github.com/user-attachments/assets/f7f67a7c-6658-47b4-a35f-8ff25e0b0485

<sub>37 seconds, with sound. [Subtitles on the page](https://ahmedkececi.github.io/ultimate-orchestration-skills/#film). Invented data.</sub>

**What happens here?** Claude stops with half a page. Codex finishes it. If Codex says “done” with a wrong total, your test catches it and Codex gets one correction. The simulation shows this too. For risky code such as a checkout, a model from another family reviews the change. Then UOS asks you.

<p><a href="https://ahmedkececi.github.io/ultimate-orchestration-skills/"><picture>
  <source media="(max-width: 600px) and (prefers-color-scheme: dark)" srcset="assets/handoff-en-dark-phone.svg">
  <source media="(max-width: 600px)" srcset="assets/handoff-en-light-phone.svg">
  <source media="(prefers-color-scheme: dark)" srcset="assets/handoff-en-dark.svg">
  <img src="assets/handoff-en-light.svg" width="1000" alt="You ask for a checkout page. Claude runs out of quota halfway, so the total and the pay button are missing. Codex goes on from the same files and finishes the page. Your test expected $60 and got $60. Gemini approved the code. You decide whether to upload it to GitHub.">
</picture></a></p>

If no other model fits, the job waits. UOS never buys credits. The picture and the [simulation](https://ahmedkececi.github.io/ultimate-orchestration-skills/) use invented data. In the simulation you can also [make the file private](https://ahmedkececi.github.io/ultimate-orchestration-skills/?case=private#lab) and see why the job then waits for Claude.

## Quick install
You need Python 3.9 or newer, a Git project with at least one commit and one signed-in client. One account is enough to start. A handoff needs a second model that you allow. Pick **one** command. For terminal installs, run it in the project folder (Git Bash on Windows).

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

[Inspect the installer](install.sh) before running it. It checks the latest release archive’s SHA-256, copies the skills and tries to add the `uos` command. Look for **Done!** It also adds the UOS [hooks](examples/autonomous-and-hooks.md#english) to your project’s client settings. They check actions as you work and connect your chat to the panel. Your other settings stay, and `--no-hooks` skips them. The Claude plugin brings its own.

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
Start a **new chat** in your project. Send the line for your client as a message.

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

Sign in through the client yourself. Approve only the accounts and files you want, and mark private files. UOS does not recognise them by itself. Your rules are saved in `.orchestration/project-profile.md`, local usage in `.orchestration/provider-state.json`.

**Set up `uos`.** If you used the plugin or `npx`, open `/uos-panel` once in chat (`$uos-panel` in Codex). Keep the panel link private. The panel shows your next step, and **Guide** in its settings lists what else you can do. Then `uos why --role coding --unit-size m` shows which model has room for a medium task. If something looks wrong, run `uos doctor`. If the terminal cannot find `uos`, ask the chat to [check your command path](examples/live-panel.md#open-it).

**Give it a real task.** Pick a failing test in your project. Try this in the same chat.

> Show me the failing test and the files you plan to change. Once I approve, use UOS to delegate the fix in a separate copy. Keep the test intact. Show the changed lines and both test results before bringing the change back. Leave acceptance and commits to me.

**What you will see:**
1. The result of your test before the work.
2. The chosen model and the reason.
3. The changed files.
4. The result of the same test after the work, and a review if the change is risky.
5. The question whether to accept it. You can also undo it.

### Choose a coordinator
<details><summary>Five chat commands, one for each model that can manage your project</summary>

The coordinator is the model that manages your project in chat. Use the command for the model you chose in the client. Your project profile lists the models it can ask for help.

| Client | Chat command and model |
| --- | --- |
| Claude Code | [`/uos-opus`](skills/uos-opus/SKILL.md) for Claude Opus 5.6 · [`/uos-fable`](skills/uos-fable/SKILL.md) for Mythos or Fable |
| Codex | [`$uos-sol`](skills/uos-sol/SKILL.md) for `gpt-6.2-sol` · [`$uos-astra`](skills/uos-astra/SKILL.md) for `gpt-6.3-astra` |
| Antigravity | [`/uos-neon`](skills/uos-neon/SKILL.md) for `gemini-4-neon` |

</details>

## Is it for you?
- **Yes,** if you use more than one of these tools, often reach a limit, or want a test and a second model to look at the work before you accept it.
- **Less so,** if one account is enough for you and your jobs are small. UOS adds steps, and its instructions use some quota too.

## How it works
1. **Choose.** You name the models that may work and the test that must pass. UOS checks your rules, model scores and quota. At 90% actual or estimated use of a five-hour or weekly limit, it looks for another model. At 95% it gives that one no new work.
2. **Run.** UOS saves an undo point and tells you if the test already passes. If quota runs out mid-edit, the next model you allow gets the files and the last message. The coordinator may make a small, clear edit itself.
3. **Check.** UOS runs your test before and after. If it fails after the work, the model can get one correction. A pass proves only what the test covers. By default, a model from another family must review risky changes such as sign-in or payment code. UOS mostly spots them by file name, so mark other risky work yourself with `--high-stakes`. If a file changes after that, the review no longer counts.
4. **Decide.** You accept, reject or undo. Undo skips files that Git ignores.

**Two kinds of handover.** A *worker* does one task, and its unfinished files can go to another model. The *manager* is your chat. If you turn on handover, another AI can take over the whole project when your chat runs out of quota. *This has not yet been tried with a quota that really ran out.* “Hand over now” does it by hand.

**When does it ask?** “Ask me” is the default. In “Approve for me” the manager commits on its own and asks before pushing or publishing. “Full access” lets it do those too, for eight hours.

**From your phone.** Pair once, then chat and answer questions in the same panel. This needs Tailscale and a computer that stays on. Phone and manager handover keep a small background program running. Ordinary tasks do not need it. *Tried on an iPhone, not yet on Android.*

**While you sleep.** `uos queue work` runs the tasks on your list one after another. Pushing, publishing and spending wait for you.

[Run, resume, separate copies and undo](skills/uos-benchmarks/references/run.md) · [Plan several tasks](skills/uos-benchmarks/references/planning.md) · [Handover and phone](skills/uos-benchmarks/references/relay.md) · [Overnight work](skills/uos-overnight/SKILL.md)

### See it live
Type `uos` in your project. You see the quota left, running work and everything that waits for you.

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

## All features
[**All 48 features, each with a link to its guide**](docs/features.md): choosing the model, doing the work, running out of quota or being away, proving the result, accounts and sharing, more models and cost, monitoring, memory and safety.

## What is measured and what is not
| | State |
| --- | --- |
| Test before and after, one correction, undo, handoff of unfinished files | Checked by the automatic tests on macOS, Windows and Linux |
| Real AI jobs | Run on macOS, not yet on Windows or Linux |
| Phone app and notices | Tried on an iPhone, not yet on Android |
| Automatic change of manager | Not yet tried with a quota that really ran out |
| A second real Claude or Gemini account, two computers, cloud tasks, a paid API account | Not yet tried |

**Decisions.** In 28 written situations with three answers each, Sol chose as expected in **80 of 84** with UOS and 72 without. Astra did so in **81 of 84** and 71 without. The gain comes from UOS’s own rules, such as who may read a client file. Elsewhere there was none. UOS adds about 19,000 input tokens to such a decision. [Method and limits](evals/README.md#result-of-27-december-2026)

With three equal plans you get close to **3 times** the quota of one. Every further account adds to it. This is an estimate: UOS moves new work on at 90% and stops at 95%, so 2.7 to 2.85 times. It assumes any of them can do the task.

## Safety
- Approved providers receive the work you send them. Keep secrets out of briefs and check commands. Keep [local files](examples/workspace-and-faq.md#workspace-files) private and out of Git. These include task instructions, model output, logs, check results, quota readings and locks. [Lines for your `.gitignore`](examples/workspace-and-faq.md#lines-for-your-gitignore)
- Worker instructions forbid pushing, publishing, spending and changing live systems. Keep approval prompts and the client’s file and command restrictions on. UOS [hooks](examples/autonomous-and-hooks.md#english) check actions as you work. `orchestration_hook.py` catches common commands and can miss others. [Security policy](SECURITY.md)

## Updates
For the Claude plugin, use Claude Code’s plugin manager. For copied skills, use `/uos-update` in chat (`$uos-update` in Codex). It previews changes and asks before applying them. With the session hook or session audit, signed updates can also install between sessions when work is idle. [Disable automatic updates or restore a backup](examples/workspace-and-faq.md#updating-installed-skills).

## Removal
Stop active work. Press Ctrl+C in a running queue and `q` in `uos t`. Close the panel tab. Back up `.orchestration/`. Uninstall the plugin in Claude Code. For copied skills, [take the hooks out](examples/autonomous-and-hooks.md#enable-per-client) first, then remove the UOS folders you installed from `.agents/skills/` or `.claude/skills/`. Keep the `uos` command if other projects use it. Leave account files alone. The [removal checklist](examples/start-remove-safety.md#3-remove-uos) covers plugins, shared files and backups.

## License
[Update](#updates) · [Remove](#removal) · [MIT](LICENSE) · [Release notes](CHANGELOG.md) · [Contribute](CONTRIBUTING.md) · [Türkçe](README.tr.md)
