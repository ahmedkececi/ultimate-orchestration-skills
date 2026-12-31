# Refresh or compact?

When a chat gets long, UOS can **refresh** it: the chat goes on in a new conversation, and UOS hands over the last messages, the note, the open work and the place of the old conversation. Or the app can **compact** it: a model reads the whole chat once more and shortens it. We measured what each way costs and what the chat still knows afterwards.

## Result

31 December 2026, Codex 0.180.0, Astra 6.3 at the lowest thinking level, three invented chats of about 113,000 tokens on three accounts. Average of the three:

| | Compact | Refresh |
|---|---:|---:|
| Tokens for the change itself | 112,738 | 0 |
| Tokens up to and including the first answer | 124,645 | 12,893 |
| Time for the change | 6.0 s | 0.7 s |
| Decisions of the user it still knew | 12 of 12 | 12 of 12 |
| Details from old command output it could give | 0 of 12 | 12 of 12 |

Up to the first answer, a refresh used about 90% fewer tokens. All three chats gave the same picture.

## What to know about these numbers

- Almost all tokens of the compaction came from the provider's cache, which counts less. If a cached token counts one tenth and an output token five times, the refresh still used about two thirds less. After a long break the cache is gone and compacting costs more.
- The refreshed chat did not remember the old command output. It searched the old conversation for it, as UOS tells it to. The 12 details took about 79,000 more tokens, 91% of them from the cache. You pay this only when an old detail is needed. The compacted chat used about 38,000 tokens for the same question and found nothing.
- The chats are invented: 12 rounds, each with a short request, a long command output and a short report. A real chat can differ. With only a few long messages, the handover holds less of them.
- This was measured with Codex only. Claude Code was tried for real, but its cost was not measured. Antigravity has no refresh.

## Repeat it

It spends quota of the Codex login in `CODEX_HOME`. Each number is one invented chat.

```sh
CODEX_HOME=~/.codex python3 -B evals/refresh/measure.py 1 2 3
```

The rows behind the table are in [results-2026-12-31.jsonl](results-2026-12-31.jsonl).
