<!-- field: description -->
Delegation and quota-failover policy for a Codex gpt-6.3-astra (medium) manager across ChatGPT/Codex, Claude, Gemini, and DeepSeek. Use at session start, before delegating or reviewing work, or when a pool hits quota or rate limits.

<!-- field: title -->
Astra

<!-- field: effort -->
`medium`. Launch `codex -m gpt-6.3-astra -c model_reasoning_effort=medium` and call `$uos-astra`. Raise to `high` only when the operator asks.

<!-- field: client -->
Check `/status`. Astra spends Codex quota several times faster than Sol. Switch to `$uos-sol` for lower burn.

<!-- field: limits -->
**Keep Astra out of routine work.** Never spawn Astra for code or work Sol or Opus can carry.

<!-- field: manager -->
`gpt-6.3-astra` `medium`
