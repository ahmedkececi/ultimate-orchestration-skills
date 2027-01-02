# Project accounts

A project can name the Claude and Gemini accounts it uses. Each account keeps
its own quota, reservations and calibration under a key such as `claude:work`.
This is for your own accounts, up to five for each provider. Each provider's
own terms decide whether one person may use several subscriptions this way, so
check those terms before adding extra accounts. (Türkçe: Bir kişinin birden
fazla aboneliği bu şekilde kullanıp kullanamayacağını her sağlayıcının kendi
koşulları belirler; ek hesap eklemeden önce bu koşulları kontrol et.) The Codex
pool has its own file, see `quota-routing.md`.

`logins.py --workspace . --add` finds logins in folders such as `~/.claude-work` and
lists them for you. The commands below do the same by hand.

Run these examples from the project root. Set `scripts` to the installed
`qb-benchmarks/scripts` folder. Give each account its own login folder and
sign in once with the client's own command.

```sh
CLAUDE_CONFIG_DIR="$HOME/.claude-work" claude auth login
mkdir -p "$HOME/.gemini-work" && HOME="$HOME/.gemini-work" agy login
python3 -B "$scripts/accounts.py" set --pool claude --name main
python3 -B "$scripts/accounts.py" add --pool claude --name work --home '~/.claude-work'
python3 -B "$scripts/accounts.py" set --pool gemini --name main
python3 -B "$scripts/accounts.py" add --pool gemini --name work --home '~/.gemini-work'
python3 -B "$scripts/accounts.py" check
```

`set` names the account in use. `add` lists a spare one. An account without
`--home` uses the client's default login, so only one account can go without.

## Switch when the quota runs short

Switching is off until you add a spare account. After that, `unit.py start`
checks the account in use. If its quota cannot take the unit, it reads the
spare accounts in order and changes to the first one with room. It prints the
change. With no room anywhere, the unit does not start and nothing changes.
The new account stays in use until it runs short too. Running units keep the
account they started on. A pool that you closed or protected stays that way.

`unit.py start` prints an `Environment:` line for an account with its own
folder. Start the worker with it, for example
`CLAUDE_CONFIG_DIR="$HOME/.claude-work" claude -p`. `accounts.py env --pool
claude --name work` prints the same as POSIX shell text. In PowerShell, set
`$env:CLAUDE_CONFIG_DIR` instead.

Only `unit.py start` switches. `resolve_lanes.py`, `plan.py` and the panel use
the account in use now. The session you are talking to keeps its own login.
Change by hand with `accounts.py switch --pool claude --name work`. Remove one
account with `unset --pool claude --name work`, or all of them without
`--name`.

## Good to know

- Antigravity has no login folder option, so Quebee gives it another `HOME`. Its
  settings, history and Git identity then come from that folder too. macOS may
  say that no keychain was found. The client then keeps the login in the folder.
- An unused Claude login needs a new access token after some hours.
  `unit.py` runs `claude -p /usage` with that login to renew it. This asks no model.
- On Windows, Antigravity has one login for each Windows user. Use a name only.
- The names and folders are in `.orchestration/accounts.json`. Do not commit it.
  Use 1 to 32 lowercase letters, digits or hyphens. Never use an email or ID.
- Use the same name for the same login in every project. A name takes
  precedence over `shared_quota.py map`.
- `check` tests each login and hides the client's output. `no` can also mean
  that the service is unavailable.
- `read_quota.py` reads the account in use. If it cannot see a login, enter a
  manual reading for it.

```json
{"version":1,"accounts":{"claude":{"name":"main"}},"spares":{"claude":[{"name":"work","home":"~/.claude-work"}]}}
```

This was tested with one real login for each provider and with stand-in
accounts. It was not tried with a second real account.
