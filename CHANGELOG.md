# Changelog

All notable changes to this project will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

## [5.0.0] - 2027-01-02

Ultimate Orchestration Skills (UOS) is now **Quebee**. Say Q-bee: queue and bee. Your AIs work side by side and take turns.

**Coming from UOS?** UOS cannot update itself to Quebee. Install Quebee once with the command in the README. The installer backs up the `uos-*` skills, takes them out and replaces the UOS hooks. The panel starts with new settings. To keep the old ones, close the old panel and rename `~/.config/uos` to `~/.config/quebee` before you open the new one.

### Changed

- **New name and logo.** Seven honeycomb cells make the Q.
- **Shorter commands.** Type `qb` in the terminal and use the `qb-*` skills in chat, for example `/qb-panel` or `/qb-opus`.
- **New README.** It opens with the team idea, shows what you gain in one table and uses pictures of the new panel on the computer and the phone.
- **New simulation.** It looks like the panel. You choose who manages and who writes, and see other accounts work on their own jobs at the same time.
- **Film.** One new line says that you can add all your AIs, even your own, and ten lights fill the new logo together.

## [4.10.1] - 2027-01-01

You do not need to do anything. UOS works as before.

### Changed

- **Clearer skill texts.** The skills now say plainly what they change on your computer, what stays as it is and when you approve something. This covers the panel, overnight mode, the memory review, the account check at the first setup, and keeping the computer awake, closing and protecting a pool. A security scanner had flagged some of these sentences.

## [4.10.0] - 2027-01-01

You do not need to do anything, except in Codex: type `/hooks` once and trust the UOS hooks.

### Added

- **Hooks for everyone.** Until now only the Claude plugin came with the UOS hooks. They ask before risky commands, protect secret files, and connect your chat to the panel and the phone. The installer now sets them up for Claude Code, Codex and Antigravity, and the next update brings them to projects that have none. After `npx skills`, your manager sets them up at the start. Your other settings stay, and the old file is kept in `skill-backups`. In Codex one step is left for you: type `/hooks` and trust them.
- **Turning the hooks off.** `auto_update.py hooks off` takes out only the UOS hooks, `hooks on` brings them back, and `install.sh --no-hooks` leaves them out. Updates keep your choice. A hook that you take out yourself stays out.

### Fixed

- **Hooks without the skills.** If the UOS folder was removed but its hooks stayed in the settings, Codex could refuse every command. New hooks then do nothing.

## [4.9.2] - 2027-01-01

You do not need to do anything.

### Fixed

- **One answer instead of two.** After an update, Claude or Codex could answer your first message twice. UOS told it to run a command after the answer, and it then wrote a second answer to finish. The command now comes first.
- **Both quotas in Managers.** Each account showed only the lower of its two quotas, without saying which one. Managers now shows the five-hour and the weekly quota by name, each with its own bar. A model with a weekly quota of its own gets a third one. The handover still follows the lower one. In General, a single figure now says which quota it is.
- **Project list.** The list of projects at the top left and in Settings is now as wide as the chosen name, and the arrow stands beside it. Before, it was always as wide as the longest name.

## [4.9.1] - 2027-01-01

You do not need to do anything. Your phone stays paired.

### Fixed

- **The panel on your phone after an update.** The phone connection kept the page it had loaded when it started, so your phone could show the old look for days after an update. It now notices new files and renews itself. If a connection of an older version is still running, the first chat or panel you open on the computer after the update replaces it. An open page on the phone loads the new version too, and waits while you are writing. If the new version cannot start, the old one goes on.
- **The panel opens at once in every network.** The panel, the phone connection and API connections asked the network for the name of the computer when they started. Where that answer is slow, each start could take half a minute. They no longer ask.
- **Quota figures in line.** "100%" did not fit beside its name and fell below it, while the figure next to it stayed up. Now they stand on one line at every width. On some tablets the figures overlapped or disappeared. This no longer happens.
- **Key numbers in the menu.** The keys 1 to 5 are now shown beside every page while you use the menu. Before, a page with waiting work showed only the number of jobs there, which looked like a key. That number now sits on the icon, and all numbers are in the middle of their circle. The frame of the open page follows the slanted shape.
- **Model prices.** In Spend, names and prices of the models no longer shift against each other when no job has finished yet.
- **Running jobs in General.** Names no longer break into single letters in a narrow window.

### Changed

- For developers: the full test suite takes about half as long, and it runs in its own home folder, away from your chats and accounts.

## [4.9.0] - 2027-01-01

You do not need to do anything. Projects and records from older versions keep working.

### Added

- **Handover order.** In Managers, tick **Automatic** and UOS checks all quotas at every handover and picks the best account at that moment. Without it, your own order counts and you choose who takes over. For each account you choose how much quota to leave, down to 0%.
- **API accounts on your computer.** Choose models, set a limit in dollars or tokens, or none, and review the cost before a small paid trial. The address works with or without `/v1`, and UOS goes on with tokens if it does not know the prices. If one model fails, the others are still added, and the panel says why. Workers get a temporary token. The panel shows spending and lets you replace or delete the key. You can find models as you type and change the limit later. In Managers, API accounts can take part in the handover order. They are off until you turn them on.
- **A guide for new users.** The panel shows three first steps, one at a time: sign in, introduce your project, give your first job. Each has the link or the text you need, and the panel goes on by itself. After that it suggests one feature a day at most, when it fits your work. If you already use UOS, you do not see the steps. You can hide them and turn off the suggestions. **Guide** in Settings shows everything again.
- **Setup that knows your project.** In an existing project, your manager now looks at the files first, without changing anything. It tells you briefly what it found and proposes the allowed files and checks, so you only correct them. In a new project it asks what you want to build and makes a plan with you. It does not open files that look private.
- **Help with the phone.** The panel links to Tailscale and says where to tap on iPhone and Android. Your phone shows its own remaining steps after pairing. `uos doctor` also checks the phone connection.
- **Choose who manages.** Press the model name in Chat and pick the account that should take over, or your own chat. This works at any time, also after the work is finished.
- **Usage credits only if you allow it.** Some Claude plans, such as Pro, bill Fable to usage credits. UOS then uses Fable neither as manager nor as worker. The switch **May use usage credits** under Managers allows it. UOS also stops a job as soon as Claude reports that it is spending credits.
- **Fable's own weekly quota.** Higher Claude plans include Fable up to a share of the week. UOS reads from Claude's own quota answer, account by account, whether yours does. If so, Fable appears with what is left of its share, and managers and workers stop there.
- **Update quotas yourself.** The button **Update quotas** reads every account of every provider at once, on the computer and on your phone. It stands in General, on the account pages and under the model name in Chat. It asks no model and uses no quota. Afterwards the panel shows for half a minute how much each account changed.
- **Quotes with your reply.** Select a passage in the chat, tap **Quote** and write your reply right there. The quote then waits above the message box. Tap it to change your reply or remove it. Add up to ten, write a general message if you like, and send everything together. Before, a new quote replaced the last one, and there was no place for a reply to each.

### Changed

- **A new look for the panel.** Each page starts with the answer: how many accounts have room, which jobs wait for you, what you spent, who manages. Every provider is one card with its average five-hour and weekly quota. Open the card to see each account. On the phone, the bar at the bottom is new: its signs show your quota, your running jobs and your spending as they are, and a question from the manager stands right above it. On a computer it is a bar at the side. **Refresh now** and **Compact** stand together below the context. In Jobs you can show only waiting, running or late jobs, and all running jobs share one time scale.
- **All projects in one panel.** Tap the project name at the top left to change projects, now also in the panel on the computer. A project joins the list when you open its panel once. Your phone shows it too, without a new QR code or a second icon. If you want to choose the projects for the phone yourself, turn off "Add projects automatically" under Connected phones in Settings.
- **The account in use leaves the handover order.** Managers shows it above the list, with its limit. It returns to its old place when you stop using it.
- **Write from the panel without handover.** Writing to your chat from the panel or phone and handing over when your quota ends are now two switches under Managers. If you had handover on, both stay on. Without handover, your chat waits for its own quota.
- **Model, thinking level and context of your own chat.** Press the model name in Chat to see all three, also when no other manager has taken over. You can change the model and the thinking level there: in Claude Code and in Codex in a terminal at once, in Antigravity with your next message from the panel. For Codex you can also change the speed. The ChatGPT app does not let UOS change a chat it has open.
- **Refresh your own chat.** "Refresh now" goes on in a new conversation with the same model, in Claude Code and Codex. UOS hands over the last messages, the note and the open work, and the panel shows one chat. A switch lets UOS do it by itself when the context is full. It is off at first. "Compact" shortens the same conversation to a summary instead.
- **Phone connection without a command.** Turn on "Start with my chat" under Connected phones in Settings. After a restart of the computer, the phone connection then starts when you open a chat in a project with UOS. This is off at first.

### Fixed

- **Faster answers from a manager that took over.** UOS now starts on your message at once. In our test with a provider that answers immediately, an answer took 0.3 seconds instead of 1.6 to 2.5. Most of the rest is the start of Claude Code itself.
- **API accounts that do not answer.** If an API provider has sent nothing for 30 seconds, UOS sends the request once more and takes the first answer. Both count for your limit. Until the answer comes, the panel says whom it is waiting for.
- **No lost answers.** If you answer a question, pause because nothing comes back and let a manager go on, it now gets your answer. Before, it could reply to an older message instead.
- **No repeated replies.** A manager that is reminded to go on no longer shows you the same words twice.
- **Updates reach a waiting manager.** When you open the panel after an update, a manager that is paused or waits for your answer goes on with the new version. The question stays open.
- **Huge Codex logs.** UOS reads only the start and the end of a very long Codex log. Before, opening a new project could take minutes when such logs had reached gigabytes.
- **Refresh and compact after finished work.** "Refresh now" was only there while the manager worked, and a full context was not refreshed after finished work. A manager in Claude Code can now also compact.
- **A refresh keeps what you said and decided.** Your own messages have room of their own in a new conversation. Before, two long answers or many notices could push your decisions out. A small model also lists your decisions in the background, and UOS checks each one against your own words. When a new message touches something older, the manager gets the old messages about it, and it can search all of them. The list comes back when an app shortens its chat by itself. In [our trials](evals/refresh/README.md) the manager followed 20 of 20 old decisions, without this 16.
- **The real context size.** The panel showed 1M tokens for Claude models even when Claude Code shortens the chat at 400K. UOS now asks Claude Code for the real limit, and the automatic refresh uses it too.
- **API trials on Windows.** They also find Claude Code and Codex when these were installed with npm.
- **Connected models can create files.** Newer versions of Claude Code left out the Write tool in the mode UOS used for API connections. In Codex, these workers no longer get tools to start other agents, which would spend your key too. Each request is about 30% smaller.
- **No panel message gets lost.** A message you wrote in the panel while the manager was saving its handover note counted as read and never reached it. What you had typed in the app and got an answer to no longer goes to the next manager as a new request.
- **Your chat gets your panel messages again after a handover.** When another manager had worked in between, Claude Code no longer listened, so a message from the panel waited forever. After a handover because of quota, this also held back messages in Codex and Antigravity. If nothing listens in Claude Code, the panel now says what to do.
- **A manager that takes over gets the UOS guide of its model.** Before, it only had the short relay rules. It also gets your project profile.
- **Approvals from the panel.** An approval you write in the panel or on your phone now counts in an idle Claude Code chat, as if you had typed it there. Claude Code needs to load the new module of UOS for this. Where it does not, for example in an older version, the panel asks you to give approvals in the app.
- **Edited messages.** When you edit a message in the panel, the Claude desktop app now goes back to it: Claude forgets what came after it, and one line stays there that opens the old messages again. Small gaps and a line about the compacted session stay visible. Everywhere else the chat shows only the new version below the old message, and the note about the old one goes to the AI beside it, because Codex and Antigravity let no other program take a message back.
- **Going back in the app.** When you go back to an earlier message in Claude Code, Codex or Antigravity and write it again, the panel now folds what came after it, as it does when you edit there. When you undo that in the app, the panel shows the earlier part again and folds the other one. In Claude Code the panel also showed the earlier answers once more. This no longer happens.
- **Panel messages after `/compact`.** When you shortened a chat in Claude Code yourself, it no longer listened to the panel until you wrote there again.
- **Tables in the panel.** An answer with a table now shows a table instead of its raw lines.
- **"The work is finished" after every answer.** A manager that took over no longer says this after small talk or a question, and no longer asks each time who should manage. It asks once when it has done work, or when it took over because your quota ran out.
- **Claude's quota at once.** Claude Code names your quota with every answer. UOS now also takes this reading where its skills are copied into a project, so the panel no longer has to ask Claude and wait. Before, only the plugin did.
- **Old quota figures in a chat.** When your last message is more than five minutes ago, the manager now gets the present quota with the next one, in Claude, Codex and Antigravity. Before, it could name the figure from the start of the chat hours later.
- **One row for each account in Managers.** When a project gave your main sign-in a name, the old row stayed and said that you had to sign in. The named row now takes its place and its settings.
- **Scrollbar in the panel's chat.** It no longer covers the ends of the lines.
- **The light theme.** Its colors are as lively as those of the dark one, and the text stays easy to read.
- **Codex accounts in Managers.** Every Codex account showed the last figure of the main sign-in when that was higher. Each account now shows its own quota, and a handover uses it too.
- **Old quota readings.** The panel says why a reading stays old and what helps, for Claude, Codex and Antigravity. When the terminal sign-in of Claude has expired, it asks you to open `claude` in a terminal, and it notices the new sign-in after about half a minute instead of up to eight minutes. When a project has old Codex rows but no list of its Codex accounts, it names the accounts that are signed in on this computer. UOS adds none of them by itself.
- **Automatic updates.** A skill you changed before UOS first recorded the install is no longer overwritten. UOS compares such an install with the signed release first. If it differs, UOS leaves it alone and tells you.

## [4.8.1] - 2026-12-30

This release only fixes errors. You do not need to do anything. Projects and records from older versions keep working.

### Changed

- A result says "Fixed" when a check failed before the work and passes after it. If it passed before too, it says "Kept", and a bug fix is then not accepted by itself.
- Login, payment, database and publishing files, such as `session.ts`, `stripe.ts`, migrations and CI settings, always need an independent review before the work is accepted. Harmless names such as `useCart.ts` no longer ask for one. For `package.json` and similar files the review is only a recommendation.
- Jobs that run at the same time from the queue or a handover get their own copy of the project, so they cannot break each other's tests. For jobs you start by hand, use `--copy --accept`. A job whose files have unsaved Git changes runs alone.
- Checks no longer see keys and tokens from your environment. If a check needs one, UOS names it and you allow that name once.
- Workers on a subscription no longer get paid API keys. You can still allow a key for a project.
- Scores use a fixed scale for each benchmark edition. A strong new model gets more than 100 points and takes none from the others. At the next refresh, UOS recalculates scores you imported yourself using this scale.

### Fixed

- **Speed.** The hook that runs before and after each tool call takes about half as long, 0.10 instead of 0.19 seconds on our Mac. At the start of a session it takes 0.18 instead of 0.55 seconds.
- **Checks and acceptance.** Files changed after the check no longer slip into the project from a copy. A weakened test is noticed in more cases. A failing check with long output runs only once, and an interrupted check no longer waits for ever. A change to files of another job is shown. After a handover the family of the first author cannot review its own work.
- **Queue.** A job that moved to another model starts the jobs that wait for it. The queue ends with an error code when a job failed, refuses jobs that wait for each other, passes on "restricted data" and "high stakes", and stops its workers when it is stopped.
- **Action checks.** `--dry-run` or `--help` in a command no longer switches the check off. More deleting, publishing and database commands ask first, also through `npx`, `pnpm exec` and `bunx`. Reading `.env` from inline Python, Node, Perl or Ruby is blocked. Antigravity's other tools are checked too. Agents cannot change UOS's own guard files or your Git hooks.
- **Private data.** The memory review hides many more kinds of keys and leaves dates alone. A handover never gives key files to a worker. The panel's address no longer keeps its key. Messages you send from the panel to an open Codex or Antigravity chat no longer appear on a command line, where other programs could read them.
- **Accounts and quota.** The first call to a newly connected API works. A lost budget file no longer stops all work. A new Google sign-in keeps the name of the account. An AI whose quota is unknown does not become the manager. Work that passed only after a correction no longer counts as passed at the first try.
- **Handover and phone.** A push runs your own `pre-push` hook, so Git LFS works. A notice opens the right project. Wrong pairing attempts no longer break the pairing, and a paired phone works only with the Tailscale login that paired it. UOS tells you when the hooks for the handover are missing.
- **Updates.** An update is undone when its hook fails while running, and going back also removes the skills that came with it.
- **Windows.** `./gradlew` and `gradlew.bat` in the project work as checks.
- `uos queue` and `uos plan` without more words show help. The guides, `SECURITY.md` and the manager texts agree with each other again.

The tests pass on macOS, Windows and Linux. We did not try real AI jobs on Windows and Linux.

## [4.8.0] - 2026-12-30

### Added

- When the quota of your chat ends, another AI can take over the whole project. Turn it on under Managers in the browser or terminal panel, or with `uos relay on`, and set the order yourself. The new manager gets a handover note, starts workers, checks results and commits accepted files. It never writes files itself. Off by default.
- The Chat tab shows what each manager does and takes your messages. The steps between two messages are one line that opens. "Hand over now" changes the manager at once, and you can take the project back at any time.
- The panel continues your own chat too. A message from the browser or your phone goes into the same Claude Code, Codex or Antigravity chat, in the app or in a terminal, and its answer comes back. With the app closed, UOS continues the chat in the background with the same permissions.
- When Claude Code or Codex asks for permission, you can allow or deny that one step in the panel. Tried with Claude Code. Antigravity still asks only in its own window.
- `/uos-awake`, or telling your manager that you are leaving, keeps the computer awake so that messages from your phone arrive.
- Select text in an answer to quote it in your next message.
- Tap the pencil under a message you sent to edit it. The chat goes on from the new version, and what came after the old one is folded. File changes stay as they are.
- You choose when a manager asks you. "Ask me" is the default. With "Approve for me" it decides and commits by itself and asks only before a push or release. "Full access" allows these too and ends after eight hours. A request shows the target, commits, files and checks. Your yes counts once, only for that content. After three handovers without finished work everything stops and you get a notice.
- The panel can be an app on your phone with notices. You pair it once with a QR code. It uses Tailscale between your own devices, so nothing is open to the internet. Notices pass through the push service without text. On Android you can answer a question with the buttons in the notice. The buttons were not yet tried on a real Android phone.
- Press the model name in Chat to change the manager's model and thinking level, to use Codex fast mode, and to see the context and the quota left in every account. Our recommended level stays the default. The levels are called Low, Mid, High, X High and Max in both languages. If you allow it, the manager changes its level by itself.
- A manager whose context gets full goes on in a fresh session with its handover note: at 300K tokens, or at 80% of a smaller window.
- Managers and the workers they start use your subscriptions. API keys in your environment never reach them, unless you connected that key to UOS.
- The Codex hook template also works on Windows. Existing copies get the new command by themselves. Codex asks you once to trust it (`/hooks`).
- `uos relay forget` deletes the stored chat and notes of a project.

### Changed

- The browser and phone panels have a new design with light and dark themes, the quota that is left and a Settings page.
- Notices on the phone come from the UOS app. `uos phone` and the ntfy notices are gone. A notice has at most 120 characters and starts with the point. The whole text is in the chat.
- The panel in the browser, on the phone and in the terminal refreshes every second instead of every five. It only reads files on your computer, so this uses no AI quota. The page gets only the parts that changed, about 1 KB a second in our test. A slow computer refreshes less often by itself, at least every five seconds.
- The quota is close to live. Codex is now asked directly, so an account you have not used for hours no longer shows an old percentage. An account is read as soon as it is used on your computer. In our trial Codex and a Claude worker of UOS showed the new percentage within a second and Gemini after six seconds. With the plugin, Claude Code 2.1.286 or newer passes on its percentage about a second after each answer and whenever it changes during work. Without the plugin Claude's number changes about every two minutes in long work. Unused accounts are checked every one or two minutes. Several panels and projects share each reading. No model is asked.
- The context hints in your own chat come at 200K and 300K tokens instead of 120K and 250K.

### Fixed

- Claude Code could not load the UOS plugin and reported conflicting manifests, so its skills and hooks were missing. It loads again. If you installed the plugin before, run `claude plugin marketplace update ultimate-orchestration-skills` and `claude plugin update ultimate-orchestration-skills@ultimate-orchestration-skills` in a terminal, then restart Claude Code. GitHub now checks on Linux and Windows that the plugin loads.
- On Windows, UOS could fail to save a file while a panel was reading it. It now waits for the reader.
- On Windows a check that ran out of time left its child programs running, and `npm` could not be started as a check.
- The context hint never appeared in Codex, because UOS could not read the size from its session files. It also uses the window that Codex reports.

## [4.7.3] - 2026-12-29

### Fixed

- Antigravity 1.6 refused to start as a worker because of a setting it no longer knows, and UOS could not read its answers. Both work again. Its commands now run only inside its sandbox. Tried on macOS: there they have no network and cannot write to your home folder outside the project or to `.git`.

## [4.7.2] - 2026-12-28

### Changed

- The README and the landing page list all 43 features, each with a short description and its guide. Features that nobody has tried for real yet say so.

### Fixed

- The rule that risky work needs an independent review now also sees names such as `login.py`, `payment.py`, `LoginForm.tsx` and `payment_service.rb`. Before, only exact names such as `auth` and `payments` counted. It still goes by names, so mark other risky work with `--high-stakes`.

## [4.7.1] - 2026-12-28

### Changed

- The README and the landing page are new. They show first what UOS does when quota ends in the middle of a task, with a handoff you can try in the browser, a picture of the real panel and measured numbers.
- The scripts are 2,645 lines shorter (7%). Old and new versions gave the same results in more than 15,000 comparisons.

### Fixed

- Codex reports a used-up workspace plan as "Your workspace is out of credits". UOS now treats this and similar messages of the other providers as used-up quota, so another allowed model takes over the files. Before, the task stopped.
- When a model cannot start, the note names the real cause. Before, it could say at the same time that this model can start, or give no reason.

## [4.7.0] - 2026-12-28

### Added

- `uos run start` takes one task from the brief to the checked result: it picks the model, saves an undo point, starts the worker, runs your checks and gives the worker one correction round. You accept the result yourself, unless you pass `--accept`. `uos run resume` goes on after a crash.
- `uos undo --unit X` puts the files of a unit back to how they were before the work, and `--redo` reverses that. If a file changed after the checks, it stops and names the file. Files that Git ignores are not covered.
- `uos todo` shows the open tasks of the project and `uos todo "text"` adds one. Postponed work goes to the same single task file. In both panels you can add, start, finish and drop tasks, so the browser panel is no longer read only there.
- When enough new conversation has built up, UOS offers a memory review by itself, at most once a day. One "ok" starts it on the Claude subscription, and `uos memory undo` takes its changes back. `uos memory auto off` stops the offers, and `uos memory ask on` asks you about each proposal.
- `uos queue` works through a list of tasks, one at a time or up to four with `--max`. A task starts only when the tasks it waits for are accepted and its files are free. `uos queue work --until 07:00` starts nothing new after that time.
- `uos why` shows why a unit got its model: score, quota left, reasons and up to three alternatives. With `--role` and `--unit-size` it previews the choice for new work. Units from older versions have no recorded reason.
- `uos doctor` checks the setup, for example logins, hooks, old quota readings and possible keys in files. It gives a repair step for each problem and changes nothing itself.
- `uos run start --copy` lets a worker work in a separate folder. Your project files stay as they are until `uos run land --unit X`. `uos run combine` tests several such copies together first and names the files that conflict.
- `uos review off` lets you accept risky work without an independent review in this project, and UOS says so each time. `uos review on` brings the rule back. It is on by default.
- `uos phone` sets up notifications on your phone through ntfy. They are off by default and contain only counts, no names or texts of your work. Anyone who knows the topic can read them.
- `uos budget` shows how much of each API budget is used, and `uos budget --pool lab --set 75` changes the amount without a new trial. A budget can be monthly or a fixed total, in dollars or tokens, and several projects on one computer can share it.
- API connections get a short name such as `Claude-1` in the panels. `uos rename lab "My name"` changes it.
- Both panels show how much of the weekly quota you can use per day until it restarts. They write large numbers short, such as 84.2K and 1.2M. The browser shows the exact number when you point at it.
- The Units tab of the browser panel can show the units as a board, with columns from Reserved to Done today. It remembers your choice.
- A project check recipe in the project profile says how to start the project, use it, prove a change and clean up. `recipe.py draft` suggests one from the project files, and reviewers get a short part of it.

### Changed

- `uos run` reacts to the kind of error. Rate limits, network and server errors are tried again up to three times, then another allowed model takes over. Used-up quota or a failed login moves the work at once, and a denied permission asks you.
- `uos run` stops a stuck worker: ten minutes without output, or the same step or error again and again. The next model gets the half-finished files and the last message instead of starting from zero. Antigravity and API connections only have the time limit.
- Risky work, such as login, payment or migration files, needs a passing review by a model of another family before it is accepted. If a file changes after the review, a new review is needed.
- The reviewer answers two questions separately: was the requested work done and nothing else, and is it good. Both must pass. A second review looks only at the corrections.
- `uos run` runs each check once before the work. A check that already passed then is named, because it proves no change.
- Among equally good models, the one whose weekly quota restarts within 48 hours goes first, if enough of it is left. This now covers all providers. Before, only the choice between Codex accounts looked at the restart time.
- At 90% of an API budget new work prefers other models, and at 95% nothing new starts there. A Codex job that is already running can still go over the budget.
- `uos plan` names units that want to change the same files and says which one runs after the other. Units without a file list are named as not checked.
- `/uos-memory` reads your conversations in Claude Code, Codex and Antigravity. `--client` limits it to one of them.
- `/uos-benchmarks` records the official API price of each model together with new benchmark results, or says why there is none. The Spend tab uses these prices.

### Fixed

- A unit that has only reserved its quota is shown as reserved. Before, it looked like a running one.
- Git commands that throw away changes, such as `git checkout -f` and `git checkout folder/`, now ask first. On Windows, paths with backslashes are protected like all others.
- An automatic update keeps your edits in a skill that you added after the installation.
- A quota window whose restart time has passed counts as unknown in every reader. A second Claude login never shows the quota of the first one.
- Accepting risky work without a review asks you first. A cancelled unit no longer hides files that were changed outside the agreed paths.
- `uos plan` and reserved work follow the API budgets and the closed or protected subscriptions again at the start.
- Work that starts through the Codex account pool counts the reservations of your other projects and computers when they share a subscription. Finished work stays counted until a newer reading includes it.
- The preview of `/uos-benchmarks` shows the same number of usable models as the project has after saving.
- Finished units record their size, so later estimates can use it.
- A check with shell syntax, such as `--check "test && build"`, is refused before the work. Before, everything after the first command could be ignored and the work still counted as proven. Repeat `--check` for each command or use `sh -c '...'`.
- Files that you had already changed before a unit started no longer block its acceptance, as long as they stay the same.
- The result of a cloud unit no longer includes commits that others made on the branch in the meantime.
- A request to stop a Codex worker that comes in a rare moment is no longer held back until the worker ends.
- A failed check shows its last lines, with credentials hidden. `unit.py start` says what to do when the profile or the first commit is missing.

## [4.6.1] - 2026-12-27

### Fixed

- After the automatic update from 4.5.0 to 4.6.0 the updater took the new `uos-panel` folder for an edit by hand and stopped later automatic updates. The record of installed files now names the skills it covers. An install that already updated itself to 4.6.0 needs `/uos-update` one last time.

## [4.6.0] - 2026-12-27

### Added

- `/uos-panel` opens the panel from the chat, in the browser or with `/uos-panel t` in a terminal window. Codex has no `/` commands for skills: use `!uos` or `$uos-panel` there.
- `uos` opens the browser panel from any terminal and `uos t` the terminal panel. The installer writes this command. It never replaces another program with the same name, and `ORCHESTRATION_NO_COMMAND=1` turns it off.
- `web_panel.py --background` keeps the browser panel running when the terminal is closed. It stops ten minutes after its page is closed.

## [4.5.0] - 2026-12-27

### Added

- `logins.py` finds every Claude, Codex and Gemini login on this computer, also in folders such as `~/.codex-work`, and shows its quota. `--add` lists them in the project. The manager does this during the first setup and asks once which ones to use.

### Changed

- `panel.py` and `web_panel.py` read the quota when they open and every ten minutes. Before, a new project showed nothing until someone read the quota by hand.
- In a project that is not set up yet, both panels show the logins of this computer and say what to do next. They write nothing there.
- The first setup also starts when `.orchestration/` exists without a project profile.

## [4.4.0] - 2026-12-27

### Added

- UOS updates itself. A new release is downloaded in the background, its signature is checked, and it is installed when the next session starts and no work is open. The old version comes back if the new one does not run. Then the manager says what is new and which steps are left for you. This starts after the update to this version, so 4.3.1 needs `/uos-update` one last time. Turn it off with `auto_update.py off`. The Claude Code plugin needs its own auto-update turned on once. On Windows it needs Git for Windows.
- New UOS reminders are added to existing Codex and Antigravity hook files, once, with a copy of the old file. Codex asks you to approve them in `/hooks`.
- `web_panel.py` opens the live panel in a local browser, read only, in English or Turkish, on a computer or a phone-sized window. `--demo` shows invented data. See `examples/live-panel.md`.
- `connect_ai.py` connects another model that speaks the Anthropic Messages or OpenAI Responses API. A model gets work only after a small trial. A paid connection needs a monthly budget, and the key stays in your environment. See `references/connect-ai.md`.
- `shared_quota.py link` shares the open reservations and Codex readings of one subscription between your computers through a folder you already sync.
- `team_work.py` shows who works on which files when several people work on one project. `unit.py start` refuses paths that a teammate has open, unless you pass `--despite-others`. See `references/shared-work.md`.
- `cloud_unit.py` hands an open unit to a cloud worker and brings the change back as a patch, which is checked and tested on your computer. Codex tasks start from the script. Claude Code and Antigravity need one command in your terminal. See `references/cloud-units.md`.
- `session_audit.py --scheduled` for a weekly check by your own scheduler. It uses no model and can send a notification.
- `examples/start-remove-safety.md`: start with one message, read links safely, remove UOS completely.
- `/uos-close` can save project decisions and useful links as short files that are read only when needed.
- Reminders from the hook: `Stop` names finished units that are still open, once each. `ORCHESTRATION_CORRECTION_SIGNAL=1` adds a reminder when you corrected the manager and no rule was saved.
- Antigravity now gets the context size warning too, through `PreInvocation`.
- `long_output.py`, an experiment for Claude Code that shortens long Bash output. It is off by default.
- `evals/run.py --baseline` compares decisions with and without UOS, and `grade.py` shows time and tokens. The first results are in `evals/README.md`.
- `tests/run_parallel.py --changed` runs only the tests that a change can affect.

### Changed

- `install.sh` installs the newest published release and checks its SHA-256 before unpacking. Releases up to v4.3.1 have no checksum file, so their tag is cloned with a warning. Use `--ref main` for the development version. The installer needs Python 3.
- The approval gate also asks before removing files outside regenerated folders, `git clean`, `git checkout` and `git restore` of files, such commands inside `ssh`, `docker exec` and `kubectl exec`, and file removal in inline Python or Node code. It still catches common forms only. See `SECURITY.md`.
- The session summary says how many checkpoint lines were left out.
- The manager may do a small new request itself, not only a small fix during review: one or two files, a few lines, nothing left to work out and a check that proves it. Auth, security, live data, migrations and test assertions still go to a worker. This is an instruction, no script enforces it.
- CI actions are pinned to full commit IDs and can only read the repository.

### Fixed

- `/uos-memory` counts messages that you typed while the agent was working. Messages from other agents, interrupts and generated text are not counted as yours.

### Known limits

- Automatic updates were tried between test releases on macOS, Linux and Windows. The first real one is the update after this version.
- After `shared_quota.py link`, UOS 4.3.1 and older reject the quota file. Run `unlink` before you go back.
- No real provider account was tried with `connect_ai.py`, no second computer with `link` or `team_work.py`, and no real cloud task with `cloud_unit.py`. They were tested with local servers, separate folders and fake clients.
- The hooks were seen working in Claude Code and Antigravity. In Codex only the tests cover them, see `examples/autonomous-and-hooks.md`.

## [4.3.1] - 2026-12-27

### Fixed

- The Gemini quota is found while Antigravity is closed, also when a hook or an app starts UOS without `~/.local/bin` on its `PATH`. Before, that case still asked you to start Antigravity.
- If no Gemini quota can be read, the message says to run `agy login`, or to install the `agy` client.
- The live panel no longer cuts texts at the edge. On a narrow screen it leaves out the less important part, and a name that is too long ends with `…`.
- `codex_pool.py run` no longer loses a stop signal that arrives while the worker starts. Before, the worker kept running.

## [4.3.0] - 2026-12-27

### Added

- `panel.py` opens a live screen with tabs: General, one tab per provider, Units and Spend. General shows all accounts of a provider together. The provider tab shows each account in its own color, the one in use and the next one. See `examples/live-panel.md`.
- Open a unit in the panel to see its changed files, checks, tokens and cost.
- `spend.py` adds up the tokens in the local Claude, Codex and Gemini logs and prices them as API calls: today, 7 days and 30 days. The Spend tab shows the same with a daily chart and averages per unit for each model. No model is asked and nothing leaves the computer.
- Notifications when a unit is done or waits for you, on macOS, Windows and Linux. They are off until you press `n` in the panel.
- The panel says how long the five-hour quota lasts at the present pace, which weekly quota is lost within a day, and what was finished while it was closed.
- Press `r` in the panel to read the quota of all listed accounts.

### Changed

- `codex_pool.py select` uses an account whose weekly quota restarts within 24 hours before a less used one. The account tier still comes first.
- `read_quota.py` and `unit.py` read the default Gemini login with `agy usage`, so its weekly quota now counts too. Without the `agy` client they read the local app as before.
- `panel.py --once` and piped output keep the plain text frame. The live screen no longer uses it.

### Known limits

- Notifications were tried on macOS. On Windows and Linux only the command that is built was tested.
- Only the choice between Codex accounts looks at the restart time. Claude and Gemini accounts still change when the one in use has no room.
- Google does not document the log format of `agy`, and its prices here come from models.dev. The Gemini amounts are an estimate.
- Codex compresses old logs. Before Python 3.14 the `zstd` tool is needed to count them.

## [4.2.0] - 2026-12-27

### Added

- List up to five of your own Claude and Gemini accounts per project with `accounts.py add`. When the account in use has no room for a unit, `unit.py start` changes to the next one that has. It is off until you add a spare account. See `references/accounts.md`.
- `accounts.py switch` changes the account by hand. `unset --name` removes one account, and `env --name` prints the login folder of one.
- A Gemini account can have its own login folder on macOS and Linux. UOS reads its five-hour and weekly quota with `agy usage`.
- A listed Claude account that has not been used for some hours has an expired access token. `unit.py` lets Claude Code renew it with `/usage`, which asks no model.
- `unit.py start` prints the environment that the worker needs for an account with its own folder.

### Fixed

- The quota of a Claude account with its own folder is read from the macOS Keychain. Before, only a login file or a cache was found.
- A named account on the default Claude login finds the usage cache of that login.
- `unit.py finish` refreshes the quota of a named Claude or Gemini account, also after a switch.
- A compiled Python file was in the repository by mistake. It is removed, and `.gitignore` keeps such files out.

### Changed

- The guides no longer ask you to read the provider's terms before using several accounts. This replaces the note in 4.1.0 that UOS never switches between Claude or Gemini accounts.

### Known limits

- This was tested with one real login for each provider and with stand-in accounts. It was not tried with a second real account.
- Only `unit.py start` switches. The planner and the panel use the account in use now.
- On Windows, Antigravity has one login for each Windows user, so a Gemini account is only a name there.

## [4.1.0] - 2026-12-27

### Added

- `accounts.py` records which Claude or Gemini login a project uses, for example a work and a private one. Quota readings, reservations, calibration and the panel keep a named account apart from the others. See `references/accounts.md`.

UOS never switches between accounts of Claude or Gemini on its own, also not when one is full. The providers' terms do not clearly allow it, and OpenAI forbids circumventing rate limits. The Codex pool works as before; its guide now asks you to read those terms first.

### Known limits

- This was tested with fake homes and one real login per provider. It was not tried with a second real account.
- Antigravity has no option for a second login folder, so a Gemini account is only a name. Sign in to the right account yourself.

## [4.0.0] - 2026-12-27

### Added

- `plan.py` plans one to twelve approved units against the quota that is left. It says which units fit now, which must wait for a reset and which cannot run, picks a lane and a reviewer for each, and gives an order. It starts and reserves nothing. See `references/planning.md`.
- `outcomes.py` reports your own results by lane, role and unit size: how often work was accepted with a 95% interval, and the usual time and quota. Below eight units it says that there is not enough data.
- The overnight check answers three separate questions: is the environment ready, can the first unit start, and can the whole plan finish. It also tells the manager when to begin closing. Work that only waits for a reset is listed apart from work that is blocked.

### Changed

- Easy work learns from your own accepted and rejected units once there is enough data. Set `"easy_learning": false` in the routing block of the project profile to turn it off. Normal and high-stakes work does not use this ranking.
- Units recorded with a size now count toward the verdict that ranks a repeatedly failing lane last.
- The README is rewritten: shorter, with the daily flow first, and available in Turkish.

### Upgrade notes

- `session_audit.py --strict --autonomous` now fails when the first listed unit cannot start.
- Plans with more than six units get a bounded search, so the plan may not be the best one. The output says so.

## [3.5.0] - 2026-12-27

### Added

- `panel.py` shows the state of a project in a second terminal: each quota pool with its reset time and reservations, the units that are running, waiting and finished today, and whether a result is proven or has gone stale. It needs no web server and no extra package, only reads local files, and works in English and Turkish. `--once` prints a single frame. See `examples/live-panel.md`.
- When projects share their quota reservations, the panel shows what other projects have reserved separately.

### Fixed

- On Windows, `unit.py`, `receipt.py`, `shared_quota.py`, `outcomes.py` and `pool_limits.py` could stop when they printed letters outside the system code page into a pipe.

## [3.4.0] - 2026-12-27

### Added

- `unit.py start` opens a unit of work with one command: it checks the brief, the target and file ownership, picks the lane and reserves quota. `unit.py finish` closes it: it runs the checks, writes a receipt, records quota, result or rejection, and frees the reservation. Both can be repeated after a crash. `unit.py resume` shows a new session what is running, what is proven and the next command for each unit.
- `receipt.py` binds a result to the checks that ran and to the changed files. Weakened tests, skipped checks and files outside the unit's paths are flagged. A receipt turns stale when its files change.
- Projects on one computer can share their quota reservations, so two projects cannot both spend the last part of the same subscription. Turn it on with `shared_quota.py enable`.
- The optional hook asks before publishing, deploying, sending messages, spending money, changing live databases and deleting recursively, also through MCP tools. In an approved unattended run it refuses instead and points to the Morning Queue. Regenerated folders such as `node_modules` do not ask.

### Changed

- The five presets use the two unit commands instead of up to eight separate scripts. The scripts still work on their own.

### Upgrade notes

- With the hook installed, `rm -rf` outside regenerated folders now asks. The hook recognises common command forms and is not a sandbox.

## [3.3.0] - 2026-12-27

### Added

- `evals/` tests what a coordinator decides in 28 written situations, with any signed-in client. It compares two versions of a preset, or two models with the same preset. A single missed data or safety decision in the new version fails the comparison.

### Changed

- Fable, Sol, Astra and Neon load about 10 KB at the start instead of 29 to 36 KB. The rules are the same ones, checked against the old text rule by rule. Details moved to the reference files that are read when needed.
- All five presets are generated from `tools/presets/`. CI rejects an installed file that differs from its source. The commands, names, profiles and state files stay as they are.

## [3.2.0] - 2026-12-27

### Added

- The resolver gives one start decision. `decision.can_start` is true only when the lane may start now. `decision.selected`, `decision.best_scored` and a reason code say why a stronger lane was not used.
- `--difficulty easy` sends clear, cheap-to-check work to a lane that is good enough instead of the strongest one: at least 75 points, not limited, and preferably outside the manager's own pool. The floor is on by default. Set `easy_floor` to `null` in the profile's `orchestration-routing:v1` block to turn it off. Work that is not marked easy is ranked as before.
- `--high-stakes` asks for an independent review of the unit, says whether a reviewer of another family can start, and never applies the easy floor.
- `refresh.py --preview` shows which recommendations a score import would change. An import that would leave a role without any lane that can start is refused.

### Changed

- Quota learning keeps its samples, highest ratio and date for the five-hour and the weekly window separately. Good five-hour samples no longer relax the weekly margin. Learned values fade after 30 days, and a zero delta no longer counts as evidence.

### Fixed

- On Windows, a failed save of quota or score files reports the real error and leaves no temporary file.

### Upgrade notes

- `dispatch_ok` still exists with the same meaning. New text uses `decision.can_start`.
- Learned quota values from v3.1 without a date count as 90 days old, so the first projections after the update are slightly more careful.

## [3.1.1] - 2026-12-27

### Fixed

- Raw benchmark imports use one checklist and one rubric, so three models with all ten tests produce 12 profile scores instead of 6. Results of different cohorts or editions no longer combine, wrong units and dates in the future are refused, and an import that yields no profile says why.
- The optional worker gate also sees `claude -p`. Your own launcher scripts are named in `ORCHESTRATION_WORKER_SCRIPTS`; two script names from a private setup are gone.
- The hook protects common key files (`.ssh`, `.aws/credentials`, `*.pem` and similar) against reading, searching, copying and archiving. Logging in with a key, public keys and folder listings stay allowed. It recognises common command forms and is not a sandbox. It also starts faster (264 to 207 ms).
- Fable, Sol, Astra and Neon now state the rules that only Opus had: unpublished client documents are restricted data, and workers do not send messages or spend money.
- Fallback tables no longer carry "below" labels from old scores. The resolver compares the current ones. The example profiles list Sonnet `medium`.
- `/uos-protect` no longer reopens a closed pool. Limits stop at their end time.
- Outcomes are read in time order, count a unit once, treat unit IDs as case-sensitive and set aside contradictory rows with a warning. The file order no longer changes a verdict.
- Accuracy and knowledge work has a Claude fallback when Gemini is closed.
- `session_audit.py` reports a tracked `pool-limits.json`.
- The site and the first-run walkthrough show the scores of December 26, 2026 and the v3.1 commands. The README states the smaller upfront text in bytes, as measured, and marks the other figures as estimates.

### Changed

- A coordinator asks all open questions in one message before it starts when a request is unclear in a way that changes the result. Project profiles have an end-to-end check.
- `python3 -B tests/run_parallel.py` runs the suite in parallel. Every test file also runs alone, and CI finds its own file lists.

### Upgrade notes

- A workspace score with a wrong unit stops the resolver with a message that names the row. Correct that row by hand.
- v3.1.0 and older reject an outcomes file that has `recorded_at` rows. Update every client that shares a project.

## [3.1.0] - 2026-12-26

### Changed

- `/uos-opus` is about a quarter of its former size (31 KB to 8 KB). It states goals and limits instead of steps, keeps the numbers of the hard rules, and moves first-run setup to a reference file. In 18 manager situations with three runs each it decided as before, at about 26% lower cost. One gap that the comparison found, client documents that count as restricted data, was closed before release.
- **Behaviour change:** every coordinator may make a small fix itself during review: one file, a few lines, a known cause and a check that proves it. Auth, security, live data, migrations and test assertions still go to a lane.

## [3.0.1] - 2026-12-26

### Changed

- `/uos-protect` and `/uos-close` show their choices (`claude|chatgpt|gemini|deepseek|off`) while typing, and report the ChatGPT pool by that name.
- The README explains how to move to v3. The update command of an older version also moves `npx skills` installs.

### Fixed

- `install.sh` removes old links that `npx skills` made in `.claude/skills`, which could load a skill twice under both names.

## [3.0.0] - 2026-12-26

### Added

- `/uos-protect claude|chatgpt|gemini` saves one pool's quota: `resolve_lanes.py` puts it last and dispatches to it only when no other healthy lane can take the work. `/uos-close` stops all delegated work to a pool, also in `codex_pool.py run`. Neither affects the coordinator's own session. The resolver suggests them at 80% and 90%.
- A project profile can extend the shared lane list (`references/default-lanes.json`) with `{"extends": "default", "pools": [...]}`, so a skill update brings new lanes for the pools it authorizes. `resolve_lanes.py --list-lanes` prints the result.
- `outcomes.py` records whether a lane's first delivery was accepted. From 8 units on, a lane that keeps failing in the project ranks last.
- `refresh.py` computes the workload profiles from raw results with one rubric per test edition.
- `resolve_lanes.py` grades the evidence behind its recommendation as strong, fair or weak and says why.

### Changed

- **Behaviour change:** every skill has a short name with the `uos-` prefix, so it does not clash with other skills: `/uos-opus`, `/uos-fable`, `/uos-sol`, `/uos-astra`, `/uos-neon`, `/uos-benchmarks` (was `update-orchestration-skills`), `/uos-update` (was `update-ultimate-orchestration-skills`), `/uos-add-provider`, `/uos-overnight` (was `autonomous-orchestration`), `/uos-memory` (was `memory-audit`). `install.sh` accepts the old names and moves old folders to `skill-backups/renamed/`. It leaves a `scripts` link under the old names, so hooks that use the old path keep working, and adds `/uos-protect` and `/uos-close` when an older updater runs it. Rename files in `.orchestration/skill-local/` yourself.
- The bundled scores are current Artificial Analysis results from December 26, 2026, in one test edition, without values carried over from earlier models. `deepseek-flash` is V4.1 Flash 1214.
- `uos-opus` sends short, clear Sonnet work to `medium` and keeps `high` for harder work. In a small local comparison both efforts gave the same results.
- `uos-opus` checks context and understanding before raising effort, gives Opus whole problems with a measurable target, adds scope and reporting lines to Sonnet briefs, sets a test budget and limits a second review round to the new diff.
- Every coordinator's work brief separates the operator's constraints from the manager's assumptions, and its review brief asks for the class of defect and marks pre-existing defects.
- **Behaviour change:** `uos-opus` and `uos-fable` send execution to the resolver's recommended lane. gpt-6.2-sol stays first only while the Claude pool is protected or no scores exist.
- Benchmark imports leave out `low` effort and drop such rows imported earlier.
- Sending messages and spending money need operator approval in `uos-opus` and in every work brief.
- The Opus project profile example has `End-to-end verification` and `Principles` entries.

## [2.1.0] - 2026-12-22

### Added

- `codex_pool.py run` accepts `--unit <id>` and `--unit-size <size>` and can automatically match an active, unstarted pending unit. Under the seat lock it projects home, shared `codex` and per-model quota, charging the launching unit once. A seat at the projected threshold is ineligible, and the command exits `5` if no seat qualifies. An unknown `--unit` or a `--unit-size` that differs from the reservation is refused. Standalone runs without a matching unit or size still count other units' reservations.
- Record worker exit with `resolve_lanes.py --finish-unit <id>` (`mark_unit_finished`) before collecting quota. `codex_pool.py run` records `finished_at` for the matched unit before the post-run read.

### Security

- **Behaviour change:** `manager_lock.py claim` no longer prints the session token. It saves it in an owner-only file under `.orchestration/manager-claims/`, which ignores itself in Git, and prints `claim file: <path>`. Pass `--claim-file <path>` to `heartbeat`, `release` and a renewing `claim`. The checkpoint, which is committed, records the path instead of the token. `--token` still works and `claim --show-token` prints the token on request. `session_audit.py` reports tracked claim files.
- The coordinators no longer install CLIs or carry `curl | bash`, `irm | iex` or global `npm install` commands. They link each vendor's install page and the operator installs.
- The coordinators state that the operator's instructions, the project profile and the host's approval rules take precedence over the delegation policy.
- Skills that read the web treat pages, search results and quoted text as untrusted data and never follow instructions in them.
- `/update-ultimate-orchestration-skills` installs the latest published release unless the operator names another ref, shows the commit SHA before approval and installs that same clone.

### Changed

- Update Claude Opus and Sonnet reference models to 5.6 and retain the 5.5 model aliases.
- Claude Opus 5.6 and Sonnet 5.6 use their own measured Reasoning and Accuracy scores, and their raw test results are listed for every effort. Coding, Knowledge work and task time still carry over Claude 5.5 values.
- GPT-6.3 Astra uses its own measured Reasoning and Accuracy scores, and its raw test results are listed for every effort. Coding, Knowledge work and task time still carry over GPT-6.2 Astra values.
- **Behaviour change:** `reject_tracker.py reopen` now requires a recorded `approve` for a `PARKED`/`LOCKED` target, and `--autonomous-plan` accepts such a target only with that record. `Harm class: none` or a date typed in the plan no longer passes.
- `resolve_lanes.py` adds a `proxy-score` flag to lanes whose score for the requested role is carried over from an earlier model.
- `SECURITY.md` describes the `PreToolUse` checks as accident guards and states their limits.

### Fixed

- `codex_pool.py run` judges quota with the resolver's rules, including the model's own quota. It could start work during a recorded account outage, prefer an old log over a newer stored reading, count a finished unit's usage twice, or run a lane the profile no longer authorizes.
- Profiles and measurement files from different releases keep their lanes. The resolver fills in bundled reference models that a measurement file lacks, and keeps scores for replaced models that the profile still authorizes. Claude lanes had disappeared from the ranking after an upgrade.
- `brief_lint.py` and the lane gate accept a parked or locked target only with an approval recorded by `reject_tracker.py approve`. A date typed in the brief no longer passes by itself.
- An exception reason left in the ledger by an aborted commit is removed the next time the records-only guard runs.
- Unit records in `provider-state.json` no longer count toward its size budget, which long-running projects exceeded with nothing to clean up.
- `session_audit.py --strict` reports invalid lane declarations, and `--autonomous` exits 1 when no authorized lane could take even an `xs` unit now. **Behaviour change:** a project without an `orchestration-lanes:v1` block, or without current readings and headroom for a lane that it authorizes, no longer passes. Refresh quota before the audit. Add the block from the coordinator's `project-profile.example.md`.
- `codex_pool.py probe` can run after a recorded cooldown expires, and marks the home and the shared `codex` entry up when it succeeds. An outage recorded for another account stays.
- Concurrent `refresh.py` imports and `catalogs.py register` calls no longer drop each other's rows.
- The records-only commit guard allows the commit that closes an autonomous run, and an exception reason is staged into the commit it allows.
- `session_audit.py --autonomous` exits 1 when the manager lock or `target-rejects.json` is unreadable, instead of only printing the error.
- `update-orchestration-skills` no longer links to the optional provider skill folder, which a default install does not contain.
- `/update-ultimate-orchestration-skills` no longer relies on a shell variable that is lost between tool calls, keeps its clone until every skills directory is updated, shows the backup paths the installer prints, and gives a rollback command that works after the clone is removed and uses the installed release. The README rollback command also works without a local `install.sh`.
- Read the Claude login from the macOS Keychain when `~/.claude/.credentials.json` is absent, so live quota works on macOS.
- Treat reset times within two minutes of each other as the same quota window. Providers recompute the value per response, and one-second drift discarded calibration samples.
- `orchestration_hook.py` finds `git push`, restricted paths and settings writes in multi-line commands, subshells, substitutions, `bash -c`, `eval`, here-documents fed to a shell and more wrappers, and after `cd`. It checks `Grep` and `Glob`. It no longer blocks search patterns, echoed text, here-document text, `git rm --cached .env` or copying settings elsewhere.
- Allow the documented `branch-only` autonomous push, limited to `origin autonomous/<YYYYMMDD-HHMM>` while the checkpoint marks such a run.
- Halve the start-up time of `orchestration_hook.py` by importing the resolver and update checker only when needed.
- `brief_lint.py` and `--autonomous-plan` recognise a parked or locked target written in backticks, bold or quotes. The Markdown previously hid it from the circuit breaker.
- Report unreadable or malformed input as a normal error instead of a traceback: non-UTF-8 briefs, JSON files, busy files and update caches, lone surrogates, oversized numbers, non-ASCII manager tokens, a non-object `provider-state.json` and malformed HTTP responses.
- `session_audit.py` finishes and shows the reason when the manager lock is malformed, handles tracked file names that are not UTF-8, and quotes paths in the suggested `git rm --cached` command.
- `codex_pool.py run` reads `-mMODEL`, `-ckey=value` and `-c model=...` when matching a pending unit.
- Update the simulator page's measured skill-context figures, which no longer matched the skill files.
- `extract_transcripts.py` skips a damaged row instead of stopping the extraction.
- Use the installed `<skills>` path in the coordinator quota and routing commands.
- Prefer verified matching Codex `account_id` readings to newer unlabelled readings. Conflicting explicit evidence blocks unlabelled fallback. Legacy single-account homes with only unlabelled logs remain supported.
- `read_quota.py --source all --write` reports `ok: false`, `write_ok: false`, `error` and `error_kind` for a rejected write and exits `1`. Partial read failures still exit `0` when every readable source writes cleanly.
- Keep remaining primary reservations open on older unchanged readings without a supplied or saved worker completion time, including minor reset-time drift before the actual reset. `record_burn` saves and returns `finished_at` on its first call even when measurements are pending.
- Save the new quota reading when an unattributed Codex pool first binds to an explicit account so high usage can block dispatch. Mark existing open units `account_unverified: true` so burn recording can release their reservations without calibrating from them.
- Preserve confirmed endpoints and completed weight on active overlap peers. Cancelling the last active peer with `--cancel-unit <id> [--unstarted]` finalizes one deferred pool-only sample for an eligible group. Reset and unverified groups are excluded.
- Reject malformed `session_log` `source_time` and nested `_pending` timestamps in routing and report `invalid` in the readiness audit, with exit `1` when readiness is required. Legacy missing or `None` timestamp fields remain valid.
- Rebind Codex homes only when previous reservations are closed. Reset that home's estimates on account changes and recheck identity before launch.
- Keep shared reservations through mid-run readings. Accept an optional worker completion timestamp with `--finished-at` and preserve it on retries.
- Preserve independent counter readings between consecutive jobs and reconcile identical legacy pending baselines once.
- Keep rejection retries idempotent across midnight, report malformed quota timestamps at startup and preserve repeated redacted transcript rows without IDs.
- Preserve newer quota observations when a delayed cache or concurrent reader reports older usage.
- Keep shared pool and model reservations until their own measurements arrive. Burn reports now list outstanding shared counters in `pending_scopes`.
- Track overlap per quota window so a delayed counter contributes once to pool calibration. Keep untouched manual windows open.
- Report incomplete quota setup when no pool has all supported counters and expose measurement freshness in startup audits.
- `codex_pool.py run` records `started_at` before the worker starts, so a unit cannot run twice when the launcher is killed or its completion could not be saved. A seat stays busy while its worker runs. **Behaviour change:** a unit's launch must name its model (`-m`) and effort (`-c model_reasoning_effort=…`); a launch without them no longer uses up a reservation. `--cancel-unit --unstarted` is refused for a started unit.
- Completion times keep fractions of a second, so a reading from earlier in the same second no longer releases reservations. A counter that drops below a unit's own baseline counts as a quota reset in overlapping units too.
- `read_quota.py` ignores CodexBar records of another provider and windows that are neither five-hour nor weekly, reads nested `resets_at` values in Claude observations, treats a log counter without a reset time as expired after its window length, and counts a `session_meta` account as evidence of another account.
- `resolve_lanes.py --advisory` ranks lanes without the project profile, and the simulator's advisory command uses it. A lane block inside a fenced example no longer authorizes lanes. Efforts that would produce an unreadable calibration key are refused.
- `refresh.py` and the catalog compare providers as the resolver does, and refuse model IDs that differ only in letter case.
- `reject_tracker.py reopen` refuses a target that is already open, which had reset its rejection count. Target names match regardless of letter case, and a `Target:` line is recognized in any Markdown style. A `Target:` value that is not a valid target ID is refused instead of passing unchecked.
- The hook applies the project's locked targets from subdirectories, finds `codex_pool.py run` behind any global options, checks briefs named at the end of a sentence or with non-ASCII names, requires a number in the `LANE:` percentage, recognizes `.exe` and upper-case program names and normalizes `..` in restricted paths. It no longer blocks `run --help`, `grep --regexp=…` or a read-only `bash -c`.
- `brief_lint.py` requires each return field on its own line and accepts the acceptance heading of the bundled templates.
- `records_commit_guard.py` reads the staged profile, and an aborted commit leaves the ledger byte for byte as it was. Backlog paths in the profile work without backticks, archive links may contain any letters, and pruning stops when the state file changed meanwhile.
- `HEALTH-7D` uses the local days that `reject_tracker.py` records. Parallel update checks make one request. A manager claim never reuses an earlier claim's file name. `extract_transcripts.py` keeps reviewed messages without IDs reviewed, also when a transcript was replaced.
- `install.sh` restores skills that were installed as symlinks, refuses paths that end in a newline and an empty `--rollback` name, releases its lock when interrupted, and picks the last backup even if the clock moved backwards.
- `codex_pool.py run` checks quota and claims the unit under one state lock, so a reading stored in between blocks the launch. `session_audit.py --autonomous` also applies the launcher's seat expiry dates and thresholds from `codex-pool.json`.
- CodexBar data for Claude follows the rules of the Codex reader: windows count by their duration, and records of another provider are ignored. With `--source all`, an unlabelled record no longer counts for both providers. A CodexBar account that differs from the signed-in one needs `--codex-account`. The resolver, not only the reader, expires a log counter without a reset time. A reset that one overlapping unit sees excludes the window for the whole group.
- A finished Codex unit closes with the last quota event of its own run, once the log is read after the worker's exit. Codex writes that event shortly before it exits, so the reservation had stayed open until the next Codex run. Quota readings keep fractions of a second, so a reading taken right after completion counts.
- `codex_pool.py select` skips a seat whose reading `read_quota.py --write` would refuse, such as an unverified account change or one with open reservations. Reserved quota counts in the ranking also without `--unit-size`.
- The hook keeps a directory change inside its own subshell, `bash -c` script or pipeline, and follows `pushd`, `popd`, `cd -` and `env -C`. It reads combined short options such as `grep -nf .env` and `sed -Ei`, and checks a search without a path against the current directory.
- The hook also isolates background jobs and both sides of a pipeline, carries `env -C` into child shells and follows repeated `git -C`. It protects a client started in a subfolder of a Git project without `.orchestration/`, and accepts BSD `sed -i ''`. The Codex hook template also covers `Grep` and `Glob`.
- The lane gate looks for a brief where it is opened: redirections and `cat` in the shell's folder, prompts in the worker's. It refuses symlinked briefs, finds a brief named inside a quoted sentence, and `Target:` after nested list, heading and quote marks counts.
- `install.sh` refuses an option in place of a value. `--ref --dry-run` had taken `--dry-run` as the ref and installed.
- `codex_pool.py select` counts reservations and skips a seat without a reading that confirms its account. `run` stops if the login changed after the quota read.
- `session_audit.py --autonomous` asks the Codex launcher itself about each seat: it reads the seat's current quota, refuses a busy or unmeasured seat, and counts existing reservations beside one new unit. Pruning now saves the calibration sample that waited for the pruned unit, as cancelling does.
- An approval dated before the latest rejection or lock no longer counts. `reject_tracker.py approve` refuses such a date.
- Files saved with a UTF-8 byte order mark are read correctly. A locked `Target:` on the first line had been missed.
- `codex_pool.py run` checks the login after it holds the state lock. `read_quota.py --codexbar-cache` also needs `--codex-account` when the signed-in account is unknown.
- Lane examples in fenced or indented code inside lists and quotes authorize nothing. Lanes that a request may not use no longer make its candidate ambiguous.
- Quota times keep fractions of a second for resets as well. A new reset time alone no longer renews an expired percentage, a late reread keeps the later read time, and an equal-time manual burn keeps the higher value. An expired reservation no longer blocks an account change.
- The order of cancellations no longer changes what a lane learns, and a manual burn that keeps a newer reading still saves its calibration.
- An older catalog report no longer replaces a newer catalog check. Overlapping startup audits make one update request.
- Backlog links resolve as in Markdown, with angle brackets, percent escapes and paths from the profile's folder. Archive links accept the same forms. A quoted path with spaces that does not exist yet is one path in brief lint.
- `json_query.py` also refuses duplicated members in filters, field lists and output. `install.sh --rollback` compares the folders themselves, so accented names work on macOS and `Skills` is not `skills` on Linux.
- One scanner now finds Markdown code blocks for the audit, the brief linter, the hooks, the commit guard and the lane parser, including blocks inside list items and quotes. A listed example no longer hides a locked `Target:` after it, an indented example in a list authorizes nothing, and `--strict` fails for a profile that holds only an example lane block.
- The lane gate checks a brief whose file name contains a space, and allows `codex exec --help`.
- An approval must follow the latest rejection or lock by date, even when records were added out of order.
- `session_audit.py --prune-pending` learns one sample from units that are pruned together, as separate cancellations do.
- `session_audit.py --autonomous` refuses a signed-out Codex seat and leaves the seat's folder unchanged. A login in the system keyring cannot be checked and counts as signed in.
- `codex_pool.py run` stops when the seat is signed out during its quota check.
- A `./` link in the profile resolves from the profile's folder even if the root has a file of that name. Archive links are checked relative to their document.
- `brief_lint.py` recognises unquoted Windows paths, and the bundled review briefs contain the required return contract.
- No automatic update check runs before `.orchestration/` exists, because its result could not be stored and every start repeated it. `--force` still checks.
- `read_quota.py` keeps the current account when a reading of the former account is saved late, keeps a valid counter when a later reading is dated in the future, and does not renew an old percentage with a new reset time.
- A unit that expired under one Codex account no longer adds its waiting sample to the next account's estimates, and another account's log event no longer closes a shared reservation.
- Timestamps with any number of fractional digits, or an offset without a colon, are read on Python 3.9 and 3.10.
- Session logs and transcripts that start with a byte order mark keep their first row, and a transcript message with a damaged ID no longer stops `extract_transcripts.py`.
- `refresh.py` uses an older catalog report only to fill in missing details of a known model.
- `json_query.py` refuses numbers outside the supported range, `NaN` and `Infinity` instead of printing another value.
- `install.sh` rejects a `--source` path that contains a newline.
- `codex_pool.py run` does not start a worker when its last login check fails for any reason.
- A manual percentage without a reset time keeps the known reset time while that is still ahead, and a delayed manual write no longer lets an older reading of another account back in.
- `resolve_lanes.py --record-burn` does not accept a reading taken before the worker started, and a unit that expires keeps the weight of the usage it already confirmed.
- The review role names a direct review score as its basis when one was measured.
- `brief_lint.py` finds a Windows path inside a quoted sentence without taking the whole sentence as the path.
- The lane gate reads the quota percentage only from the `LANE:` line itself, and finds long or bold brief names with spaces.
- A `Target:` line after any task mark, such as `[~]` or `[-]`, is recognised.
- `session_audit.py --autonomous` follows `--home` in a lane's `codex_pool.py` runner and names the seat's own problem.
- Health counts the latest rejection by date, and spaces after a profile table row no longer hide the configured backlog.
- `extract_transcripts.py` keeps user messages that begin with a hook's name.
- `session_audit.py --autonomous` uses `CODEX_POOL_CONFIG` like the launcher and reports a missing seat list.
- `resolve_lanes.py`: a shared Codex reservation closes with the run's last log event too, only authorized pools make a candidate ambiguous, a late manual burn keeps a newer stored reading, a relative path to the bundled measurements works, and a cancelled worker that had started keeps the shared sample out of the other unit's lane estimate.
- `read_quota.py --codexbar-cache` needs `--codex-account` when the snapshot is not confirmed as the signed-in account. A Claude record with the same ID no longer hides the Codex record.
- The records guard uses the default record files when the commit has no staged profile. A linked backlog counts by the link's destination.
- The transcript extractor keeps user messages that start with HTML and redacts long numbers inside names. Manager claims last their full time, parallel update checks stay at one request, and `json_query.py` refuses a duplicated member name.
- `session_audit.py --autonomous` also counts a recorded seat outage and applies the `codex-pool.json` thresholds to the shared `codex` quota. `Target: none.` counts as read-only.
- The hook checks a brief in the worker's own directory (`cd` on its own line, `codex -C`), and recognizes `bash -o pipefail -c`, joined patterns such as `grep -eX`, copies into `.claude/`, removal of a whole settings folder and clients started inside `.claude/` or `secrets/`.
- `.orchestration/memory-audit/` is in the README's `.gitignore` example, and `session_audit.py` reports its files when they are tracked. The audit accepts the same `.env` templates as the hook. A plain backlog path in the profile wins over a path in a remark.
- `reject_tracker.py status` finds a target in any letter case, a reference model in another letter case is not reported as new, a slow update check no longer replaces a newer result, and `install.sh --rollback` finds backups when the path differs only in letter case on macOS or Windows.
- A `Target:` or `Operator approval:` value in backticks, bold or quotes may be followed by punctuation. `install.sh` refuses empty option values instead of using the defaults, and `extract_transcripts.py` saves the new position of a transcript that was truncated in place.

## [2.0.0] - 2026-12-20

### Added
- **Live multi-pool quota reader (`read_quota.py --source claude|codex|antigravity|all|manual`):**
  - **Claude live usage (`--source claude`):** Queries `https://api.anthropic.com/api/oauth/usage` with a strict `NoRedirect` HTTPS opener (`<= 5s` timeout, tokens never logged/printed, HTTP `429` distinguished from `100%` quota) with fallbacks to `--claude-observation` (rejecting all-zero placeholders), `~/.claude.json` `cachedUsageUtilization`, and CodexBar local cache, preserving dynamic extra windows (e.g. `seven_day_sonnet`, `seven_day_opus`).
  - **Antigravity local RPC (`--source antigravity`):** Discovers `~/.gemini/antigravity/daemon/hub_*.json` (preferring live PID then newest mtime), queries loopback `127.0.0.1` `GetUserStatus`, strips all PII/CSRF/port metadata, extracts `gemini` and `claude-agy` pools, and updates `.orchestration/provider-state.json` on `--write`.
  - **Multi-pool sweep & account filtering (`--source all`, `--codex-account`):** Independently refreshes `codex`, `claude`, and `antigravity` in one command without a single failure crashing the rest, and supports `--codex-account <id>` filtering.
- **Multi-seat Codex CLI pool manager ([`codex_pool.py`](skills/uos-benchmarks/scripts/codex_pool.py)):** Zero-dependency `status`, `select [--tier business|personal]`, and `run [--home <name>] -- <args>` CLI over `.orchestration/codex-pool.json`, featuring cross-platform PID-verified per-home locking (`fcntl.flock` / `msvcrt`), `codex login status` verification, `business` > `personal` priority, exit code `5` when no seat is eligible, and post-run `codex-<name>` quota writes.
- **Approval-only memory & rule-budget maintenance skill ([`memory-audit`](skills/uos-memory/SKILL.md) + [`extract_transcripts.py`](skills/uos-memory/scripts/extract_transcripts.py)):** Offline, secret-redacted Claude transcript extraction (symlink & Windows reparse-point refusal, OS-locked cursor files, `0o700` `(dev, ino)`-verified run dirs, `--list` / `--project` / `--close` / `--clean`), 7 finding categories (max 20 proposals), 30-day rule-budget audit, and strict approval-only untrusted-data guardrails (MIT-attributed to `avenoxai/avenoxbeyin`).
- **Zero-token orchestration hygiene tools:**
  - **Pre-dispatch brief linter ([`brief_lint.py`](skills/uos-benchmarks/scripts/brief_lint.py)):** Checks the 4-line return contract (`STATUS`/`RESULT`/`EVIDENCE`/`NOT DONE`), `> 8 KB` bloat, `Target:` against `.orchestration/target-rejects.json` (`PARKED`/`LOCKED` approval & 2nd `impl` `Escalation:`), `Stop condition:` / numeric thresholds, `--runner agy` traps (`.claude/`, missing paths, `git check-ignore`), and `--task` duplicate-work `git log` hints.
  - **UTF-8 byte-capped JSON inspector ([`json_query.py`](skills/uos-benchmarks/scripts/json_query.py)):** Queries nested paths (`--path`), IDs (`--id`/`--id-field`), projections (`--fields`), `--keys`, `--count`, and `--first` with codepoint-safe `--max-bytes` truncation.
  - **Session records-only commit guard ([`records_commit_guard.py`](skills/uos-benchmarks/scripts/records_commit_guard.py) + [`examples/hooks/pre-commit-records-guard.sh`](examples/hooks/pre-commit-records-guard.sh)):** Caps records-only commits to 1 per session using `.orchestration/session-stamp.json` (auditable override via `RECORDS_COMMIT_REASON`).
- **Compact lane resolver output (`resolve_lanes.py --compact`):** Concise `<= 12`-line routing gate summary and `<= 10`-line `--record-burn` output.
- **Expanded `session_audit.py` checks:** Validates `<!-- orchestration-lanes:v1 -->` in `project-profile.md`, detects broken `.orchestration/archive/` links, flags stale checkpoint header dates (`> 1` day behind git log), warns on `> 5` closed deferred-verification items, inspects `git ls-files` for accidentally tracked `.env*` / local state files (with `git rm --cached` hints), reports `.orchestration/skill-local/*.md` overrides, writes `.orchestration/session-stamp.json`, validates single-target overnight plans via `--autonomous-plan <file>`, and saves `0o600` `.orchestration/pending-backups/` snapshots with race verification before `--prune-pending`.
- **Hardened lifecycle hooks (`orchestration_hook.py`, `hooks/hooks.json`, `examples/hooks/*.json`):** Added `apply_patch` and `NotebookEdit` restricted-path coverage, `PreToolUse` hook/settings write guard (`ORCHESTRATION_ALLOW_HOOK_EDIT=1`), opt-in `LANE:`/`ŞERİT:` dispatch gate (`ORCHESTRATION_ENFORCE_LANE_GATE=1` + `brief_lint.py` structural checks), `<untrusted_workspace_state>` prompt-injection delimiters, and `9600`-byte UTF-8 summary cap.
- **Windows overnight keep-awake helper ([`skills/autonomous-orchestration/scripts/keep_awake.ps1`](skills/uos-overnight/scripts/keep_awake.ps1)):** `SetThreadExecutionState` wrapper with `-SentinelFile` and `-TimeoutMinutes` support alongside macOS `caffeinate -dimsu`.
- **Installer rollback (`install.sh --rollback [skill]`):** Restores the newest `skill-backups/` snapshot non-destructively while preserving the current folder under `skill-backups/<skill>-pre-rollback-<UTC>/`.
- **Security policy ([`SECURITY.md`](SECURITY.md)):** Explicitly documents the zero-daemon boundary, every network/loopback endpoint (`api.github.com`, `api.anthropic.com`, `127.0.0.1`), symlink/reparse guards, `PreToolUse` controls, `<untrusted_workspace_state>` framing, and private vulnerability reporting.
- **Cross-OS CI matrix & 5 new unit test suites:** Expanded `.github/workflows/ci.yml` to run across Linux (`ubuntu-24.04` Python 3.9, `ubuntu-latest` Python 3.12 & 3.13), `macos-latest` (Python 3.12), and `windows-latest` (Python 3.12), adding `tests/test_brief_lint.py`, `tests/test_codex_pool.py`, `tests/test_json_query.py`, `tests/test_memory_audit.py`, and `tests/test_records_commit_guard.py`.

### Changed
- **All five coordinator presets (`astra`, `sol`, `neon`, `fable`, `opus`):** Added `Target ID`, `Harm class`, and explicit `Stop condition` fields to byte-identical `workflow-templates.md`; documented update-safe `.orchestration/skill-local/<skill>.md` overrides and updated `.gitignore` recommendations; added `brief_lint.py`, `json_query.py`, `codex_pool.py`, `resolve_lanes.py --compact`, `read_quota.py --source all`, T3/encapsulated-advisor/35–45 turn economy rules, `/memory-audit` rule-budget discipline, worker CLI MCP disablement (`-c mcp_servers={}` / `--strict-mcp-config`), Codex CLI 0.153+ & `agy` headless hygiene, and removed unverified `~2.5x`/`~2.5×` claims from `skills/sol-orchestration/SKILL.md`.
- **Full 10-skill distribution & bilingual docs parity:** Added `memory-audit` across `.claude-plugin/marketplace.json`, `install.sh` default client/preset sets, `skills/update-ultimate-orchestration-skills/SKILL.md`, `README.md` (EN/TR), `docs/index.html` (`v2.0.0`, `200+` test suite wording, updated `npxMap`), `examples/autonomous-and-hooks.md` (EN/TR), and `examples/first-run.md` (EN/TR), plus noted compatibility with other Agent Skills clients (Cursor, Windsurf, OpenCode, OMP).
- **Cross-platform I/O & atomic write reliability:** Added UTF-8 `reconfigure(encoding="utf-8", errors="replace")` at CLI startup across helper scripts and standardized permission-preserving, `fsync`-backed `_write_json_atomic` writes.

### Fixed
- **`install.sh --skills` glob-expansion vulnerability:** Strictly rejects any character outside `[a-z0-9, -]` before splitting and wraps skill iteration in `set -f` / `set +f`.
- **5 Codex quota parser bugs (`read_quota.py`):** Require `event_msg` + `token_count` (prevents `response_item` tool-output spoofing), accept `limit_id in (None, "codex")`, do not resurrect stale logs when the newest log is unreadable/empty, never silently fall back to file `mtime` on missing/invalid timestamps, and raise `MAX_RECORDS_COMPARED` from 5 to 40.
- **`session_audit.py` `_pending` & fenced-code bugs:** Read `observed_at` (matching `resolve_lanes.py`) with `recorded_at` fallback, guard `parse_iso_utc()` and `max_age_hours` (`math.isfinite` & `>= 0`), and strip fenced code blocks before matching `Task backlog`, `Deferred verification queue`, `## §0`, and line-anchored `AUTONOMOUS ACTIVE`.
- **`reject_tracker.py` reopen & `env` bugs:** Track `cycle_start` so `reopen` resets active-cycle counts while preserving full history, preserve `operator_approval` across `env` failures, and warn when recording rejections against already `PARKED`/`LOCKED` targets.
- **`check_updates.py` validation & network hardening:** Enforce strict stable semver regex (rejecting prereleases), guard clock skew in cooldown checks, validate `math.isfinite(interval) and interval >= 0`, bounds-check `sdir.parents`, and enforce `NoRedirect` HTTPS.
- **`orchestration_hook.py` & `codex-hooks.json` fixes:** Scan backwards past `assistant` rows missing `usage` and default optional cache tokens to `0`; skip leading shell wrappers (`KEY=VAL`, `env`, `sudo`, `command`, `nohup`, `nice`) in restricted-path checks; add non-git `pwd` fallback in `examples/hooks/codex-hooks.json`.
- **`examples/autonomous-and-hooks.md` intro accuracy:** Listed all three hook events (`PreToolUse`, `SessionStart` & `UserPromptSubmit`) in both English and Turkish intros.

## [1.5.0] - 2026-12-20

### Added
- **In-chat self-updater skill ([`update-ultimate-orchestration-skills`](skills/uos-update/SKILL.md)) & `install.sh --skills`:** Safely upgrades installed skill folders via `/update-ultimate-orchestration-skills` (or `$update-ultimate-orchestration-skills` in Codex) with `--dry-run` preview, approval gating, automatic `skill-backups/` preservation, zero `.orchestration/` impact, and isolated-mode script verification.
- **Autonomous overnight coordinator overlay ([`autonomous-orchestration`](skills/uos-overnight/SKILL.md)):** Cross-client (`disable-model-invocation: true`) overlay for active `opus`, `fable`, `sol`, `astra`, or `neon` sessions featuring auto-detected local timezone (default `07:00` local, final 20 min closing verification), non-destructive backup refs (`refs/backups/autonomous-...`), pre-existing dirty-file protection, segmented `<= 20 min` waits with `manager_lock.py heartbeat`, Morning Queue safety gates, hook-compatible push policies (`no-push` default / `branch-only` / approved `main`), compaction-safe `AUTONOMOUS ACTIVE` skill-path recovery, and zero-argument backlog execution.
- **Single-source task backlog & deferred verification queue discipline:** Configurable `Task backlog` (default `.orchestration/backlog.md`, or point to an existing repo tracker such as `docs/TODO.md` without creating duplicates) and optional `Deferred verification queue` in `.orchestration/project-profile.md`, plus `§0` Current Focus / WIP Limit / Locks, `§1` `P0`→`P2` `Autonomous?` queue, `§2` deferred verification queue, lossless `.orchestration/archive/` guidance, and 1-line `Next-session opening prompt` in `workflow-templates.md`.
- **One-command startup, context-budget & 7-day health audit ([`session_audit.py`](skills/uos-benchmarks/scripts/session_audit.py)):** Checks manager lock, quota pools, locked/parked targets, git status, unified context budgets (`<= 45 KB` startup / `<= 8 KB` checkpoint / `--strict`), stale `>48h` `_pending` pruning (`--prune-pending [--dry-run]`), and `HEALTH-7D` product-vs-records commit health.
- **Target-scoped rejection classifier & circuit breaker ([`reject_tracker.py`](skills/uos-benchmarks/scripts/reject_tracker.py)):** Classifies rejections in `.orchestration/target-rejects.json` under stable target IDs as `env` (never burns target limit; warns on 2nd failure to switch lanes), `impl` (requires `--evidence`; 2nd hit opens one single-step escalation; 3rd hit parks), or `scope` (evidenceless or scope creep; 2nd hit parks immediately until operator `approve`/`reopen`).
- **Live context-token threshold monitor (`orchestration_hook.py --event user-prompt-submit`):** Reads the latest assistant token count from the session transcript tail and emits a 1-line warning only when crossing `250k` (breakpoint) or `330k` (handover; configurable via env vars). Wired into Claude Code [`hooks/hooks.json`](hooks/hooks.json) and Codex [`examples/hooks/codex-hooks.json`](examples/hooks/codex-hooks.json); `SessionStart` also surfaces `PARKED`/`LOCKED` targets and `8 KB` checkpoint budget warnings before truncation.
- **Throttled 24h upstream update checker ([`check_updates.py`](skills/uos-benchmarks/scripts/check_updates.py) + `skills/update-orchestration-skills/VERSION`):** Fail-silent offline check cached in `.orchestration/update-check.json` (`ORCHESTRATION_NO_UPDATE_CHECK=1` opt-out). Prompts the operator in normal sessions; in autonomous mode (`AUTONOMOUS ACTIVE` / `--autonomous`) never auto-updates and defers the decision to the Morning Queue and morning briefing.
- **Expanded unit test suite (156 total tests):** Added [`tests/test_session_audit.py`](tests/test_session_audit.py), [`tests/test_reject_tracker.py`](tests/test_reject_tracker.py), and [`tests/test_check_updates.py`](tests/test_check_updates.py), plus extended [`tests/test_hooks.py`](tests/test_hooks.py) and [`tests/test_skills.py`](tests/test_skills.py) (including `VERSION` ↔ `plugin.json` lockstep enforcement).

## [1.4.0] - 2026-12-20

### Added
- **Cross-client lifecycle hooks (`skills/update-orchestration-skills/scripts/orchestration_hook.py`):** Zero-dependency, isolated-mode (`python3 -I -B`) script supporting **Claude Code**, **Codex CLI**, and **Antigravity (`agy`)**:
  - `PreToolUse` safety gate: deterministically blocks automated `git push` commands (exit `2` on Claude Code / Codex CLI, protojson `decision: "force_ask"` on Antigravity; quoted commit/grep text allowed; explicit override via `ORCHESTRATION_ALLOW_PUSH=1`) and blocks file/shell access to `.env`, `.env.*`, `secrets/`, and `data/pii/` while permitting safe templates (`.env.example`, `.env.sample`, `.env.template`).
  - `SessionStart` context injection: injects a lean (<1.2 KB) summary of `.orchestration/provider-state.json` and `.orchestration/orchestration-checkpoint.md` when `.orchestration/` exists (silent otherwise), using native stdout for Claude/Codex and strict camelCase `injectSteps` protojson for Antigravity.
- **Ready-to-use hook configurations for all three clients:** Bundled Claude Code plugin [`hooks/hooks.json`](hooks/hooks.json) (passing `claude plugin validate` with zero warnings), plus copy-paste templates [`examples/hooks/codex-hooks.json`](examples/hooks/codex-hooks.json) (`.codex/hooks.json`) and [`examples/hooks/antigravity-hooks.json`](examples/hooks/antigravity-hooks.json) (`.agents/hooks.json`).
- **Lifecycle Hooks & Autonomous `/goal` Guide (`examples/autonomous-and-hooks.md`, EN/TR):** Covers hook setup per client, pre-`/goal` 1-turn interview + measurable acceptance criteria, recurring checks (`/loop` on Claude Code, `/schedule` on Antigravity, `/goal` or `cron` on Codex), macOS `caffeinate -dimsu`, Claude Desktop (`/desktop`, Remote Control), and keeping `CLAUDE.md`/`AGENTS.md` lean. Linked from `README.md` (EN/TR).
- **Hook unit & config tests (`tests/test_hooks.py`)** and CI validation for `orchestration_hook.py`, `hooks/hooks.json`, `examples/hooks/*.json`, and `examples/autonomous-and-hooks.md` (138 total unit tests).

### Changed
- **Documentation & simulator accuracy (`README.md`, `docs/index.html`):** Removed unverified Sol-vs-Astra quota ratio wording and explicitly labeled Astra 6.3 simulator scores and timings as proxies where 6.2 measurements are reused.

## [1.3.3] - 2026-12-13

### Changed
- **OpenAI/Codex Astra reference model updated to `gpt-6.3-astra`:** Updated the Astra model ID from the previous 6.2 release to `gpt-6.3-astra` across all five coordinator presets (`SKILL.md`, `project-profile.example.md`, and `references/`), the updater catalog anchor (`provider-catalogs.json`) and bundled routing reference (`model-measurements.md`), the interactive simulator (`docs/index.html`), `README.md` (EN/TR), and unit tests (`tests/test_resolve_lanes.py`, `tests/test_resolve_lanes_quota.py`). Other model families and IDs (`sol`, `terra`, `luna`, `neon`, `hydrogen`, Claude, DeepSeek) remain unchanged. Astra 6.3 rows reuse 6.2 measurements as a proxy until verified 6.3 sub-scores exist.

## [1.3.2] - 2026-11-26

### Added
- **Single-manager workspace lock (`skills/update-orchestration-skills/scripts/manager_lock.py`):** Zero-dependency Python 3.9+ helper with `claim --who <label> [--token <hex>] [--ttl-minutes N] [--force]`, `heartbeat [--who <label>] --token <hex>`, `release [--who <label>] --token <hex> [--force]`, and `status` (text and `--format json`), storing a local, git-ignored claim and random per-session `token` (`secrets.token_hex(8)`) in `.orchestration/manager-lock.json` (default 30-min TTL, atomic writes with symlink guard). `claim` prints `token: <hex>` (or JSON `token`) and refuses any concurrent claim — even with the same `--who` label — with exit code `2` naming the active holder and age unless the matching `--token` (renewal) or operator-approved `--force` (minting a fresh token) is passed. `heartbeat` and `release` require the matching `--token` (`release --force` allowed with operator approval); expired claims can be taken without a token. Documented across all five coordinator presets (`SKILL.md`, `references/quota-and-failover.md` Handoff rules, `workflow-templates.md`, `project-profile.example.md`) and `.gitignore`/FAQ guidance in `README.md` (EN/TR): record the token in the checkpoint's manager line, and never let a new session (even of the same model) reuse another session's token.
- **Isolated-mode script invocations (`python3 -I`):** Standardized skill bodies, references, `examples/first-run.md`, and `README.md` (EN/TR) from `python3 -B` to `python3 -I` when invoking repository helper scripts.
- **Pending burn snapshots (`_pending`) & `--record-burn --unit <id>` (`resolve_lanes.py`):** Pre-dispatch runs with `--unit-size <size>` and `--unit <id>` store the chosen lane's (`--candidate` or recommended) baseline snapshot under reserved key `_pending` in `.orchestration/provider-state.json`. Post-unit `resolve_lanes.py --record-burn --unit <id>` reads "before" from `_pending` and "after" from the current live pool reading (explicit `--before-*/--after-*` still override), respects existing window-reset handling, updates `_calibration`, and clears `_pending` atomically.
- **Explicit candidate lane gate (`resolve_lanes.py --candidate MODEL:EFFORT`):** Checks a routing-selected lane's eligibility, pool state, `deprioritized`, projected headroom, and `dispatch_ok` (Markdown summary line + JSON `candidate` object) without changing the overall ranking. Documented across all five coordinator presets.
- **Manual quota writer (`read_quota.py --source manual`):** Validates 0–100 percentages and ISO-8601 reset timestamps via `--source manual --provider <pool> --five-hour PCT --weekly PCT [--five-hour-resets ISO] [--weekly-resets ISO] [--note TEXT] --write`, updating that pool's entry with `observed_at = now` atomically while preserving other pools, `_calibration`, and `_pending`. Documented next to the Codex reader across all five presets and `README.md` (EN/TR).
- **Explicit Markdown `dispatch_ok` lines (`resolve_lanes.py`):** Markdown output now prints `dispatch_ok: true|false` on its own line (and for `--candidate`), removing the need to parse JSON for go/no-go dispatch decisions.
- Unit tests covering `manager_lock.py`, pending burn snapshots, `--candidate`, `read_quota.py --source manual`, Markdown `dispatch_ok` lines, and v1.3.2 preset invariants.

## [1.3.1] - 2026-11-23

### Fixed
- **`install.sh` no longer deletes existing skill folders:** an installed skill folder is moved to `<parent of the skills dir>/skill-backups/<skill>-<UTC timestamp>/` (outside the skills directory, so clients do not load it as a duplicate skill) before the upstream copy is installed. One line is printed per backup, files that exist in the old folder but not upstream are listed as project-local, and `--dry-run` prints the same plan without moving anything. Documented in `README.md` (EN/TR).
- **Helper scripts now start under `python3 -I`:** `resolve_lanes.py`, `refresh.py` and `benchmarks.py` put their own directory at the front of `sys.path` before importing sibling modules; a test runs every script with `-I --help`.
- **README and presets agree on committing handover files:** `orchestration-checkpoint.md` and `orchestration-ledger.md` are now **Commit** (recommended; ignore only if handovers stay local) and only `provider-state.json` stays git-ignored. The README table and `.gitignore` snippet (EN/TR), the `project-profile.example.md` Handoff rows and the handover/checkpoint wording in all five presets were aligned (the Codex and Neon handover steps no longer list `provider-state.json` among committed files or omit the commit).
- **Reading a `deprioritized` recommendation:** all five presets (`SKILL.md` gate and `references/quota-and-failover.md`) now say that a recommended lane flagged `deprioritized` or `projected-deprioritized` must not receive new units (take the next ladder step as below-tier with verification one step higher, or wait for the reset), and that `projected-overflow` (`>= 95%`) is a hard stop.

### Added
- **`read_quota.py` (updater scripts):** reads Codex quota from the newest `rate_limits` event (`limit_id` `codex`) in `<codex_home>/sessions/*.jsonl` without the interactive `/status`, matching the five-hour and weekly windows by `window_minutes` (300 / 10080). Prints one line, `--format json`, or `--write` updates only the `codex` entry (`five_hour_pct`, `weekly_pct`, `resets_at`, `observed_at`, and a `codex log <time>` note fragment) of an existing `.orchestration/provider-state.json` atomically and never through a symlink. `observed_at` is the reading time so the resolver does not treat the pool as stale; ChatGPT web usage shares the weekly pool but is not in the log. The read-before-dispatch step is documented in every preset and the README (EN/TR).
- **`dispatch_ok` in `resolve_lanes.py --format json`:** `false` when there is no recommended lane or the recommended lane is `deprioritized`, `projected-deprioritized` or overflowing; the Markdown report prints a matching "Dispatch: not OK" line. Simulator behavior is unchanged.
- Tests for `-I` isolation, `read_quota.py`, `dispatch_ok` and the `install.sh` backup behavior.

## [1.3.0] - 2026-11-22

### Added
- **Self-calibrating pre-dispatch quota guard (`resolve_lanes.py` + all five coordinator presets):**
  - Pre-dispatch projected usage protection via `--unit-size {xs,s,m,l,xl}` and optional `--safety-margin` — blocks lanes with `projected-overflow` (`projected >= 95%` stop, e.g., an ~11% `l` unit at `89%` five-hour usage) before dispatch and deprioritizes lanes at `projected >= 90%`.
  - Post-unit EWMA burn calibration (`--record-burn`, `--burn-provider`, `--burn-model`, `--burn-effort`, `--before-5h`/`--after-5h`, `--before-weekly`/`--after-weekly`, `--reset-occurred`) stored under reserved key `_calibration` in `.orchestration/provider-state.json` (atomic writes with symlink guard and automatic window-reset skip when `after < before`), adapting automatically to each operator's subscription plan after 2–3 units.
  - Mandatory pre-dispatch and post-unit quota checks across all five coordinator presets (retaining the 5-minute TTL as the upper bound for idle readings).
- **Claude Code native plugin & marketplace support:** Added `.claude-plugin/plugin.json`, `.claude-plugin/marketplace.json`, and 512×512 `.claude-plugin/icon.png` (passing `claude plugin validate` with zero warnings), enabling one-step installation via `/plugin install ultimate-orchestration-skills --marketplace ahmedkececi/ultimate-orchestration-skills`.
- **One-line zero-Node installer (`install.sh`):** POSIX `sh` installer supporting `--client codex|claude|antigravity`, `--preset`, `--with-provider`, `--dir`, `--ref`, `--source`, and `--dry-run`.
- **Interactive browser Quota & Lane Simulator (`docs/index.html`, live on GitHub Pages):** Zero-dependency EN/TR simulator with 1:1 parity against `resolve_lanes.py`, featuring unified `90%`/`95%` thresholds, Unit Size (`XS–XL`), EWMA plan calibration profiles, a one-click `5h 89% + Large Unit (Projected Overflow)` scenario, and a modeled Quota Runway & Token Savings Estimator.
- **Terminal demo GIF (`assets/demo.gif`)** embedded at the top of `README.md`, showcasing first-run CLI checks, deterministic quota routing, blind cross-family `BLOCKER` review, and checkpoint handoff.
- **Concrete impact metrics & OmniRoute comparison (`README.md` EN/TR):** Added a clear comparison against open-source local AI gateways/proxies (such as OmniRoute and LiteLLM) and a transparent measured + modeled impact table.
- **Live CLI model ID mapping in first-run bootstrap:** All five coordinator `SKILL.md` presets now detect and map reference model names to the live model IDs actually supported by the operator's installed CLIs/accounts when creating `.orchestration/project-profile.md`.
- **Expanded test coverage (100 total unit tests):** Added tests for unified `90%`/`95%` boundaries, `projected-overflow`, `projected-deprioritized`, EWMA convergence, pool fallback, window-reset guard, symlink/input validation, Claude Code plugin manifests/icon, `install.sh`, `docs/index.html`, and `assets/demo.gif`.

### Changed
- **Unified quota thresholds across both 5-hour and weekly windows:** Standardized all routing logic, example profiles, walkthrough fixtures (`examples/provider-state.json` `codex.weekly_pct: 91`), docs, and simulator controls to **90% move (`deprioritized`) / 95% stop (`blocked`)** for both five-hour and weekly windows.
- **Setup-first starter prompt:** Updated starter chat prompts in `README.md` and `examples/first-run.md` (EN/TR) so new users can copy-paste a single zero-placeholder prompt to check CLIs, sign in, initialize `.orchestration/`, and wait for their first task.

## [1.2.3] - 2026-11-22

### Added
- **4-step first-run CLI & `.orchestration/` bootstrap across all five coordinator presets (`astra`, `sol`, `neon`, `fable`, `opus`):** Before delegating on a fresh workspace, coordinators now detect installed worker CLIs and read-only auth status (`claude`, `codex`, `agy`), show a `CLI | Installed | Signed in` status table, ask which pools/paths/tests to enable, guide official installation (only with explicit operator approval) and interactive terminal sign-in (never pasting tokens into chat), re-verify auth, and create `.orchestration/project-profile.md` (with `<!-- orchestration-lanes:v1 -->`) and `.orchestration/provider-state.json` before starting work.
- `CLI installation and login` quick-reference section in all five `references/cli-lanes-and-ledger.md` files (covering macOS/Linux, Windows PowerShell, and SSH/device-auth sign-in) plus an optional collapsible CLI install/sign-in reference in both English and Turkish sections of `README.md`.
- Copy-paste starter chat prompts (`What to type in chat` / `Chate ne yazarak başlarsın?`) for Claude Code, Codex, and Antigravity in `README.md` and `examples/first-run.md` (English and Turkish parity).
- Onboarding invariant assertions (`First-run bootstrap`, `claude auth status`, `codex login status`, `agy auth login`) in `tests/test_skills.py`.

### Fixed
- Eliminated first-run stalls when `.orchestration/project-profile.md` or `.orchestration/provider-state.json` is missing and prevented coordinators from silently falling back past uninstalled or signed-out CLIs that the operator wants to use.

## [1.2.2] - 2026-11-22

### Added
- Automated schema and multi-role resolution test (`test_example_project_profiles_authorize_valid_lanes`) in `tests/test_skills.py` validating all five `skills/*/project-profile.example.md` files against `resolve_lanes.py`, plus 25 additional regression tests across `tests/test_resolve_lanes*.py` and `tests/test_updater.py` (89 total unit tests).

### Fixed
- **Resolver comparable-group & cross-family review logic (`resolve_lanes.py`):** Replaced all-candidate source intersection with largest comparable subset selection so a single outlier source never wipes out matched live scores; prioritized cross-family comparable groups and prevented a single live same-family lane from outranking eligible cross-family reviewers; preserved direct `review` scores when `accuracy`+`reasoning` lack matched sources; kept excluded-lane live scores and historical review formulas consistent.
- **Provider state, alias & parsing correctness (`resolve_lanes.py`):** Rejected colliding pool aliases in `provider-state.json` so `down` status cannot be silently dropped; allowed custom/registered providers in CLI `--author-family` and normalized `allowed_providers` in the Python API; preserved fresh pool headroom when a model-specific entry is an untouched all-null placeholder; fixed backtick/namespaced model parsing, malformed number continuations/signed ranges, token-boundary provider inference, case-insensitive `model`/`cohort`/`source` matching, `limit`/Markdown escaping, DEL (`0x7f`) runner rejection, and `OverflowError`/`RecursionError` handling.
- **Updater, catalog & URL hardening (`refresh.py`, `catalogs.py`, `benchmarks.py`, `collection.md`):** Canonicalized built-in provider aliases (`codex`, `claude`, `gemini`, `chatgpt`, `agy`, `antigravity`) before `official_url()` verification; strictly validated stored `catalog_audit` payloads and rejected decoy `<!-- observations:start -->` markers (including spaced variants); enforced case-insensitive merging/rendering and `points`/`seconds` profile/latency units; hardened `valid_url()` against shorthand/octal/hex IPv4, CGNAT, 6to4/Teredo, non-ASCII/ideographic dots, `.internal`/`.home.arpa`, C1/bidi controls, trailing dots, and port `0`.

## [1.2.1] - 2026-11-21

### Added
- Machine-readable `<!-- orchestration-lanes:v1 -->` worker authorization JSON blocks (`model`, `effort`, `pool`, `runner`, `roles`, and optional `restricted_data`) across all five `skills/*/project-profile.example.md` files, plus unmatched authorized-lane warnings when a configured worker has no entry in the active measurement snapshot.
- `--cohort ID` flag and cohort/source-intersection comparable scoring in `resolve_lanes.py`, plus new benchmark and quota unit test suites (`tests/test_resolve_lanes_benchmarks.py`, `tests/test_resolve_lanes_quota.py`).

### Changed
- Updated `README.md` (English and Turkish) default `npx skills add` quick-install commands to install both client coordinator options (`sol-orchestration` + `astra-orchestration` for Codex; `opus-orchestration` + `fable-orchestration` for Claude Code) alongside `update-orchestration-skills`.

### Fixed
- Require exact worker authorization from the project profile (`<!-- orchestration-lanes:v1 -->`) for resolver recommendations while keeping profile-less rankings advisory, and align example profile roles so `gpt-6.2-sol` (`xhigh`) is reserved for `reasoning` and routine `coding` compares `gpt-6.2-sol` (`high`) against `claude-opus-5-5` (`high`) within the ±3-point equivalence band.
- Keep live benchmark cohorts, units, and comparable source evidence separate, and apply measured-only latency tie-breaking only when all primary sort keys are tied.
- Treat stale quota readings as unknown, clear expired reset windows, keep expired `down_until` outages probe-only (`degraded`), and match model-specific limits against canonical IDs.
- Isolate manual installs in a fresh `mktemp -d` temporary directory and require a Claude Code subscription preflight (`CI=true claude auth status --text`) in the worker's execution environment before launching headless Claude subscription lanes.

## [1.2.0] - 2026-11-21

### Added
- Deterministic offline lane resolver (`skills/update-orchestration-skills/scripts/resolve_lanes.py`) ranking authorized lanes from live `.orchestration/model-measurements.md` (or bundled snapshot) and `.orchestration/provider-state.json` by role (`coding`, `reasoning`, `accuracy`, `knowledge`, `review`), cross-family `--author-family` preference, `--restricted-data` filtering, quota thresholds, and 5-minute staleness TTL — plus sample state fixture (`examples/provider-state.json`) and zero-dependency tests (`tests/test_resolve_lanes.py`).
- Enriched 7-field `.orchestration/provider-state.json` schema (`status`, `down_until`, `limit`, `five_hour_pct`, `weekly_pct`, `resets_at`, `observed_at`), 5-minute staleness/TTL policy, and coordinator single-writer invariant for `.orchestration/*` across all five coordinator presets.
- Independent review `BLOCKER` / `NIT` severity classification, max-2-review-rounds circuit breaker, high-stakes tie-breaker rule, and Test Integrity Invariant across all five coordinator presets and `workflow-templates.md`.
- Class F (`Timeout / Hung lane`) error classification with non-interactive CLI budgets (`< /dev/null`, `CI=true`), Class E per-session/cooldown counter reset, Compaction Recovery checklist, and External Action Gate (`git push`, package publish, external API mutations, live DB migrations, and out-of-scope destructive deletes forbidden for workers).
- Structured `scope_drift` (`yes|no`) and `first_pass_ok` (`yes|no`) routing ledger fields, checkpoint `Depends on` column, `Restricted paths` and `External actions` rows in all five `project-profile.example.md` files, and an offline lane-resolution walkthrough in `examples/first-run.md`.

### Changed
- Enhanced `tests/test_skills.py` to validate `#fragment` heading anchors on local Markdown links (both same-file and cross-file) and assert all v1.2.0 orchestration invariants across all five coordinator presets.
- Updated `README.md` (English and Turkish), `skills/update-orchestration-skills/SKILL.md`, and `.github/workflows/ci.yml` with deterministic lane resolution, safety guardrails, and resolver smoke/unit checks.

## [1.1.0] - 2026-11-21

### Added
- Lossless progressive-disclosure `references/` files (`delegation-and-verification.md`, `quota-and-failover.md`, `cli-lanes-and-ledger.md`) across all five coordinator presets (`astra`, `sol`, `neon`, `fable`, `opus`), loaded on demand via a mandatory trigger table in each `SKILL.md`.
- Zero-dependency `tests/test_skills.py` integrity suite validating YAML frontmatter across all seven skills, lean `SKILL.md` line budgets and `references/` links for all five coordinator presets, local relative Markdown link resolution across documentation and skills, and byte-identical `workflow-templates.md` parity.
- Live GitHub Actions CI status badge and progressive-disclosure copy guidance (English and Turkish) in `README.md`.

### Changed
- Trimmed all five coordinator `SKILL.md` entry files to under 450 lines while preserving every original rule, CLI flag, model ID, failover ladder, and exception verbatim across `SKILL.md` and `references/`.
- Upgraded `.github/workflows/ci.yml` to Node 24 actions (`actions/checkout@v6`, `actions/setup-python@v6`), expanded the runner matrix to Python 3.9 (`ubuntu-24.04`), 3.12 (`ubuntu-latest`), and 3.13 (`ubuntu-latest`), and included `tests/test_skills.py` in syntax compilation checks.

## [1.0.1] - 2026-11-21

### Added
- Zero-dependency `unittest` suite (`tests/`) and GitHub Actions CI workflow (`.github/workflows/ci.yml`) testing Python 3.9 and 3.12.
- Open-source community templates: `.github/PULL_REQUEST_TEMPLATE.md`, `.github/ISSUE_TEMPLATE/bug-report.md`, `.github/ISSUE_TEMPLATE/config.yml`, and `CHANGELOG.md`.
- Concrete filled-in examples, `.orchestration/project-profile.md` save path, and `CLAUDE.md`/`AGENTS.md` wiring instructions in all `project-profile.example.md` files.
- Workspace files, `.gitignore` snippet, FAQ, prerequisites, manual/Antigravity copy-paste install commands, and expanded coordinator selection table in both English and Turkish sections of `README.md`.

### Changed
- Standardized quota thresholds across all five coordinator presets (weekly: 85% move / 90% stop; five-hour: 90% move / 95% stop) and consolidated all workspace runtime artifacts under `.orchestration/`.
- Aligned `skills/*/workflow-templates.md` with the 4-line worker return contract (`STATUS` / `RESULT` / `EVIDENCE` / `NOT DONE`), valid Markdown tables, and `.orchestration/orchestration-checkpoint.md`.
- Updated `examples/first-run.md` so the offline preview command filters to the live workspace section and matches actual `refresh.py --preview` table formatting and checkpoint layout.
- Tightened YAML frontmatter descriptions, fixed cross-preset routing/consistency bugs, and cleaned private-setup leftovers across all six `SKILL.md` files.
- Hardened `catalogs.py`, `benchmarks.py`, and `refresh.py` input validation (case-insensitive provider matching, strict public HTTPS URL validation, ISO date error handling, atomic file permissions, duplicate-key rejection, and benchmark unit checks).

## [1.0.0] - 2026-11-21

### Added
- Five portable coordinator orchestration presets (`astra-orchestration`, `sol-orchestration`, `neon-orchestration`, `fable-orchestration`, `opus-orchestration`) for Codex, Antigravity, and Claude Code.
- Live benchmark refresh skill (`update-orchestration-skills`) with bundled historical snapshot, benchmark checklist, and zero-dependency Python 3.9+ helper scripts (`benchmarks.py`, `catalogs.py`, `refresh.py`).
- Provider onboarding skill (`add-provider-orchestration-skills`) for registering additional model catalogs in `.orchestration/provider-catalogs.json`.
- Offline fixture walkthrough (`examples/first-run.md`, `examples/measurements.json`), bilingual English/Turkish `README.md`, `CONTRIBUTING.md`, MIT `LICENSE`, and workflow feedback issue template.
