# Project accounts

Read the provider's terms first. The operator decides which login a project
may use. Never use another login to bypass a limit. OpenAI forbids bypassing
rate limits. Anthropic and Google do not clearly allow continuing on another
account when one is full. Claude and Gemini never switch accounts on their
own. Use another approved provider or wait. The Codex pool is unchanged.

Run these examples from the project root. Set `scripts` to the installed
`uos-benchmarks/scripts` folder. Use the client's own login command.

```sh
CLAUDE_CONFIG_DIR="$HOME/.claude-work" claude auth login
python3 -B "$scripts/accounts.py" set --pool claude --name work --home '~/.claude-work'
python3 -B "$scripts/accounts.py" set --pool gemini --name private
python3 -B "$scripts/accounts.py" list
python3 -B "$scripts/accounts.py" check
python3 -B "$scripts/accounts.py" env --pool claude
python3 -B "$scripts/read_quota.py" --source claude --write
```

Prefix the approved Claude runner with the assignment printed by `env`.
For example, run `CLAUDE_CONFIG_DIR="$HOME/.claude-work" claude -p`.
`env` prints POSIX shell text. In PowerShell, set `$env:CLAUDE_CONFIG_DIR`
to the folder instead. Relative folders start at the project root. Without a home, the alias labels
the current login and `env` prints nothing. Verify the login before each use.
Named Claude readings skip global caches. If the reader cannot see the login,
use a manual reading from that account.

Antigravity has no supported login folder option in `agy --help`.
Gemini accepts only a name. Sign in to the right account yourself.
`GEMINI_DAEMON_DIR` locates the running hub. It cannot select a login.
For Gemini, `check` reports the daemon folder. Login checks use the exit
status of `claude auth status` or `agy usage` and discard all client output.
A failed check can also mean the service is unavailable.

The optional `.orchestration/accounts.json` looks like this.

```json
{"version":1,"accounts":{"claude":{"name":"work","home":"~/.claude-work"},"gemini":{"name":"private"}}}
```

Use 1 to 32 lowercase letters, digits or hyphens. Never use an email or ID.
Use the same alias for the same login across projects and a different alias
for each other login. An alias takes precedence over `shared_quota.py map`.
Quota, reservations and calibration use keys such as `claude:work`.
Refresh quota after choosing an account and before recording its burn.
Pending units keep their original key. To restore the default, run
`python3 -B "$scripts/accounts.py" unset --pool claude`.

This was tested with fake homes and one real login per provider. It was not tried with a second real account.
