# UOS
<sub>Ultimate Orchestration Skills</sub>

[**Try the simulation**](https://ahmedkececi.github.io/ultimate-orchestration-skills/) · [Install](#quick-install) · [What you gain](#what-you-gain) · [All 48 features](docs/features.md) · [Türkçe](README.tr.md)

## Your quota runs out. Your work goes on.

**Turn your AI accounts into one team.** You pick the manager. It hands out the work, the team works in parallel, and a second pair of eyes checks risky code. Add as many accounts as you like.

For example, Codex manages while Claude builds the checkout page, a second Codex account works on the search and DeepSeek translates. Who does what is up to you. Claude Code, Codex and Antigravity can each manage the others. So can an account with an API key or a model on your own computer.

If a worker runs out of quota halfway, another one you allow goes on from the same files. If none fits, the job waits.

**Works with** · Claude Code · Codex · Antigravity (Gemini) · DeepSeek · Kimi · GLM · MiniMax · Qwen · OpenRouter · Mistral · xAI · EVREN · any compatible address · local models. [API and local models run through Claude Code or Codex.](skills/uos-benchmarks/references/connect-ai.md)

<p><a href="https://ahmedkececi.github.io/ultimate-orchestration-skills/"><picture>
  <source media="(max-width: 600px) and (prefers-color-scheme: dark)" srcset="docs/phone-chat-dark.en.webp">
  <source media="(max-width: 600px)" srcset="docs/phone-chat-light.en.webp">
  <source media="(prefers-color-scheme: dark)" srcset="docs/panel-general-dark.en.webp">
  <img src="docs/panel-general-light.en.webp" width="1000" alt="Try the simulation. The UOS panel shows three jobs in progress and a request to upload to GitHub.">
</picture></a></p>

*The UOS panel with sample data. Codex manages, Claude, Codex and DeepSeek each work on a job, and the manager asks before it uploads. [Try it yourself in the simulation](https://ahmedkececi.github.io/ultimate-orchestration-skills/).*

## What you gain

| Without UOS | With UOS |
| --- | --- |
| Your quota ends and the job stops halfway. | **Another account goes on** from the same files. |
| One chat does one thing at a time. | **One manager, several jobs** at the same time. |
| Your best account spends its quota writing code. | The others write. It manages and decides. |
| One plan runs out while others sit idle. | For example, three equal plans give you **close to 3 times the quota** of one ([an estimate](skills/uos-benchmarks/references/quota-routing.md#use-current-readings), 2.7 to 2.85 times, if each can do the job). |
| The AI says “done” and you hope so. | **Your own test decides,** before and after the work. |
| The author checks its own payment code. | A model from another family checks it. |
| You untangle a bad change by hand. | **One command** takes back just that job. |
| An API bill surprises you. | You set a limit in dollars or tokens. |
| A long chat eats your quota. | A refreshed Codex chat needed **about 90% fewer tokens** to its next answer and kept 20 of 20 decisions ([details](evals/refresh/README.md)). |
| A question keeps you at your desk. | You answer from your phone, and your list is worked through overnight. |

UOS also teaches the manager your project rules. In [28 written situations](evals/README.md#result-of-27-december-2026), Sol decided as expected in **80 of 84** answers with UOS and in 72 without. UOS’s own instructions use some quota too.

## Watch the film

https://github.com/user-attachments/assets/f7f67a7c-6658-47b4-a35f-8ff25e0b0485

<sub>With sound and sample data. [Watch with subtitles](https://ahmedkececi.github.io/ultimate-orchestration-skills/#film).</sub>

A $10 mug, $20 book and $30 lamp total **$60**. Claude runs out halfway through the checkout page. Codex takes over but misses the mug, so your test flags **$50**. One fix brings it to **$60**. Gemini reviews the code and you decide whether to upload it.

## Quick install

You need Python 3.9+, a Git project with at least one commit and one signed-in client. Run terminal commands in the project folder (Git Bash on Windows).

**Claude Code** · Paste in chat.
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

[Read the installer](install.sh) first. It checks the latest release archive’s SHA-256, copies the skills and tries to add `uos`. It installs [hooks](examples/autonomous-and-hooks.md#english) to check actions and connect chat to the panel unless you add `--no-hooks`. The plugin includes its own. **In Codex, open `/hooks` once and trust the UOS hooks.**

<details><summary>Other options, including npx for Codex</summary>

Use the Skills CLI with Node.js.
```sh
npx skills add ahmedkececi/ultimate-orchestration-skills --agent codex --copy \
  --skill uos-sol --skill uos-astra --skill uos-overnight \
  --skill uos-memory --skill uos-benchmarks --skill uos-update --skill uos-protect --skill uos-close --skill uos-panel --skill uos-awake
```

The plugin and Skills CLI use the repository. For the verified release in Claude Code, use the Codex installer with `--client claude`. Add `--dry-run` to preview the installer’s choices. The development option `--ref main` skips the release check.

[Client setup and sign-in](examples/workspace-and-faq.md#cli-install-and-sign-in-reference) · [Local install walkthrough](examples/start-remove-safety.md#english)

</details>

## First run

Send one message in a new project chat.

| Client | Message |
| --- | --- |
| Claude Code | `/uos-opus Set up UOS. Show accounts, allowed files and checks. Wait for approval before saving.` |
| Codex | `$uos-sol Set up UOS. Show accounts, allowed files and checks. Wait for approval before saving.` |
| Antigravity | `/uos-neon Set up UOS. Show accounts, allowed files and checks. Wait for approval before saving.` |

Sign in yourself. Mark private files before approving the project profile. UOS does not recognise them by itself. After a plugin or `npx` install, run `/uos-panel` once in chat (`$uos-panel` in Codex) to [set up the command](examples/live-panel.md#open-it).

**First check** · In the project terminal, run

```sh
uos why --role coding --unit-size m
```

See which model can take a medium coding task and why, or what blocks it.

**First task** · Pick a failing test and ask in chat.

> Show the failing test and proposed files. Once I approve, delegate the fix in a separate copy. Keep the test unchanged. Show both results and the diff.

You’ll see who changed which lines and whether the test now passes. API workers can’t use separate copies or review changes.

<a id="choose-a-coordinator"></a>
<details><summary>Five built-in chat commands for managers</summary>

| Client | Command for your chosen model |
| --- | --- |
| Claude Code | [`/uos-opus`](skills/uos-opus/SKILL.md) for Opus 5.6 · [`/uos-fable`](skills/uos-fable/SKILL.md) for Mythos or Fable |
| Codex | [`$uos-sol`](skills/uos-sol/SKILL.md) for Sol 6.2 · [`$uos-astra`](skills/uos-astra/SKILL.md) for Astra 6.3 |
| Antigravity | [`/uos-neon`](skills/uos-neon/SKILL.md) for Gemini 4 Neon |

To put an API account in charge, add and enable it in the panel’s [Managers](skills/uos-benchmarks/references/relay.md#handover-order) tab.

</details>

## The panel

Run `uos` to open the [panel](examples/live-panel.md). Switch projects at the top left.

- **General** shows quota and API budgets across accounts.
- **Chat** lets you reply to the manager and refresh long Claude Code or Codex chats.
- **Managers** lets you choose who takes over and when.
- **Jobs** shows running, late and waiting tasks with their files and checks.
- **Spend** estimates what your usage would cost at API prices.
- **Settings** lets you pair a phone and open the guide.

<p><picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/panel-managers-dark.en.webp">
  <img src="docs/panel-managers-light.en.webp" width="1000" alt="Managers shows the current account, the next account and the handover order.">
</picture></p>

*“Work” (Codex) manages now. “Second account” (Claude) is next. API accounts can join the order too.*

<p><picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/panel-chat-dark.en.webp">
  <img src="docs/panel-chat-light.en.webp" width="600" alt="Chat on the computer asks for permission to upload to GitHub.">
</picture> <picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/phone-chat-dark.en.webp">
  <img src="docs/phone-chat-light.en.webp" width="196" alt="The same GitHub request on the phone with buttons to refuse or allow it.">
</picture></p>

*The same question on your computer and on your phone. Answer where you are.*

## How it works

1. **Choose.** Pick the model yourself, or let UOS choose by permissions, scores and quota. It redirects work at 90% actual or projected use and stops new assignments at 95%.
2. **Run.** UOS saves an undo point and runs your test before edits.
3. **Check.** UOS reruns the test and can allow one correction if it fails. Use `--high-stakes` for risky files whose names don’t show it.
4. **Decide.** Accept, reject or undo. Undo skips files Git ignores.

**Manager approvals** · By default, **Ask me** gives you the final say on decisions and commits. **Approve for me** lets the manager decide and commit, asking before pushes and releases. **Full access** also allows those for eight hours on the current linked branch.

**Handovers** · A worker passes on one job. A manager passes on the project with a note. Switch managers now or automatically, following your order or the latest quota readings.

**Away from your desk** · Pair your phone over Tailscale and keep the computer on. `uos queue work --until 07:00` works through your queue overnight and starts no new jobs after 7 a.m.

[Run, resume, separate copies and undo](skills/uos-benchmarks/references/run.md) · [Plan several jobs](skills/uos-benchmarks/references/planning.md) · [Handover and phone](skills/uos-benchmarks/references/relay.md) · [Overnight work](skills/uos-overnight/SKILL.md)

## Everyday commands

| In the project terminal | What you get |
| --- | --- |
| `uos` · `uos t` | Browser or terminal panel |
| `uos todo` · `uos todo "Check totals"` | Show or add to the [task list](skills/uos-benchmarks/references/todo.md) |
| `uos run start --help` · `uos undo --unit NAME` | [Task options](skills/uos-benchmarks/references/run.md) or undo by name |
| `uos queue add --help` · `uos queue work` | Job options or start the queue |
| `uos relay on` | Enable manager handover |
| `uos why` · `uos status` | Explain the last choice or list jobs |
| `uos doctor` · `uos review` | Check setup or see the review setting |

In chat, `/uos-protect claude` saves Claude for jobs only it can do. `/uos-close claude` stops new assignments. Reverse with `/uos-protect off claude` or `/uos-close off claude`. Codex uses `$` instead of `/`.

**Explore without signing in** · [Replay a model choice](examples/first-run.md#resolve-lanes-deterministically-offline), download the [simulator](docs/index.html) or run `python3 -I -B skills/uos-benchmarks/scripts/web_panel.py --demo` in a repository copy. Stop with Ctrl+C.

## Is it for you?

UOS helps if you often hit limits or need independent reviews. Small edits may take less time than setup.

## Safety

Providers see the work you send. Keep secrets out of prompts and tests, the panel link private and [local records](examples/workspace-and-faq.md#workspace-files) [out of Git](examples/workspace-and-faq.md#lines-for-your-gitignore). API managers can use more tokens than workers. Set hard limits with the provider. Hooks can miss commands, so keep client permissions on. [Security policy](SECURITY.md)

## Updates

Use Claude Code’s plugin manager or, for copied skills, `/uos-update` (`$uos-update` in Codex). [Manage automatic updates or restore a backup](examples/workspace-and-faq.md#updating-installed-skills).

## Removal

Stop work and back up `.orchestration/`. Uninstall the plugin or [remove the hooks](examples/autonomous-and-hooks.md#enable-per-client) before deleting copied UOS skills. [Removal checklist](examples/start-remove-safety.md#3-remove-uos)

## License

[MIT](LICENSE) · [Release notes](CHANGELOG.md) · [Contribute](CONTRIBUTING.md) · [Türkçe](README.tr.md)
