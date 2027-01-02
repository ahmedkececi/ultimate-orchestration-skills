# Refresh or compact?

When a chat gets long, Quebee can **refresh** it: the chat goes on in a new conversation, and Quebee hands over the last messages, the note, the open work and the place of the old conversation. Or the app can **compact** it: a model reads the whole chat once more and shortens it. We measured what each way costs and what the chat still knows afterwards.

## Result

31 December 2026, Codex 0.180.0, Astra 6.3 at the lowest thinking level, three invented chats of about 113,000 tokens on three accounts. Average of the three. The last column is what Quebee does now: it also hands over a list of older decisions and old messages that fit the request.

| | Compact | Refresh without old decisions | Refresh |
|---|---:|---:|---:|
| Tokens for the change itself | 112,738 | 0 | 0 |
| Tokens up to and including the first answer | 124,645 | 12,893 | 13,341 |
| Time for the change | 6.0 s | 0.7 s | 2.2 s |
| Decisions of the user it still knew | 12 of 12 | 12 of 12 | 12 of 12 |
| Details from old command output it could give | 0 of 12 | 12 of 12 | 12 of 12 |
| Tokens for these details | 37,731 | 79,376 | 52,020 |
| All together, weighted by price | 20,814 | 21,062 | 12,984 |

Up to the first answer, a refresh used about 90% fewer tokens. All three chats gave the same picture. In the last line a cached token counts one tenth and an output token five times. Even with the search for the details, the refresh cost about 38% less than compacting.

### Does the manager follow old decisions?

In four other invented chats, two English and two Turkish, much was said after the decisions. The manager then got five new requests per chat that touched old decisions, without a reminder. A second model, which did not know the way, read the answers:

| | Compact | Refresh without old decisions | Refresh |
|---|---:|---:|---:|
| Followed | 20 of 20 | 16 of 20 | 20 of 20 |
| Missed or broken | 0 | 4 | 0 |

All four failures came from one chat. The list and the search were also tested alone, on 120 requests that touched a decision and 240 that did not. The search found 40 of the 120 decisions. With the list, 115 of 120 reached the manager.

## What to know about these numbers

- Almost all tokens of the compaction came from the provider's cache, which counts less. After a long break the cache is gone and compacting costs more.
- The refreshed chat did not remember the old command output. It searched the old conversation for it, as Quebee tells it to. You pay this only when an old detail is needed. The compacted chat found nothing.
- The chats are invented: 12 rounds, each with a short request, a long command output and a short report. A real chat can differ. With only a few long messages, the handover holds less of them.
- A small model writes the list of decisions, about 20 seconds in the background per 150 messages. Its tokens are not in the table.
- This was measured with Codex only. Claude Code was tried for real, but its cost was not measured. Antigravity has no refresh.

## Repeat it

It spends quota of the Codex login in `CODEX_HOME`. Each number is one invented chat.

```sh
CODEX_HOME=~/.codex python3 -B evals/refresh/measure.py 1 2 3
```

`follow.py` repeats the second table and `decisions.py` tests the list and the search. `decisions.py` without an argument runs no model. The rows behind both tables are in [results-2026-12-31.jsonl](results-2026-12-31.jsonl).
