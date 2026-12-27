<!-- field: description -->
Delegation and quota-failover policy for a Codex gpt-6.2-sol (xhigh) manager (lighter on Codex quota than Astra) across Codex, Claude, Gemini, and DeepSeek. Use at session start, before delegating, or on quota/rate limits.

<!-- field: title -->
Sol

<!-- field: effort -->
`xhigh`. Launch `codex -m gpt-6.2-sol -c model_reasoning_effort=xhigh` and call `$uos-sol`.

<!-- field: client -->
Check `/status`. Sol uses less Codex quota than Astra. Switch to `$uos-astra` only for stronger multi-source synthesis.

<!-- field: limits -->
**No Astra sub-agents or redundant Sol fan-outs** while Claude is open.

<!-- field: manager -->
`gpt-6.2-sol` `xhigh`
