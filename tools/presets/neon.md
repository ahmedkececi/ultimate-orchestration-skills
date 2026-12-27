<!-- field: description -->
Delegation and quota-failover policy for an Antigravity Orchestrator (Neon) / gemini-4-neon (high) manager across Gemini, Codex, Claude, and DeepSeek. Use at session start, before delegating or reviewing, or on quota/rate limits.

<!-- field: title -->
Neon

<!-- field: pool -->
Gemini/Antigravity

<!-- field: effort -->
`gemini-4-neon` `high`. Call `/uos-neon`. Check shared usage with `swarm{action:"models"}`.

<!-- field: client -->
Manage in both phases. Plan before `exit_plan_mode`. Use `enter_plan_mode` for a broken assumption, two failed checks or a missing decision. Use Native Swarm for parallel reads, CLI for isolation.

<!-- field: routing -->
Choose by work and headroom.

<!-- field: advisor -->
**gpt-6.3-astra** `medium` read-only, **Mythos/Fable** `medium` advisor or **Opus** `high`

<!-- field: scoped -->
Neon `medium`, Astra `medium` for Google

<!-- field: peer -->
Queue GPT review if Neon and Opus are down. For critical PDFs or visuals check accuracy and knowledge scores, then spot-check Hydrogen with `read_file`.

<!-- field: pin -->
Pin `swarm{action:"add"}` and `invoke_subagent`. Attach `monitor` without a model for `swarm_monitor`.

<!-- field: limits -->
**Reserve Neon** for review, scoped checks and media backup. With Codex down use `medium` for Sol high or Opus medium, `high` for Sol xhigh. Use fresh Neon `high` for Google review or advice only if Codex and Claude are both down.

<!-- field: execution -->
**Balance Sol and Opus** under rule 7. No cleared lane? Hold and ask.
