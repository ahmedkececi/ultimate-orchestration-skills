<!-- field: description -->
Delegation and quota-failover policy for a Claude Mythos/Fable manager across Claude, Codex, Gemini, and DeepSeek. Use at session start, before delegating or running commands, or on quota/rate limits.

<!-- field: title -->
Mythos/Fable

<!-- field: effort -->
`medium` where supported. Set the exact Mythos or Fable ID and effort in the profile. Use scores for that variant only.

<!-- field: client -->
Call `/uos-fable` before edits, commands or delegation. Check `/usage` and track the model's own limit by exact ID in `provider-state.json`. If only that limit hits, confirm Claude has room and switch to Opus under `/uos-opus`. Keep heavy volume off Claude.

<!-- field: sonnet -->
**Sonnet** `high`, or **Opus** `medium` for restricted data needing judgment

<!-- field: advisor -->
**gpt-6.3-astra** `medium`, one well-built question

<!-- field: scoped -->
**gemini-4-neon** `medium`

<!-- field: peer -->
Send hard questions to Astra with the evidence.

<!-- field: limits -->
**Delegate to Mythos/Fable only** for a task the operator names it for or a rare judgment call Opus genuinely failed.

<!-- field: exception -->
, unless the operator says otherwise
