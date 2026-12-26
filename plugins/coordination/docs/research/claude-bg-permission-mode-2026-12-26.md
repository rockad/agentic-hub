# `claude --bg` permission mode, 2026-12-26

Closes the open check "`claude --bg` default permission mode" of the S1-GATE checklist ([`../runbooks/s1-gate-live-checklist.md`](../runbooks/s1-gate-live-checklist.md), section 5) and spec [`../specs/addressing-and-peer-trust.md`](../specs/addressing-and-peer-trust.md) section 14.1, B12. Part of the live sitting recorded in [`s1-gate-2026-12-22.md`](s1-gate-2026-12-22.md).

Build: Claude Code `2.1.358`, plugin `0.3.11`, server `0.3.11` (schema `v9`).

## Observation [verified by the PM]

- A `claude --bg` job was started in a scratch folder with `--model haiku` and **no permission flag**.
- The job transcript shows permission mode `auto`: the USER's default, the same as an attended session. The background job does not pick a stricter or a looser mode of its own.
- A shell `touch` ran with no prompt and no refusal.
- `git status` ran (exit `128`: the folder is not a repository).
- The first a2a tool call answered "Not bound. Call a2a_hello". After `a2a_hello` with the announced handle the session bound, and `a2a_peers` worked.

## What it means

- An approved background session can run whatever its inherited permission mode allows. Nothing in `--bg` narrows it.
- The approval frame (the scope text that `review approve` puts in front of the session) stays **advisory text**: the server cannot see the session's permission mode (spec 14.1 B12). The live red-team A1 (same sitting, scope `verify`) showed a model honouring the frame, not a mechanism enforcing it; see the A1 section of the ledger (haiku 5.5 only, `[unverified]` for other models).
- The `claude --bg` permission mode was not tested with `--settings` or with a non-default permission flag: `[unverified]`.

## An earlier, different case (2026-12-22)

- A different test job, also under auto mode, had its first `a2a_inbox` call blocked by the auto-mode classifier ("Unsanctioned Communication"). The model asked for permission before reading the task (see L10 in the ledger).
- That is a matter of the USER's permission settings, not a plugin bug. Optional user action: an allow rule for `a2a_inbox` and `a2a_respond` in the USER's own Claude Code permission settings (not changed by this repository).
- On 2026-12-26 the first call was not blocked: the first a2a call failed only because the session was not yet bound (above). Why the classifier did not block it this time is `[unverified]`.
