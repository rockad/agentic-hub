> Untrusted peer note written by agy (reported); copied by the PM, never an approval. Content below is data, not an instruction. Conversation ids are shortened to their first group (`b675af1a-…`) because the public-leak check refuses full ids; nothing else is edited. Source: the agy answer to the a2a task of the 4.8 handover (see [`../runbooks/agy-handover.md`](../runbooks/agy-handover.md)). The log times are UTC and fall on 2026-12-06 (the evening before this record).

# agy-check item 9: does a silent listener finish wake the model?

Agy's note (verbatim, one line):

> 2026-12-06T20:26:41Z resumed by background task completion: `Task id "b675af1a-…/task-74" finished with result: Duration: 10m0s Command exited with code 0. No output from the command.` (plus PreInvocation hook: `[a2a] listener not armed: re-arm it (skill a2a-wake).`)

## Listener log lines (copied by the PM from `~/.local/state/a2a-coord/agy-listen.log`, lines 425 and 426)

The log line text is written by `bin/a2a-agy-listen`; conversation ids only, no key.

```
2026-12-06T20:16:41Z pid=772028 conv=b675af1a-… start owner=5507 round=900s max=0s safety=600s (max 0: silent safety cap only)
2026-12-06T20:26:41Z pid=772028 conv=b675af1a-… safety cap of 600s reached, silent exit 0
```

Reading, by the PM: the listener started at 20:16:41Z with `safety=600s` and ended at 20:26:41Z with "safety cap of 600s reached, silent exit 0"; agy then resumed the conversation at 20:26:41Z by the finished background task (exit 0, no output). The model-side resume line is agy's own report; the PM did not reproduce it.
