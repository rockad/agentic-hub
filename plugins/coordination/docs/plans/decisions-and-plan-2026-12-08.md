# Decisions and plan, 2026-12-08

Status: a record of the user's rulings and the plan, saved to `main` because the weekly Claude quota is low and the session holding them may stop. It is not a spec. Where it says a spec edit is pending, the spec (`docs/specs/addressing-and-peer-trust.md` on the branch of draft PR #158, not yet on `main`) does not yet carry the ruling.

## 1. Standing rule: before 1.0 nothing is set in stone

Stated by the user on 2026-12-08. Until the coordination plugin reaches version 1.0:

- Assume nobody else uses the plugin. No backwards compatibility, no migrations or bridges for old sessions, states or tables, and no additive-only rule for schema changes.
- No earlier decision (a Z-row, a ruling in a spec) is set in stone. A full rewrite or a new decision may reverse it, and "this reverses Zx" is not by itself an argument against a change.
- One safeguard stays: take a verified dump before any live deploy. It protects data on the user's machine; it is not a compatibility measure.

## 2. State on `main` (2026-12-08)

| Item | State |
| --- | --- |
| Config system (`config.json`, 104-key schema, `a2a-config` CLI) | Merged (PR #159, 0.3.0). The user's `~/.config/a2a-coord/config/config.json` exists, mode 0600, valid; `server.allow_writes` set to true by the user. |
| Config follow-up docs, agy evidence for items 2, 4, 9, leak-guard rule 3 | Merged (PR #160). |
| Doctor missing-key hint names `harnesses.<harness>.key_file` | Merged (PR #161). |
| Attended listener guard dropped (Z39, plugin 0.3.1) | Merged (PR #162). Owner pid stays mandatory for background sessions; `A2A_LISTEN_BACKGROUND` is ignored. |
| Live server | 0.3.0, deployed 2026-12-07 after a verified dump; schema v7, no migration. 0.3.1 changes no service behaviour, so no redeploy is needed. |
| Installed plugins | The user updates Claude Code with `claude plugin marketplace update agentic-hub` and `claude plugin update coordination@agentic-hub`, then restarts. agy: `agy plugin install https://github.com/rockad/agentic-hub/tree/main/plugins/coordination`. |
| Spec PR #158 (Z36, Z37, Z38) | Draft, head `6a93784`. It does not yet carry the rulings in section 3. |

## 3. Rulings on the spec's open items (PR #158, section 1.5)

Given by the user in a `/clarify` round on 2026-12-08. "Opus default" is the working default the security design gate recommended.

| # | Item | Ruling | Against the Opus default |
| --- | --- | --- | --- |
| 1 | F1 / Q1: approvals on remote tasks | Reading S: an approval is refused for any remote task; `release-act` is not built; a remote task is released plainly with `review release` and the session asks its user | same |
| 2 | F16 / M-4: after an approval ends | A local task's follow-ups are delivered plainly under `LOCAL_REQUEST_NOTICE`, with no `approval` block; "held again" means "no longer covered by the approval"; no local re-hold path | same |
| 3 | Q3 / M-5: scopes in the first build | All four scopes: `reply`, `read`, `verify`, `edit`. The live red-team of the A1 frame with real models was not run first, and the permission mode of a `claude --bg` job is unchecked; the spec must say both are **[unverified]** | **changed** (default: `reply` and `read` only) |
| 4 | F8 / Q7: skill name | Skill `to` (`skills/to`, `name: to`), invoked as `/coordination:to`. Whether the bare `/to` resolves is **[unverified]** and the build records it | **changed** (default: `a2a-to`) |
| 5 | Q4, Q5: approval hardening | Both gate defaults: `approval.max_followups` (default 5, range 0 to 50, 0 means no carry-over, stored in the approval row at grant); a follow-up from another handle, from the bound handle itself, or from a rebound sender handle ends the approval; the typed phrase carries a view-bound nonce (`approve <last6> <nonce>`, at least 6 characters, single use, valid for `approval.view_ttl_s`, any wrong phrase invalidates it, lockout after repeated wrong phrases) | same |
| 6 | Q6, Q8: state and alias | The server derives `unknown` for a `working` older than a new key `state.working_max_s` (default and bounds to be set in the spec, **[proposed]**). `a2a_send` accepts an alias and the server resolves it, for local-harness keys only; a remote caller gets the same refusal as for an unknown name (no alias oracle, per the D-H rules) | **changed** (default: raw state, the skill resolves aliases) |

Consequences to write into the spec: Reading S retires the remote-scope cap, `release-act`, and the remote parts of 1.1 G4, 4.3, 5.2, 6.4, 7.1, 12.4. Rulings 3, 4 and 6 differ from the gate's defaults, so the narrow security re-check below must cover all four scopes and the server-side alias resolution. Under the standing rule in section 1, migration v8 is a plain rewrite, with no additive-only constraint and no rehearsal requirement.

## 4. Plan

Order matters; nothing below is started unless it says so.

1. **Spec edit (not started).** Apply section 3 to PR #158: sections 1.4, 1.5, 4.3, 5.x, 6, 7.2, 8.1, 10, 11, 12.4, 14.3; the new alias-resolution rules; the `state.working_max_s` key with a default and bounds; mark each ruling decided and keep the unverified items marked. Apply the standing rule of section 1 to migration v8 and to any "additive only" or compatibility wording. Role: docs agent, Sonnet.
2. **Narrow security re-check (not started).** One Opus review of the amended spec, focused on the server-side alias resolution (oracle, D-H rules, remote callers), all four scopes with no red-team, and the nonce and lockout. Then PR #158 leaves draft; merge only on the user's word.
3. **Builds WS1 to WS5 of the master plan (not started).** After the spec merges. The red-team of the A1 frame is an acceptance step for `verify` and `edit` once the build exists.
4. **Acceptance checks for 0.3.1 (not run).** A real 900 s background listener round, and the attended-to-background move test, both in the L8 steps of [`../runbooks/s1-gate-live-checklist.md`](../runbooks/s1-gate-live-checklist.md). agy items 7 (two agy sessions) and 3 (idle-notice cost) of the 4.8 checks are also open.

## 5. Waiting on the user

- Say go for the spec edit of step 1, then step 2.
- Update the Claude Code plugin to 0.3.1 (commands in section 2) and restart; say go to have the PM install the agy plugin.
- Check that API key `a5922a89` (expired 2026-12-07 12:35Z) shows as expired in `a2a-coord key list`.
- The S1-GATE user items: G0, G5a, G5b, G6e, G8, G9, G10, the 36-hour stale-dump flag and L5 ([`../runbooks/s1-gate-live-checklist.md`](../runbooks/s1-gate-live-checklist.md)).
- Optional: `chmod g-w,o-w bin/*` in the development checkout clears the ten `a2a-doctor` mode warnings (umask 002); the installed copies are not affected.
