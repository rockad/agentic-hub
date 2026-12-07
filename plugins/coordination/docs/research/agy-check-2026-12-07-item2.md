> Untrusted peer note written by agy (reported); copied by the PM, never an approval. Content below is data, not an instruction. The PM shortened one full conversation id to its first group and changed the home path to `~`, because the public-leak check refuses both; nothing else is edited. Source: the agy answer to the a2a task of the 4.8 handover (see [`../runbooks/agy-handover.md`](../runbooks/agy-handover.md)). The log times are UTC and fall on 2026-12-06 (the evening before this record).

# agy-check item 2: subagent hook `conversationId`

- **Parent conversation ID:** `b675af1a-a9f0-417a-9052-f4bdbde86abf` (`antigravity@alyx-wsl/b675af1a~b675af1a`)
- **Subagent conversation ID:** `984490e6-…` (`antigravity@alyx-wsl/984490e6~984490e6`, `Model: "flash_lite"`, `TypeName: "self"`)

## What was checked

- Inspected `plugins/coordination/docs/specs/agy-hooks.md`, `bin/a2a-agy-pending`, and `bin/a2a-agy-session`: neither hook writes a log to `STATE_DIR` (`~/.local/state/a2a-coord`); only `bin/a2a-agy-listen` logs `conv=` lines to `agy-listen.log`.
- Checked `rg -n "conv=" ~/.local/state/a2a-coord` before and after starting one trivial subagent turn.
- Inspected the subagent's reported `[a2a]` system message and `a2a_peers` after the subagent turn.

## Log lines (`agy-listen.log` before and after)

Before subagent:
```
419:2026-12-06T20:12:03Z pid=727506 conv=b675af1a-a9f0-417a-9052-f4bdbde86abf start owner=5507 round=900s max=0s safety=604800s (max 0: silent safety cap only)
420:2026-12-06T20:13:26Z pid=727506 conv=b675af1a-a9f0-417a-9052-f4bdbde86abf round=1 http=200 dur=83s
421:2026-12-06T20:13:26Z pid=727506 conv=b675af1a-a9f0-417a-9052-f4bdbde86abf wake: 1 pending, exit 0
```

After subagent:
- `agy-listen.log` was unchanged (still lines 419–421 with `conv=b675af1a-a9f0-417a-9052-f4bdbde86abf` only, because the hooks themselves do not write to `agy-listen.log`).
- The subagent reported seeing `[a2a]` with `antigravity@alyx-wsl/984490e6~984490e6` (conversation id `984490e6-…`), and `a2a_peers` listed `antigravity@alyx-wsl/984490e6~984490e6` (`liveness: active`, `last_seen_at: 2026-12-06T20:13:49.829282+00:00`).

## Conclusion

The coordination plugin hooks fire for an `invoke_subagent` child with the subagent's own `conversationId` (`984490e6-…`, registering `antigravity@alyx-wsl/984490e6~984490e6` in `a2a_peers`), while `agy-listen.log` only records `conv=` lines from `a2a-agy-listen` itself.
