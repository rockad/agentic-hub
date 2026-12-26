# Coordination plugin: master tasklist

This is one of the two live planning documents (the other is [`master-plan.md`](master-plan.md)). It holds how to pick up the work, the status, the milestones, the stream status tables, the todo and the open items for the whole coordination plugin (S0 to S3, go-live and the later tracks). The plan holds the design: stream deliverables and acceptance (plan section 4), decisions (sections 11 and 12), waves and workflow process (section 13). New status goes here; new design goes there; do not add a third planning document.

The full text of the old tasklist (decision records, workstream checklist, every ticked box) is kept as [`../archive/master-tasklist-through-2026-11-14.md`](../archive/master-tasklist-through-2026-11-14.md). Labels: **verified** (read or observed), **reported** (a claim not reproduced), **unverified**. No dates are given for work that has not started. Items marked (user) are user-only: an agent must not do them.

## 0. How to pick up

### 0.1 Start here (copy this into a new Antigravity or Claude Code session)

```
You are continuing the A2A coordination plugin work (`agentic-hub`, `plugins/coordination`).
State on 2026-12-15: `origin/main` is at `83e03ea`, the server and both harness plugins are live at `0.3.6` (schema v8), Z36/Z37 (`WS1` through `WS5`, `0.3.4` to `0.3.6`) are merged and passing all 4 CI workflows, and by the user's 2026-12-15 scope decision the only active remaining work is the S1 exit gate (`S1-GATE`; S2, S3, go-live and LT are parked).

State on 2026-12-22: `origin/main` is at `5ff3859`; the server is live at `0.3.8` (schema v8) and both harness plugins at `0.3.9`. Merged since `2026-12-15`: `#190`, `#191`, `#192`, `#195`, `#197`, `#199` and the bumps `#196`, `#198`, `#200`. The live sitting of `2026-12-22` ([`../research/s1-gate-2026-12-22.md`](../research/s1-gate-2026-12-22.md)) closed G0, G5a, G6a to G6e, G8, G9, L5 and the L8/L9 items except the `/bg` move; open at that date (history): G5b (USER), the `/bg` move decision (USER), A8c, the `36 h` stale-dump line, G10.

State on 2026-12-24: `origin/main` is at `531c35d4` (before PR #205); the plugins are `0.3.10` and the server is `0.3.8` (schema v8). Merged since `2026-12-22`: `#201` (docs), `#202` (`a2a-register ensure` for the `/bg` move), `#203` (the `0.3.10` plugin bump), `#204` (the L10 record). G5b and L10 are done (G5b via PR #205). Open, awaiting the user's disposition: G9, G10, the G1 to G4 evidence (recorded on older builds), the "Known open checks" `Z41`, `WS2`, `WS3`, `WS4`, `A1` and the `claude --bg` permission mode, the `4.8` items #1, #3, #4, #5, #6 and #7, `#170` points 2 and 4, and the skew of server `0.3.8` against plugin `0.3.10`. (Superseded by the state of 2026-12-26 below.)

State on 2026-12-26: `origin/main` is at `f666439` (PR #212); the server and both harness plugins are live at `0.3.12` (schema v9, deployed `2026-12-26`; no server/plugin skew). Merged since `2026-12-24`: `#206` (agy `/clear` cleanup falls back to `ps`, `[unverified on macOS]`), `#207` and `#208` (the approval-frame scope text and `bind_epoch`; they close `#170` points 2 and 4), `#209` (the `0.3.11` bump), `#210` (docs, `39c16b0`), `#211` (the `reply` scope wording decided by the user on `2026-12-26`: "no other tool actions beyond the a2a tools, not even reading files") and `#212` (the `0.3.12` bump). All live checks have been run: G1, G2b, G3, G4, `Z41`, `WS2` (scope `verify`), `WS3`, `WS4` and `A1` on `0.3.11` (not re-run on `0.3.12`; the only code change between the two, apart from the version bump, is the `reply` scope string), and the `claude --bg` permission mode is recorded ([`../research/claude-bg-permission-mode-2026-12-26.md`](../research/claude-bg-permission-mode-2026-12-26.md): mode `auto`, the approval frame stays advisory). The evidence and the gate record of the code PRs are in [`../research/s1-gate-2026-12-22.md`](../research/s1-gate-2026-12-22.md). Remaining before S1 exit: the final Opus delta verification (`G10`), the `G9` drift-list read and the `G7b` allowlist re-read at sign-off, and the USER's sign-off. Open user-side items, not gate items: a macOS live check of the agy `ps` fallback (#206) and the Claude sign-in renewal (it ends about `2026-12-27`). S2, S3, go-live and the cognitive-engine stay parked.

1. Read `plugins/coordination/AGENTS.md`, `docs/README.md`, and sections 1 to 5 of `docs/plans/master-tasklist.md`.
2. Verify live repo state first: `git fetch`, `git log --oneline -8 origin/main`, `gh pr list` (use `gh pr view`, never `git merge-base --is-ancestor`, for squash-merged PRs).
3. Work only in your own git worktree (`git worktree add ../agentic-hub-wt-<you> -b <branch> origin/main`). Never commit in `~/projects/agentic-hub`, stage explicit paths only, and never push `main`, tag, or release without the user's go.
4. Keep decisions in `docs/plans/master-plan.md` sections 11 and 12 final unless the user revises them. Leave unverified runtime claims marked `[unverified]`.
5. Label every statement `verified`, `reported`, or `[unverified]`. Never print secrets, keys, or private hostnames (`<workstation>`, `<storage-host>`, `~/` only). Use vertical lists only and absolute dates (`YYYY-MM-DD`).
6. Never launch, drive, or probe Antigravity (`agy`) unless explicitly authorised for a specific AGY-CHECK; ask the user before `(user)` items. In Claude Code, run Jev pre-flight (`jev_batch_dispatch`, `jev_judge`) per user rules.
7. Merge coordination code PRs only after an Opus `MERGE` verdict and green CI on the exact head; docs updates go straight to `main` (user decision 2026-11-15).
8. Before stopping or when weekly quota nears its limit, stop spawning new agents, record exact state in sections 1 to 4 of `docs/plans/master-tasklist.md`, and commit.
```

### 0.2 Read in this order

1. `plugins/coordination/AGENTS.md` and `README.md` (orientation and rules), then `docs/README.md` (the doc map, section 6).
2. This file, sections 1 to 5 (`docs/archive/master-tasklist-through-2026-11-14.md` holds pre-2026-11-15 history).
3. `docs/plans/master-plan.md`: section 4 (stream deliverables), section 13 (waves), sections 11 and 12 (decisions). Full D1–D40 text is in `docs/archive/consolidated-bridge-v2-plan.md`.
4. `docs/specs/addressing-and-peer-trust.md` (Z36/Z37), `docs/specs/config.md` (`config.json` contract), `docs/specs/server-api.md`, `docs/specs/claude-hooks.md`, `docs/specs/agy-hooks.md`, `docs/specs/admin.md`, and `docs/specs/spikes.md`.
5. `docs/runbooks/s1-gate-live-checklist.md` and `docs/runbooks/agy-handover.md` for remaining S1-GATE execution.

### 0.3 Environment facts

- **<workstation>** (WSL2 workstation): spikes and dev. Docker, `uv`, `bun` are installed. Scratch ports: stub 18120, SP5 18125 to 18127, SP5b 18130 to 18132 (loopback only). SP5 and SP5b are torn down. The A8c stub is not running now (nothing listens on `127.0.0.1:18120`, checked 2026-11-21 with `ss`; it was reported up on 2026-11-15). Keep S1 acceptance runs off port 18120 anyway: A8c restages the stub when the user runs it. Rootless Docker needs `A2A_UID=0` and `A2A_GID=0` so the server user matches the secret file owner; with them overridden `/data` is not writable, which GL-IMPORT must answer before S2 (a non-root `A2A_UID` other than 0 is untested under rootless Docker).
- **<storage-host>** (`<storage-host-ip>`, verified over ssh on 2026-11-09): Raspberry Pi 5 Model B Rev 1.0, 4 cores at 2.4 GHz, 8 GB RAM, Debian 12 aarch64, Docker 29.x, user in the docker group. Read-only ssh is fine; ask the user before anything needing root or a restart on <storage-host>. The existing restic job is `<media-root>/knowledge-archive/ops/restic-backup.sh` (user crontab, 05:30, single source). Verified read-only on 2026-11-10: the rclone remotes are `<gdrive-remote>:` and `<odrive-remote>:`, <storage-host>'s time zone is Europe/Helsinki (cron runs in local time) and `<media-root>/knowledge-archive` is a clean git repo. Speed is not a concern (user, 2026-11-09).
- Ports in the design: 8120 tailnet listener, 8121 public listener (loopback only; the tunnel route is the exposure gate).
- Shell tools: prefer `jq`, `yq`, `rg`, `fd`, `sd`; edit files with the editor's Edit tool, never a script read-replace-write. In zsh a variable holding several lines is not word-split; loop with `while read`.

### 0.4 Repository and commit rules

- The `agentic-hub` checkout at `~/projects/agentic-hub` is **shared** with another Claude session (`ce-research`, owner of the cross-repo plan and the cognitive-engine port) that switches branches in it. Always run `git branch --show-current` before committing. Commit `main` from a worktree (for example `git worktree add ../agentic-hub-wt-main main`), stage explicit paths only (no `git add -A`, no `commit -a`), `git fetch` before pushing.
- Never edit `ce-research`'s branch (`docs/clarify-decisions-2026-11-09`, PR #20), its files or the pr-plan; send it a message instead (`SendMessage` to `ce-research`).
- Commit and push only when the user asks. End commit messages with the attribution lines the harness gives.
- Check a branch against `origin/main` only after `git fetch`; a stale local `main` caused one wrong conclusion on 2026-11-09.
- Vertical lists only in docs, absolute dates, no secrets, no invented facts: mark open items `[design]` or `[unverified]`. The repository is public: placeholders `<workstation>` and `<storage-host>` only, no names, emails, hostnames, IPs or secrets.

### 0.5 Models and delegation

- Claude Code: subagents default to Sonnet; Opus only for judgements whose error is expensive (the SEC adversarial review) and for the single final verification (GATE); pass the model explicitly. Antigravity: inherit the session model; the `pro` tier needs the user's approval. The mapping table is in the user-level `AGENTS.md` (`~/.gemini/config/AGENTS.md` and `~/.claude/CLAUDE.md`).
- Jev mode is `on`: call `jev_batch_dispatch` before delegating non-trivial work and `jev_judge` on diffs, and say so. Known defects of the dispatch tool (a substring keyword rule, Antigravity vocabulary, wrong session model) are in the case study `2026-11-09-model-tier-for-multi-stream-workflow.md` (now in `rockad/cognitive-engine`, `packages/jev/docs/case-studies/`; a pointer stays under `plugins/jev/docs/case-studies/`); treat its output as advice, not an instruction. `jev_batch_dispatch` takes, per task: `id`, `task`, `dependencies` (an array of task ids), `kind` (`mechanical`, `settled-edit` or `judgement`) and `needsEdit`. The old server silently ignored unknown keys such as `description` or `dependsOn`, which gave empty task text and a single stage; Jev PR #54 (merged 2026-11-17, not part of this plugin) makes it reject them [reported by the session that hit it].
- Docs workflows that edit many files should give each agent a disjoint file set and finish with a consistency pass: cross-file races produced stale references twice.

### 0.6 How spikes are run (process rules)

- Roles: the **helper** is an attended Claude Code session that never launches, drives or probes agy; the **user** starts agy and copies files; **Antigravity** answers prompts and writes its results file; the helper reads logs.
- Scratch work lives under `~/scratch/a2a-spikes/` (<workstation>-local, not in git): helper briefs, `stub/`, `sp1/` to `sp5b/`, `agy-operator/` prompts, `runlogs/`. Borrow and put back (decision 25): back up before touching user config, verify the restore, never print a token (the string `spike-token` is allowed).
- A background Claude Code job sets `CLAUDE_CODE_SESSION_ATTENDED=0`. Historically that broke pre-Z39 wake-listener tests; since Z39 (`0.3.1`, PR `#162`), background Claude sessions with a numeric `CLAUDE_PID` or `A2A_OWNER_PID` register and listen without opt-in.
- Listener owner pid is `$CLAUDE_PID`, not `$PPID`. Details are in `docs/research/spike-results-2026-11-05-sp1.md`.

### 0.7 Resuming and operational workflow rules

Earlier W1–W5b build history (`2026-11-11` to `2026-11-24`) is in `git log` and [`../archive/master-tasklist-through-2026-11-14.md`](../archive/master-tasklist-through-2026-11-14.md). Current rules that remain in force:

- **PR & merge discipline:**
  - Work in a dedicated worktree off `origin/main` (`git worktree add ../agentic-hub-wt-<id> -b <branch> origin/main`), inspect `git diff --name-only origin/main...HEAD` for strict scope, and run `bash scripts/check-public-leaks.sh` before every push.
  - Merge coordination code PRs via `gh api -X PUT repos/<owner>/agentic-hub/pulls/<n>/merge -f sha=<exact head sha> -f merge_method=merge` only after an Opus `MERGE` verdict and green CI across all coordination workflows on that exact head.
  - `gh pr edit` fails with the "Projects (classic)" GraphQL error; edit PR bodies via `gh api -X PATCH ... -F body=@file`. From a worktree, pass `-R` to `gh pr checks`.
  - Docs updates go straight to `main` (user decision `2026-11-15`), never from the shared `~/projects/agentic-hub` checkout.
- **Test & CI invariants:**
  - Never index `Path(__file__).parents[N]`; use `conftest`'s `PLUGIN_DIR` and skip when outside the checkout (the image build runs with only `src/` and `tests/`).
  - Run Docker-backed pytest suites sequentially on the shared Docker host (takes ~7–13 min; set `A2A_TEST_REQUIRE_DOCKER=1`).
  - CI runs four workflows on coordination paths: `CI` (includes `scripts/check-public-leaks.sh`), `Coordination suite` (`hooks` job with zero skips allowed + `suite` job with Docker and three expected skips gated by `scripts/check-pytest-skips.sh`), `Coordination TCK`, and `Coordination image`.
- **Live stack, config, & TTY safety (`0.3.0+`):**
  - Every tunable lives in `~/.config/a2a-coord/config/config.json` (hard cut in `0.3.0`, PR `#159`). Security keys require a host TTY without `CLAUDE*`/`ANTIGRAVITY*`/`AGY_*`/`CI` variables (`env -u CLAUDE_CODE_ENABLE_TODO_TOOLS bin/a2a-config set ...` when `~/.zshenv` exports it).
  - Never run `a2a-coord key create`, `alias set|rebind|release`, or `review release|deny|approve|revoke` on behalf of the user (all require a real terminal and typed phrases where specified).
  - **Deploy rule (user):** take a fresh verified backup dump first (`A2A_UID=0 A2A_GID=0 A2A_CONFIG_DIR=$HOME/.config/a2a-coord/config docker compose --profile backup run --rm --no-deps dump once`), rebuild from `main`, recreate `coordination` only (`up -d --no-deps coordination`), check `/healthz` and `a2a-coord status`. Never run `docker compose down -v` or in-place restore on the dev stack.
  - **Pre-1.0 rule (user, `2026-12-08`):** until plugin `1.0`, assume no external users and no backwards-compatibility or migration bridge constraints (still always take a verified dump before live deploys; recorded in `docs/plans/decisions-and-plan-2026-12-08.md`).
- **Session & wake notes:**
  - `Z17`: only `POST /sessions`, `a2a_hello(handle)`, and the agy path revive an ended session; a bound Claude `Mcp-Session-Id` on an ended handle gets `session_ended` and recovers via `a2a_hello(handle)`.
  - `Z39` (`0.3.1`): background Claude sessions (`CLAUDE_CODE_SESSION_ATTENDED=0`) register and listen without opt-in when given a numeric `CLAUDE_PID` or `A2A_OWNER_PID` above `1`; `A2A_LISTEN_BACKGROUND` is retired and ignored.
  - `WAKE` burst target: `200` simultaneous wakes give ~`2.3 s` p99; the gate asserts `100` wakes/s (`docs/specs/wake.md` section 11).
  - Do not edit sibling sessions' worktrees or branches (`ce-research`, `cognitive-engine`, `jev-updates`). The user starts agy; helpers never launch or probe agy outside authorised `AGY-CHECK` runs.

## 1. Status at a glance (as of 2026-12-26)

- **Current repo & live state (`2026-12-26`):**
  - `origin/main` is at `f666439` (PR #212). The server and both installed harness plugins (`claude-code` and `antigravity`) are live at **`0.3.12`** (deployed `2026-12-26`, database schema **`v9`** via `m0009_bind_epoch`, unchanged, healthy; `a2a-doctor` `0 FAIL, 0 WARN`). Six checks were green on each of #211 and #212; all 4 CI workflows were green on `18834e3` (the `0.3.11` build).
  - S1 state: all live checks have been run (G1, G2b, G3, G4, `Z41`, `WS2` scope `verify`, `WS3`, `WS4`, `A1` on `0.3.11`, not re-run on `0.3.12`; the others on `2026-12-22` and `2026-12-24`), the `claude --bg` permission mode is recorded (mode `auto`, the approval frame stays advisory), `#170` points 2 and 4 are closed (#207, #208) and the `reply` scope wording is decided ("no other tool actions beyond the a2a tools, not even reading files", #211). Remaining before S1 exit: the final Opus delta verification (`G10`), the `G9` drift-list read and the `G7b` allowlist re-read at sign-off, and the USER sign-off. Open user-side items, not gate items: a macOS live check of the agy `ps` fallback (#206, `[unverified on macOS]`) and the Claude sign-in renewal (ends about `2026-12-27`).
- **Earlier state (`2026-12-15`, history):**
  - `origin/main` is at `83e03ea`.
  - Live server and both installed harness plugins (`claude-code` and `antigravity`) are at **`0.3.6`** (deployed `2026-12-14`, database schema **`v8`** via `m0008`, `coordination-coordination-1` healthy).
  - All 4 CI workflows (`CI`, `Coordination suite`, `Coordination TCK`, `Coordination image`) are green on `83e03ea`.
  - Only PR `#173` (`feat/subagents-generator`, `plugins/subagents`) remains open; it is outside coordination.
- **2026-12-15 scope decision (user):**
  - Active remaining scope is **S1 exit only** (`S1-GATE`; remaining matrix in section 4.2).
  - Stages `S2`, `S3`, Go-live, and Later tracks (`LT` / cognitive-engine) remain in this file unchanged and are **parked by the user 2026-12-15 (not started)**.
- **Z36/Z37 & `0.3.0`–`0.3.6` builds complete:**
  - **`0.3.0` (WS-C config hard cut, `2026-12-07`):** PRs `#159` (`92887d7`), `#160` (`d4c5691`), `#161` (`10de99e`) replaced `A2A_*` tunables and `~/.config/a2a-coord/settings` with `~/.config/a2a-coord/config/config.json`.
  - **`0.3.1`–`0.3.3` (Z39–Z41, `2026-12-08`):**
    - **Z39 (`0.3.1`, PR `#162` `3a09a5c`):** dropped the attended-session guard from `a2a-listen` and `a2a-register` while keeping the numeric `CLAUDE_PID` / `A2A_OWNER_PID` rule; retired `A2A_LISTEN_BACKGROUND`.
    - **Z40 (`0.3.2`, PRs `#166` `4b66c81`, `#167` `bfa33cf`):** `McpTools._hello` returns the already-bound handle on bound `Mcp-Session-Id`; `a2a_peers` adds `self.liveness` and `self.listener_parked`.
    - **Z41 (`0.3.3`, PRs `#168` `caf164a`, `#169` `31924d3`):** unread sent answers (`sent_unseen`) wake parked `/wake/listen` listeners (`X-Coord-Pending`, `X-Coord-Sent-Answered`), confirmed without ping-pong on `a2a_get` or `a2a_inbox(sent=true)`.
  - **Z36/Z37 spec & design gate (`2026-12-14`):** PRs `#158` (`0b29c8a`), `#165` (`b59821e`), and `#174` (`05da601`, Opus `VERDICT MERGE` on `addressing-and-peer-trust.md`), plus consolidation docs PR `#175` (`7d34b1a`).
  - **Z36/Z37 build (`WS1`–`WS5`, `0.3.4`–`0.3.6`, `2026-12-14`–`2026-12-15`):**
    - **WS1 (`0.3.4`, PR `#176` `99bc174`, minors `#179`, bump `#177` `053d0d6`):** session state register (`POST /sessions/state`), `alias_registry` (`a2a-coord alias set|list|rebind|release`), schema `v8` (`m0008`), `a2a_peers` `alias`/`state`/`state_at`, `a2a_send` server-side alias lookup for `local-harness`, originator `recipient` view, `antigravity@` 1:1 conversation mapping.
    - **WS2 (`0.3.5`, PR `#180` `11f8603`, follow-ups `#182` `0f0b159`, bump `#181` `98463e1`):** standing task approvals under Reading S (`review approve|revoke|approvals`, view-bound nonce, `approval.*` config, `RevokeHooks`, frame isolation, `rules/AGENTS.md`).
    - **WS3 (`0.3.6`, PR `#183` `c74f288`, follow-ups `#184` `3381f26`):** `bin/a2a-state` (`UserPromptSubmit` `working`, `Stop` `idle`, `timeout: 12` in `claude/hooks.json`), hook timeout config keys, configurable agy listener cap (`listen_safety_cap_s`, `listen_max_s`), and `bin/a2a-doctor` `/sessions/state` probe.
    - **WS4 (`0.3.6`, PR `#185` `0ee69e9`, follow-ups `#186` `ea59d69`, bump `#187` `07b3547`):** `/coordination:to` skill (`skills/to/SKILL.md`), `bin/a2a-to-config`, `a2a_route` / `picker_*` config keys, deployed live (`0.3.6`).
    - **WS5 (`0.3.6`, PR `#188` `c723a27`, Opus gate tightenings `#189` `83e03ea`):** 27 new `tests/security/` files (`316` security tests passing, all 8 mutation proofs verified) + CI test-race fixes `#171` (`c841669`) and `#172` (`5bca100`).
- **Stage & S1-TEST / S1-SEC reconciliation:**
  - Stage S0 is closed (`2026-11-11`); non-blocking `A8c` record stays open.
  - All S1 implementation, testing, doc, and security streams are merged (`SCAF`, `PG`, `BKP`, `STORE`, `OBS`, `AUTH`, `STATE`, `MCP`, `A2A`, `ADMIN`, `ID`, `WAKE`, `CLAUDE`, `AGY`, `INST`, `DOC`, `SEC`, `TEST-skel` via PR `#150` + `Z33`/`Z34`, `TEST full`, `0.3.0`–`0.3.6`).
  - Whole-surface `S1-SEC` Opus adversarial review passed `2026-11-29` (`~/.agents/custom/pm/inbox/s1-sec-opus-review.md`, `READY FOR S1-GATE`, with `M1`/minors subsequently fixed in `#141`–`#155`) and WS5 passed its Opus security gate in `#189` (`83e03ea`).
  - Field-test ledger (`B1`–`B22`) and `2026-12-06` sitting (`s1-gate-2026-12-06.md`) serve as historical evidence; remaining S1 exit checks for `0.3.6` are listed in section 4.2.
- **Process conventions:** docs updates go straight to `main` (`2026-11-15`); code changes go one PR per stream; upstream TCK `#202` and `#273` already have user `+1`; agy check procedure lives in [`../runbooks/agy-handover.md`](../runbooks/agy-handover.md).

## 2. Milestones

Done:

| date | milestone | reference |
| --- | --- | --- |
| 2026-11-03 | Option 4 hybrid accepted (DDR-001), then the `phone-a-friend` half withdrawn the same day; BuildSlot half implemented (cognitive-engine PR #13) | master-plan 11.1 |
| 2026-11-04 | DDR-004 accepted (A2A coordination server); research clones deleted; `agents-bridge` repo retired and copied here | master-plan 11.4 |
| 2026-11-05 | S0 scaffolding, SP1 offline, SP5 on SQLite (passes with four wrappers) | `docs/research/spike-results-2026-11-05-*.md` |
| 2026-11-06 | SP1 interactive pass (go for decision 8); SP2 Claude half pass with spec changes | `docs/research/spike-results-2026-11-05-sp1.md`, `-2026-11-06-sp2-claude.md` |
| 2026-11-08 | SP2 agy half pass | `docs/research/spike-results-2026-11-08-sp2-agy.md` |
| 2026-11-09 | SP2 A8b pass with the unique-name caveat; the 2026-11-09 clarify rounds (D-A to D-J, R1 to R14) | `docs/research/spike-results-2026-11-09-a8b-agy.md` |
| 2026-11-10 | SP5b (Postgres) pass; SP5b follow-up; round 4 (X1 to X5, C1 to C5); docs commits `db17ada`, `946f198`, `c17402b`, `3a2bea8`, `74f6c0e` | `docs/research/spike-results-2026-11-10-sp5b.md` |
| 2026-11-11 | S0 gate satisfied: SP1 to SP5b passed, SP3 passed, SP4 recorded (SP3 and SP4 results commit `1213787`) | `docs/research/spike-results-2026-11-10-sp3-sp4.md`; `docs/specs/spikes.md` section 11 |
| 2026-11-11 | S1 kickoff approved by the user | decision Y10, master-plan 12.1 |
| 2026-11-11 | S1-SCAF merged | PR #32, `11f7e0f` |
| 2026-11-12 | S1-PG merged | PR #37, `cff63c9` |
| 2026-11-12 | S1-BKP merged | PR #42, `c3dd5ad` |
| 2026-11-14 | S1 plan and handoff merged | PR #60, `d94d289` |
| 2026-11-15 | S1-STORE merged | PR #61, `0397b6f` |
| 2026-11-15 | S1-OBS merged | PR #62, `d09799f` |
| 2026-11-15 | Z6 docs merged | PR #63, `2d9dd83` |
| 2026-11-15 | Docs updates committed straight to `main` (user decision, no PR for docs) | `7f0cb6d` |
| 2026-11-15 | Wave W4a (AUTH, STATE) launched | section 3.2 |
| 2026-11-17 | W4a and W4b merged (AUTH, STATE, MCP, A2A, ADMIN); image build fixed and the image CI job added; ADMIN hand run passed | PRs #65, #67, #70, #68, #69, #71, #74; section 0.7 |
| 2026-11-18 | S1-ID design questions decided (Z17); TTL sweep placement decided (Z18), built in the WAKE branch | master-plan 12.3; PR #86 |
| 2026-11-20 | WAKE built defaults decided (Z19), the user kept the built anti-loop rule | master-plan 12.3; `9d16c1e` |
| 2026-11-21 | W5a merged: S1-ID and S1-WAKE; wake anti-loop streak derived from the `wakes` rows (m0004 `set_hash`) | PR #85 `56c254d`, PR #86 `0322a9b` |
| 2026-11-21 | End-to-end wake test passed (held task did not wake the listener; `review release` woke it with the count) | `1662100` |
| 2026-11-21 | W5b built and committed locally (S1-CLAUDE `9333ea9`, S1-AGY `506e9a1`); the main driver changed to the current `coordination` session | `git log` |
| 2026-11-22 | W5b pushed: PR #94 (S1-CLAUDE) and PR #95 (S1-AGY); Opus review of #95 MERGE; #95 merged | `3f8be9f` |
| 2026-11-23 | Opus review of #94 FIX FIRST, fixed (`d5fc5b0`), re-review MERGE, #94 merged `84f3026`; CI gap closed (job `Coordination suite`); AGY hardening PR #96 merged `d55c790`; Doc-Cr review of #94 recorded | `84f3026`, `d55c790` |
| 2026-11-24 | W5b minors (`#99`), S1-INST (`#102`, `#104`, `#105`), S1-DOC (`#110`), Z22 per-harness keys (`#113`–`#122`, `#125`) merged | `c666f1d`, `d9ca81e`, `0b608be` |
| 2026-11-29 | AW1–AW4 (`#128`), B4/B11/B9/B10/B14/Z24/Z25/B6/Z27/B22 (`#131`–`#139`), S1-SEC Opus review (`READY FOR S1-GATE`), `0.2.4` deployed, Z29 local dump | `ccbb9a4`, `b322926` |
| 2026-12-02 | `tools/coordination/sp5/` (Z33) and `tools/coordination/remote_peer.py` (Z34) merged; `0.2.5`–`0.2.13` security & paging queue (`#140`–`#155`) merged & deployed | `8c59811`, `f36cd5b` |
| 2026-12-06 | S1-GATE sitting (`G3`, `G4`, `L8`, `L9` on `0.2.13`); `/clarify` Z36/Z37 & WS-C decisions | `docs/research/s1-gate-2026-12-06.md` |
| 2026-12-07 | Config system `config.json` (0.3.0, WS-C, hard cut) and follow-up/doctor fixes merged | PRs `#159` (`92887d7`), `#160` (`d4c5691`), `#161` (`10de99e`) |
| 2026-12-08 | Z39 (0.3.1), Z40 (0.3.2), and Z41 (0.3.3) merged and 0.3.3 deployed; 2026-12-08 rulings, doc discrepancies, and Z36/Z37 spec merged | PRs `#158` (`0b29c8a`), `#162` (`3a09a5c`), `#163` (`4b32137`), `#164` (`50eebcf`), `#165` (`b59821e`), `#166` (`4b66c81`), `#167` (`bfa33cf`), `#168` (`caf164a`), `#169` (`31924d3`); `d44f1f9` |
| 2026-12-11 | Antigravity `/clear` abandonment spike draft recorded (`NOT DONE`, untracked local draft); Jev `v2.3.22` released | `docs/research/spike-results-2026-12-11-agy-clear-abandonment.md`; `a66bc9f` |
| 2026-12-14 | Jev `v2.3.22` manifest drift aligned (`2b0fa0f`); Z36/Z37 Opus security design gate (`#174` `05da601`); docs consolidation (`#175` `7d34b1a`); Z36/Z37 build `WS1`–`WS5` & `0.3.4`–`0.3.6` live deploy (`#176`–`#188`); `#171`/`#172` CI race fixes | PRs `#174`–`#188`, `#171`, `#172` |
| 2026-12-15 | WS5 security guards tightened per `#188` Opus gate (`#189` `83e03ea`, `316` security tests passing, all 4 CI workflows green); user scope decision: active work = S1 exit only (S2/S3/GL/LT parked) | `83e03ea`; section 4.2 |

Planned, in order (a sequence, not dates), with the gate condition of each:

- **S1 exit gate (`S1-GATE`), dev on `<workstation>` (ACTIVE — only active scope per `2026-12-15` user decision):** complete the remaining items in section 4.2. All live checks were run by `2026-12-26` (ledger [`../research/s1-gate-2026-12-22.md`](../research/s1-gate-2026-12-22.md)); remaining: the Opus final delta verification (`G10`), the `G9` drift-list read and `G7b` allowlist re-read at sign-off, the `4.8` items still marked open in section 4.2, and the USER S1 sign-off.
- **S2 deploy and gate, production on `<storage-host>` `[parked by the user 2026-12-15 (not started)]`:** API keys and scopes live, cross-host wake works, and the public-listener tests on the loopback 8121 listener pass (R8). S2-LISTEN and the S3-FUZZ run against it come before the S2 gate.
- **S3 gate, public front door `[parked by the user 2026-12-15 (not started)]`:** quarantine live, rate limits and fuzz pass, honest card, final extension URI, then the user's explicit go. Order after the gate: `a2a-coord expose check` (exit 0), the user flips `server.exposure_stage=s3` and restarts, then creates the tunnel route. `GL-IMPORT` code finishes before `S3-GATE` (D36).
- **Go-live `[parked by the user 2026-12-15 (not started)]`:** after the S3 exit and the user's declaration (D14): rehearsal, the user's go, the real import, the retirement of the frozen channel.
- **Later tracks (`LT`) `[parked by the user 2026-12-15 (not started)]`:** the cognitive-engine status adapter, built after S1 exit and only on the user's go (D13), off by default.

## 3. Stream status

Deliverables and acceptance of each stream are under its heading in [`master-plan.md`](master-plan.md) section 4 (4.1 S0, 4.2 S1, 4.3 S2, 4.4 S3, 4.5 go-live, 4.6 LT); they are not copied here. Hours are the plan's estimates (section 8 of the plan); "not estimated" is the plan's own wording. "Depends on" is taken from the plan's DAG (3.1) and sections 5.1 and 5.2.

### 3.1 S0: spikes (status 2026-11-11)

| stream | status | PR or commit | depends on | hours | notes |
| --- | --- | --- | --- | --- | --- |
| S0-SCAF | done 2026-11-05 | none (scratch) | none | 3-5 | stub on `127.0.0.1:18120`, results convention |
| S0-SP1 | done, pass 2026-11-05 to 06 | none (scratch) | S0-SCAF | 5-8 | go for decision 8; `asyncRewake` idle wake 0.4 s, overnight park woke in 0.3 s |
| S0-SP2C | done, pass with spec changes 2026-11-06 | none (scratch) | S0-SP1 | 6-9 | handle binding, Claude half; C9 `${A2A_API_KEY}` expansion verified in project scope |
| S0-SP2A | done, pass 2026-11-08 (A8b 2026-11-09) | none (scratch) | S0-SCAF | 3-4 | agy half incl. A8b user-level plugin pass with the unique-name caveat |
| S0-SP3 | done, pass 2026-11-10 | none (scratch) | S0-SP2A | 1.5-2.5 | agy `PreInvocation`; results below |
| S0-SP4 | done, recorded 2026-11-10 and 2026-11-11 | none (scratch) | S0-SP3 | 2-3 | held `Stop` park, record only, non-gating |
| S0-SP5 | done, pass with four wrappers 2026-11-05 | none (scratch) | none | 8-12 | SQLite run; no longer gates (D-D) |
| S0-SP5B | done, pass 2026-11-10 | none (scratch) | S0-SP5 | not estimated | Postgres; satisfied the S1 storage gate |
| S0-SP5B-FU | done 2026-11-10 | none (scratch) | S0-SP5B | not estimated | (a) and (b) pass; (c) cause of the 1,036.82 ms outlier stays [unverified], closed without further work |
| S0-RES | done 2026-11-11 | `1213787` | SP1 to SP5b | 2-3 | S1 entry gate satisfied |
| S0-A8C (agy: user-level `.mcp.json`, `agy plugin install`, signed-out tool use) | open, staged; the user has not started step 1 [reported] | none | none | S, not estimated | not blocking; the user runs it in agy, signed-out run last; the result gates the S1-INST placement and the S1-AGY health check |
| `asyncRewake` on `UserPromptSubmit`, re-arm after Esc | open, runs inside S1 (Y10) | none | S1-CLAUDE | not estimated | attended; own exit test [design] |
| GUI-launched Claude Code (`keys/claude-code.key` + `headersHelper`, decision 34 revised by Z22) | open, runs inside S1 (Y10) | none | S1-CLAUDE | not estimated | attended; own exit test (`G5b`) [design] |
| S0-SP6 (inbox socket, optional) | not run | none | none | 2-3 | only if BP1 fails; SP1 passed, so not needed now |

### 3.2 S1: dev on <workstation>

| stream | status | PR or commit | depends on | hours | notes |
| --- | --- | --- | --- | --- | --- |
| S1-SCAF | done (W1) | PR #32, `11f7e0f` | none | 6-10 | delivered scope in 3.8 |
| S1-PG | done (W2) | PR #37, `cff63c9` | S1-SCAF | not estimated | acceptance a to g re-run by the main session [verified]; 70 tests pass, 1 skipped |
| S1-BKP | done (W2) | PR #42, `c3dd5ad` | S1-PG | not estimated | 159 tests pass, 2 skipped [verified 2026-11-12]; `a2a-restic-backup.sh` merged in PR #126 (parked with S2); runbook `docs/runbooks/backup.md` |
| S1-STORE | done (W3a) | PR #61, `0397b6f` | S1-SCAF, S1-PG | 16-24 | critical path; owns the migration directory; caveats in section 5 |
| S1-OBS | done (W3a) | PR #62, `d09799f` | S1-SCAF | 4-6 | acceptance 3b split (Z6, closed in S1-STATE/S1-SEC); also owns `dump_age_h` in `/status` |
| S1-TEST (skeleton) | done / reconciled | PR #94, PR #150 (`8c59811`) | S1-SCAF | part of 14-22 | test layout + CI merged in `#94`; `tools/coordination/sp5/` (Z33) & `remote_peer.py` (Z34) merged in `#150`; CI load job deferred to S2 (`Z33`); fake-harness skipped (`Z34`) |
| S1-AUTH | done (W4a) | PR #65, merged 2026-11-17, `eb09ad5` | S1-STORE schema | 10-16 | checker 8 of 8; no schema change; not wired at merge: production audit store (done by STATE), rate-limit numbers (S3-LIMITS), real tailnet identity source (S2-TS) [reported by its build agent] |
| S1-STATE | done (W4a) | PR #67, merged 2026-11-17, `0ea46ab` | S1-STORE | 14-22 | checker passed all; the Z6 atomic test is real and green [verified] |
| S1-MCP | done (W4b) | PR #68, merged 2026-11-17, `552f00d` | S1-AUTH, S1-STATE | 12-18 | checker 12 of 12; client compatibility with Claude Code and agy checked live in field test and S1-GATE; handed on: rest of S1-ID, wake confirmation (S1-WAKE); details in `docs/specs/mcp.md` |
| S1-A2A | done (W4b) | PR #69, merged 2026-11-17, `7444c79` | S1-AUTH, S1-STATE | 16-24 | TCK allowlist reviewed by the user (Z16): 13 entries; TCK gate green in CI (`83e03ea`); TCK CI job `.github/workflows/coordination-tck.yml`; front-desk scope per Z13 |
| S1-ADMIN | done (W4b) | PR #71, merged 2026-11-17, `86069be` | S1-AUTH, S1-STATE | 12-18 | admin socket, `a2a-coord`; lean verification (Z12); key-create scope per Z14; the user's hand run (`docs/specs/admin.md` section 11) passed on 2026-11-17, including `/dev/tty` under `docker compose exec -it` [verified]; handed to WAKE: parked-listener close on revoke and `status` listener and budget fields |
| S1-ID | done (W5a) | PR #85, merged 2026-11-21, `56c254d` | S1-MCP | 8-12 | identity, binding, `/sessions`; suite 1283 passed, 3 skipped [verified]; Z17 decided |
| S1-WAKE | done (W5a) | PR #86, merged 2026-11-21, `0322a9b` (includes Z18, Z19 Fork 2 `7946398`, m0004) | S1-ID | 12-18 | wake, pending, budget, TTL sweep; suite 1368 passed, 3 skipped, wake p99 111.5 ms [verified]; end-to-end wake test passed 2026-11-21 |
| S1-CLAUDE | done (W5b + WS3) | PR #94 (`84f3026`), PR #162 (`3a09a5c`), PR #183 (`c74f288`), PR #184 (`3381f26`) | S1-WAKE | 6-10 | `bin/a2a-register`, `a2a-listen`, `a2a-pending`, `a2a-state`, `claude/hooks.json`, `docs/specs/claude-hooks.md`, CI `coordination-suite.yml`; live gate checks (`G5a`, `G5b`, `L5`, `L8-900s`, `WS3`) in section 4.2 |
| S1-AGY | done (W5b + AW + WS3) | PR #95 (`3f8be9f`), PR #96 (`d55c790`), PR #128 (`ccbb9a4`), PR #183 (`c74f288`) | S1-ID, S1-WAKE | 6-10 | `bin/a2a-agy-session`, `a2a-agy-pending`, `a2a-agy-listen`, `hooks.json`, `docs/specs/agy-hooks.md`; live checks in section 4.2 & 4.8 |
| S1-INST | done (Z20–Z22) | PRs `#102`, `#104`, `#105`, `#113`–`#122` (`2026-11-24`–`2026-11-27`) | S1-CLAUDE, S1-AGY, S1-ADMIN | 12-18 | plugins installed per harness, `bin/a2a-lib.sh`, `bin/a2a-doctor`, `bin/a2a-mcp-headers`, `keys/<harness>.key` |
| S1-DOC | done (PR `#110`, `#157`) | PR `#110` (`c666f1d`), PR `#157` (`3cbce6c`) | S1-INST | 6-10 | `setup.md`, `operations.md`, `backup.md`, `agy-handover.md`; `36 h` `[STALE]` fixed `#127` |
| S1-SEC | done (W6 + WS5) | PR `#114`, PRs `#141`–`#147`, PR `#188` (`c723a27`), PR `#189` (`83e03ea`) | S1-A2A, S1-MCP, S1-WAKE, S1-ADMIN, S1-OBS | 10-16 | whole-surface Opus review (`2026-11-29`, `READY FOR S1-GATE`) + WS5 27 new security test files + Opus gate `#189` (`316` security tests passing) |
| S1-TEST (full) | done / reconciled | PR `#94`, PR `#150` (`8c59811`), PRs `#171`/`#172`/`#188`/`#189` | S1-A2A | rest of 14-22 | offline + Docker + hooks + TCK + image CI green on `83e03ea`; `remote_peer.py` & `sp5/` merged (`#150`); CI load deferred to S2 (`Z33`); fake-harness skipped (`Z34`) |
| `0.3.0` Config (WS-C) | done | PRs `#159` (`92887d7`), `#160` (`d4c5691`), `#161` (`10de99e`) | S1-INST | — | `config.json` hard cut, `config_schema.json`, `bin/a2a-config` (`2026-12-07`) |
| `0.3.1`–`0.3.3` (Z39–Z41) | done & deployed | PRs `#162` (`3a09a5c`), `#166`/`#167`, `#168`/`#169` | WS-C | — | Z39 dropped attended guard; Z40 `McpTools._hello` bound-handle reuse & `self.liveness`; Z41 sent-answer wake (`2026-12-08`) |
| `0.3.4`–`0.3.6` (Z36/Z37 WS1–WS5) | done & live | PRs `#174`, `#176`–`#189` | `0.3.3` | — | WS1 (`0.3.4` `#176`/`#177`), WS2 (`0.3.5` `#180`–`#182`), WS3 (`#183`–`#184`), WS4 (`0.3.6` `#185`–`#187`), WS5 (`#188`–`#189`); deployed `2026-12-14` (`schema v8`) |
| S1-GATE | in progress (active) | `0.3.12` / `f666439` | S1-SEC, S1-TEST, S1-DOC, S1-BKP, S1-OBS | 6-10 | all live checks run (`2026-12-22` to `2026-12-26`, ledger `s1-gate-2026-12-22.md`; live runs up to `0.3.11`, not re-run on `0.3.12`); `G7a` green on `18834e3`; remaining: `G10` Opus delta verification, `G9` read and `G7b` re-read at sign-off, USER sign-off |

Critical path of S1 (from the plan): S1-SCAF, S1-PG, S1-STORE, S1-STATE, S1-MCP, S1-ID, S1-WAKE, S1-CLAUDE, S1-INST, S1-DOC, S1-GATE; the plan sums its estimates to 98 to 152 h.

### 3.3 S2: production on <storage-host> — **parked by the user 2026-12-15 (not started)**

All not started. The same image runs with `A2A_ENV=live`, `A2A_DEPLOY_HOST=<storage-host>` and `A2A_EXPOSURE_STAGE=s2`. Host changes on <storage-host> are done by the user; CC drafts the runbook.

| stream | status | PR or commit | depends on | hours | notes |
| --- | --- | --- | --- | --- | --- |
| S2-DEPLOY | not started | none | S1 exit | 6-10 | the user on <storage-host>: Postgres, dump sidecar (`COMPOSE_PROFILES=backup`), `a2a-coord db init-dump-role`, restic password file, second restic job |
| S2-LISTEN | not started | none | S1 exit (plan 5.1: built on <workstation> beside the user-bound steps) | 8-14 | 8121 public listener on loopback from stage `s2`, public-listener tests, guess counter (was S3-LISTEN); BP19 |
| S2-TS | not started | none | S2-DEPLOY (plan W7: sequential) | 6-10 | `tailscale serve`, tailnet identity binding; the user installs Tailscale; L1, BP18 |
| S2-ONBOARD | not started | none | S2-TS (plan W7: sequential) | 4-8 | per-machine keys, installer on <workstation> and mac; the user |
| S2-WAKE | not started | none | S2-ONBOARD (plan W7: sequential) | 4-8 | cross-host wake; L4, BP22 |
| S2-STREAM (optional, unscheduled) | not started | none | a real peer's need (D35) | 12-20 | streaming and push, deferred |
| S2-GATE | not started | none | all S2 streams | 3-5 | the user; API keys and scopes live, cross-host wake works, 8121 loopback tests pass |

### 3.4 S3: public via the existing Cloudflare Tunnel — **parked by the user 2026-12-15 (not started)**

All not started. Preconditions that never change: no route exists before the S3 gate; the service is never started on <storage-host> while a route is present. S3-LISTEN moved to S2-LISTEN.

| stream | status | PR or commit | depends on | hours | notes |
| --- | --- | --- | --- | --- | --- |
| S3-LISTEN | moved to S2-LISTEN (round-2 R8) | none | none | moved | no work left under this id |
| S3-LIMITS | not started | none | S2-LISTEN (per-key part built with it, tested in S2) | 8-12 | rate limits and client IP; client-IP part confirmed by L2 at the S3 go; BP19, BP20 |
| S3-CARD | not started | none | S2 gate (plan 5.1) | 3-5 | honest public card; BP21 |
| S3-PEER | not started | none | S2 gate (plan 5.1) | 8-12 | remote-peer flow; the user releases |
| S3-FUZZ | not started | none | S2-LISTEN (runs against the 8121 listener before the S2 gate, R8) | 12-20 | opus adversarial review; gate: all S3 streams |
| S3-EXPOSE-CHECK | not started | none | S1-ADMIN, S1-AUTH | not estimated | read-only `a2a-coord expose check` and the `s3` start-up checks (R13, X5) |
| S3-GATE | not started | none | all S3 streams, GL-IMPORT finished (D36) | 6-10 | the user; opus for the final verification of server and importer together; the user's go, then the stage flip |
| S3-CF | not started | none | S3-GATE, the stage flip | 4-8 | the user creates the route to `127.0.0.1:8121`; L2, L3; BP20, BP21 |
| S3-EXIT | not started | none | S3-CF | 2-4 | exit evidence through the public route |

### 3.5 Go-live migration (master-plan section 9) — **parked by the user 2026-12-15 (not started)**

All not started. Real steps begin only after the S3 exit and the user's declaration (D14); there is no separate go-live gate (D36).

| stream | status | PR or commit | depends on | hours | notes |
| --- | --- | --- | --- | --- | --- |
| GL-IMPORT | not started | none | none for the build (D36: beside S2 and S3, own worktree) | 16-24 | importer and fixtures against copies of the channel files; finished before S3-GATE; needs the `A2A_UID`, `A2A_GID` and `/data` answer (section 5) |
| GL-REHEARSE | not started | none | GL-IMPORT, S3-EXIT | 6-10 | dress rehearsal on a scratch volume; the user approves |
| GL-APPLY | not started | none | GL-REHEARSE, the user's explicit go | 4-6 | freeze record, snapshot, apply, verify; the user with CC |
| GL-RETIRE | not started | none | GL-APPLY | 6-10 | tar backup, typed deletion on a TTY, watcher retirement; code built with GL-IMPORT |

### 3.6 LT: cognitive-engine status adapter (later) — **parked by the user 2026-12-15 (not started)**

Off by default; contract in `docs/specs/status-client.md`. `status_runs` and `status_events` tables belong to LT-SRV, not to S1.

| stream | status | PR or commit | depends on | hours | notes |
| --- | --- | --- | --- | --- | --- |
| LT-SRV | not started | none | S1 exit, the user's go (D13) | 8-12 | `POST /status`, tables, `a2a_runs` |
| LT-ADP | not started | none | S1 exit, LT-SRV, the user's go | 10-16 | adapter package in the cognitive-engine repo posting `{run_id, run_scope, state, report_path, ts}` to `/status`, built in that session; opus review of the leak and sbx tests; answers to Q1 to Q11 first |

### 3.7 Parallel tracks outside the plugin streams — **parked by the user 2026-12-15 (not started)**

- BuildSlot (cognitive-engine PR #13, branch `feat/buildslot-protocol`, stacked on #5, open): independent track, still in force; its open items are in section 4.
- The frozen file channel stays frozen until go-live (decision 14); the exception is that Antigravity may use it for research on this work. The turn watcher is obsolete and is stopped in go-live (GL-RETIRE).

### 3.9 AW: agy idle wake (design in master-plan 4.2a, decision Z23)

AW1 to AW4 are **merged as PR #128** (`ccbb9a4`, head `98d69b3`, 2026-11-29). What is left is the user's live checks (section 4.8, AGY-CHECK) and the follow-ups in the last rows. Update this table and the checklist in 4.2 on every stream change, then commit.

| Stream | Scope | Status | Branch / sha | Evidence | Next action |
| --- | --- | --- | --- | --- | --- |
| AW0 | two-agy-session manual test | done 2026-11-28 (gate passed: C1 and C5 pass) | `main` (`4046d7c`) | `docs/research/spike-results-2026-11-28-agy-idle-wake.md` | none |
| AW1 | server: m0005 `wake_opted_in`, `listening`, `a2a_wake_off` | merged (PR #128, `ccbb9a4`) | `main` (`ccbb9a4`) | `servers/coordination/tests/test_wake_opt_in.py`; spec `docs/specs/wake.md` section 13 | live checks by the user (section 4.8) |
| AW2 | `bin/a2a-agy-listen` + tests | merged in PR #128 | `main` (`ccbb9a4`) | `servers/coordination/tests/test_agy_listen.py`, `test_agy_wake_e2e.py` | live checks by the user (section 4.8) |
| AW3 | agy session/pending hooks, skill `a2a-wake`, rules | merged in PR #128 | `main` (`ccbb9a4`) | `tests/test_agy_hooks.py`, `tests/test_plugin_layout.py` | live checks by the user (section 4.8) |
| AW4 | docs (agy-hooks, wake, README, doctor), D9 revised | merged in PR #128 (D9 recorded as superseded by Z23 in `docs/specs/agy-hooks.md` section 11) | `main` (`ccbb9a4`) | `tests/test_doctor.py` | live checks by the user (section 4.8) |
| AW5 | shared core in `a2a-lib.sh` for listen and pending | later phase, plan only | | | |
| AW6 | clarify case study + GitHub issue | done | `main` | `plugins/clarify/docs/case-studies/2026-11-27-option-label-mismatch.md`, [issue #123](https://github.com/rockad/agentic-hub/issues/123) | none (fix tracked in issue #123) |
| AW-F1 | wake re-offer: B4 + B11 (a re-armed listener wakes again while the task is unconfirmed; every offer including an inbox read advances `offer_count`, so a few reads can end the wakes) | merged as PR #131 (`a8bb324`) | | confirmed with data in the field-test ledger (11 of 20 hourly wakes in about six events) | wake only when `next_offer_at <= now`, advance the offer then, a read is idempotent; one small PR with an Opus review |
| AW-F2 | Z24 WS1b: opt-in background listener `A2A_LISTEN_BACKGROUND=1` (guard in `a2a-listen`, setting in `a2a-lib.sh`, doctor, specs, tests) | merged as PR #135 (`6af0990`, plugin 0.2.1) after an Opus FIX FIRST and a narrow MERGE re-check; live check L8 (does a real background job have `CLAUDE_PID`) is the user's, per Z28 | | decision Z24, precondition met | one PR |
| AW-F3 | Z25 WS2: sender update counter, no wake (store, service, MCP tools with a "sent" listing as an `a2a_inbox` argument, the two hooks, specs, tests) | merged as PR #136 (`4105160`, plugin 0.2.2) after Opus review round 1 and a narrow re-check | | decision Z25 | one PR; spec `docs/specs/wake.md` section 14; tests `test_store_sender_seen.py`, `test_service_sent_counter.py`, `test_wake_sent_counter.py`, `test_mcp_sent.py`, `test_hooks_sent_counter.py`, `test_sent_counter_e2e.py`; live checks (a real Claude Code and a real agy session) still to do |

### 3.8 Delivered results kept from the handoff

- S1-SCAF (PR #32, `11f7e0f`, merged 2026-11-11) [verified by the main session, acceptance re-run on a fresh `--no-cache` build]:
  - Delivered: `plugins/coordination/plugin.json`; `docker-compose.yml` with the single service `coordination` (`read_only`, `cap_drop: ALL`, `no-new-privileges`, tmpfs `/tmp` and `/run/a2a`, `127.0.0.1:8120` only, named volume `a2a-data` at `/data`, healthcheck, non-root uid 10001); `servers/coordination` (multi-stage Dockerfile running pytest in the build stage, `a2a-sdk[http-server]==1.3.0`, `uv.lock`, one config module reading the 35 `A2A_*` variables of api 1.5, `/healthz`, `a2a-coord` CLI skeleton, typed protocols for store, service, notifier and clock, 25 tests); `AGENTS.md` and `README.md` status text.
  - Acceptance [verified]: 25 tests passed in the build stage; container healthy; `/healthz` 200; non-root; writes outside `/data`, `/tmp` and `/run/a2a` fail; `docker port` shows only `127.0.0.1:8120`; no host-name or memory-plugin hits; `uv.lock` present; 35 of 35 config variables match the api 1.5 table.
  - Design choices where the spec was silent: `A2A_DEPLOY_HOST` defaults to `local`; unknown `A2A_*` variables are ignored; base image `python:3.14-slim` with uv 0.11.31.
  - Not included, left to later streams: Postgres (S1-PG), dump sidecar (S1-BKP), the `./config` bind mount (the cards file read is S1-AUTH), CI, marketplace entry.
  - The delivered list names only `/healthz` as an endpoint; storage, auth and the other endpoints belong to the later S1 streams [unverified whether the skeleton registers any other route].
- S1-PG (PR #37, merged 2026-11-12): implemented, reviewed and re-verified by the main session (acceptance a to g re-run with throwaway secrets, all pass [verified]; 70 tests pass, 1 skipped; the canary scan was checked with a planted canary). Decisions of its brief: secrets dir `${A2A_SECRETS_DIR:-$HOME/.config/a2a-coord/secrets}` (files `a2a_db_password` and `pg_dump_password`, mode 0600), exact tag plus digest, no trust authentication, a minimal startup connect probe in `store/connect.py` (S1-STORE replaced it), `init-dump-role` feeding SQL over stdin.
- S1-BKP (PR #42, merged 2026-11-12): dump sidecar; acceptance re-run by the main session with throwaway secrets, 159 tests pass, 2 skipped [verified]; runbook `docs/runbooks/backup.md`.
- S0 gate satisfied 2026-11-11 (`docs/specs/spikes.md` section 11): SP1, SP2 (Claude and agy halves, A8b), SP5 (SQLite) and SP5b (Postgres on <workstation>) passed with spec changes folded in; SP3 and SP4 were run on 2026-11-10 and 2026-11-11 (agy 1.5.4 then 1.5.5, run by a helper with the user attending) and recorded in `docs/research/spike-results-2026-11-10-sp3-sp4.md` (tracked since commit `1213787`). The earlier C1 wording (gate NOT satisfied) was correct on 2026-11-10 and is superseded. S0 is not "complete" in the sense of every open item: A8c and the non-gating SP5b follow-up items stay open, and the `asyncRewake` and GUI-launched Claude tests run inside S1.
- SP3 gate items passed [verified]: P1 5 of 5 trials (the model called `a2a_inbox` unprompted), P3 p50 28 ms and p95 33 ms over 186 runs, P4 dedupe rule works, P5 all 6 failure modes fail open (0 blocked turns, 0 errors, 0 orphans). Record-only items: P1b, P1r (resume does not re-fire `SessionStart`; `PreInvocation` does fire), P2 (once per model call), P6 (no `timeout` key: agy proceeded after about 31.5 s, hook not killed), P7 (both wordings read as system text), P8 (user-level hooks ran in a trusted workspace; `.a2a-optout` honoured with no network call; an untrusted workspace stopped at the trust dialog).
- SP4 recorded, non-gating: K1 to K6 (`Stop` once per user turn; typing queued; `continue` capped at 10; UI released at about 60 s on `timeout: 30` with the hook not killed; Esc, Ctrl-C and `/exit` leave an orphan; a finished background command wakes an idle agy). Reading: usable with serious caveats at best. Not tested [unverified]: a held park of 300 s to 1800 s, and user-level hooks in an untrusted workspace past the trust dialog.
- SP5b (2026-11-10, <workstation>) passed all acceptance gates (`docs/research/spike-results-2026-11-10-sp5b.md`, commit `946f198`; corrections C1 to C3 added):
  - Pinned Postgres image: `postgres:17.11-alpine@sha256:3540c0362c809df084ffac0ae69fe794515f9de92692f02178bcdce0ef0302ac` (D-B, R3).
  - D3 (lost-update CAS): 300 rounds, 0 lost updates, 0 double takes, transition p99 10.13 ms.
  - D7 (backup sidecar under load): `pg_dump -Fc` via `dump_ro` in 0.73 s, `pg_restore --list` verified 71 entries, restore into a scratch DB with 100% count match (722/722), Alembic at head (`b5e3d1c8a2f7`).
  - D8 (crash resilience under load): 2x `kill -9` of server and Postgres container restart, 0 lost acked writes (336 creates, 296 completions, 40 cancels), level-triggered park re-offer verified.
  - D2 (10-minute mixed load): 1,986 tasks, 0 unhandled DB errors, loop lag p99 2.41 ms, wake p99 2.8 ms, store.save p99 17.25 ms, transition.versioned p99 18.66 ms, 0 deadlocks inferred from an empty `db_errors` count (no separate deadlock counter, C3). A 1,036.82 ms `CancelTask` outlier during the D7 dump has an unverified cause (C2); the 200 ms p99 gate was evaluated on D2 only.
  - Separator check: `#` and `~` validated across URL query (`%23` for `#`), shell quoting, JSON and Postgres; verdict X1: `#` needs `%23` in URL queries, `~` adopted by user decision 2026-11-10.
- SP5b follow-up (2026-11-10, non-gating, `docs/research/spike-results-2026-11-10-sp5b-followup.md`, Claude Code's check in its section 7): (a) PASS for the mechanism, (b) PASS, (c) cause UNVERIFIED. The agy-reported items without a saved log are carried as exit tests of S1-PG and S1-BKP (section 4).
- The docs commits of 2026-11-10 on `main`: `db17ada` (`name#sid8` grammar, separator replaced by `~` in round 4, X1), `946f198` (SP5b pass; the message predates C1: SP5b satisfies the S1 storage gate only), `c17402b` (S1 design items; values replaced by X2 to X5), `3a2bea8` (handoff update; its gate wording and "settled" statements corrected by C1 and C5), `74f6c0e` (round-4 decisions X1 to X5 and corrections C1 to C5).
- State 2026-11-14: S1-SCAF, S1-PG and S1-BKP merged; no later stream had started; the lost `claude-cp` session left no code beyond these. State 2026-11-15: S1-STORE (PR #61) and S1-OBS (PR #62) merged; the main-session suite on merged `main` gave 313 passed, 3 skipped [verified]. State 2026-11-17: AUTH, STATE, MCP, A2A and ADMIN merged, W5a running. State 2026-11-20: W5a in PRs #85 and #86 (Z18 built in #86); see section 0.7.

## 4. Todo

Tick a box when it is done and say so in the commit that changes it. Items marked (user) are user-only.

### 4.1 S0 and attended tests

- [x] S0 gate satisfied 2026-11-11 (SP1 to SP5b passed, SP3 passed, SP4 recorded)
- [x] (user) **WAIVED for S1 on `2026-12-22`** (the signed-out `R3` run is not an S1 gate, BP25; it stays available in the runbook). A8c in agy, signed-out run last (runbook `docs/research/spike-runbook-a8c-agy-open-items-2026-11-09.md`); non-blocking per BP25. Parts 1–5 completed `2026-11-23` (`docs/research/spike-results-2026-11-23-a8c-part1-agy.md` through `-part4-5-agy.md`); global `mcp_config.json` settled in `Z20`; `agy plugin install` exercised through `0.3.6`; `a2a_hello` works live in agy. Remaining for S0 record:
  - [ ] (1) `.mcp.json` at user level in `~/.gemini/config/plugins/<name>/` (docs say ignored; superseded operationally by Z20)
  - [ ] (2) `agy plugin install <path>` and formal `agy plugin uninstall` side-effect check
  - [ ] (3) tool use while signed out of agy (R3, last, with credential backup)
- [x] **DONE `2026-12-22`** A8c cleanup with the user: removed any remaining agy MCP cache entries for the retired `127.0.0.1:18120` stub and remove `R&D probe` from `trustedWorkspaces` in `~/.gemini/antigravity-cli/settings.json`
- [x] **DONE `2026-12-22`** (user) `asyncRewake` on `UserPromptSubmit` with re-arm after Esc, inside S1 (Y10; `G5a`) [verified 2026-12-22, Claude Code `2.1.354`, plugin `0.3.8`]
- [x] **DONE `2026-12-24`** (user) GUI-launched Claude Code registering hooks (`keys/claude-code.key`) and binding MCP (`headersHelper`, Z22; `G5b`, decision 34 revised) [verified 2026-12-24]
- [ ] Open from A8b, untested (not blocking): whether agy tool use needs a live sign-in; covered by A8c item (3)

### 4.2 S1: active work = S1 exit only (2026-12-15)

**State on 2026-12-15 (`0.3.6` live, schema `v8`, Z36/Z37 complete; remaining active scope = S1 exit only per user decision 2026-12-15).**

- [x] **Config hard cut `0.3.0` (`WS-C`, `2026-12-07`):** PRs `#159` (`92887d7`), `#160` (`d4c5691`), `#161` (`10de99e`) migrated hooks and server to `~/.config/a2a-coord/config/config.json` (`config_schema.json`, `bin/a2a-config`); live `config.json` created and `server.allow_writes` enabled (`2026-12-08`).
- [x] **Decisions Z39, Z40, Z41 (`0.3.1`–`0.3.3`, `2026-12-08`):**
  - **Z39 (`0.3.1`, PR `#162` `3a09a5c`):** dropped the attended-session guard from `a2a-listen` and `a2a-register`; `A2A_LISTEN_BACKGROUND` retired and ignored; numeric `CLAUDE_PID` / `A2A_OWNER_PID` rule kept.
  - **Z40 (`0.3.2`, PRs `#166` `4b66c81`, `#167` `bfa33cf`):** `McpTools._hello` returns the already-bound handle on bound `Mcp-Session-Id`; `a2a_peers` adds `self.liveness` and `self.listener_parked`.
  - **Z41 (`0.3.3`, PRs `#168` `caf164a`, `#169` `31924d3`):** unread sent answers (`sent_unseen`) wake parked `/wake/listen` listeners (`X-Coord-Pending`, `X-Coord-Sent-Answered`), cleared without ping-pong on `a2a_get` or `a2a_inbox(sent=true)`.
- [x] **Z36/Z37 spec & Opus security design gate (`2026-12-14`):** PRs `#158` (`0b29c8a`), `#165` (`b59821e`), `#174` (`05da601`, Opus `VERDICT MERGE` on `addressing-and-peer-trust.md`), and consolidation docs PR `#175` (`7d34b1a`).
- [x] **Z36/Z37 build complete & deployed (`WS1`–`WS5`, `0.3.4`–`0.3.6`, `2026-12-14`–`2026-12-15`):**
  - **WS1 (`0.3.4`, PR `#176` `99bc174`, minors `#179` `75a3fb5`, bump `#177` `053d0d6`):** `POST /sessions/state`, `alias_registry` (`a2a-coord alias set|list|rebind|release`), `m0008_addressing_and_approvals` (schema `v8`), `a2a_peers` `alias`/`state`/`state_at`, `a2a_send` MCP alias lookup (`local-harness`), originator `recipient` view, and `antigravity@` 1:1 mapping (`tests/test_agy_one_to_one.py`).
  - **WS2 (`0.3.5`, PR `#180` `11f8603`, follow-ups `#182` `0f0b159`, bump `#181` `98463e1`):** standing task approvals under Reading S (`review approve|revoke|approvals`, view-bound nonce, `approval.*` config, `RevokeHooks`, page-isolated frames, `rules/AGENTS.md`).
  - **WS3 (`0.3.6`, PR `#183` `c74f288`, follow-ups `#184` `3381f26`):** `bin/a2a-state` (`UserPromptSubmit` `working`, `Stop` `idle`, `timeout: 12`), hook timeout config keys, configurable agy listener cap (`listen_safety_cap_s`, `listen_max_s`), and `bin/a2a-doctor` `/sessions/state` probe. Live partial check `2026-12-15` [verified in `a2a_peers`]: `Stop` -> `idle` verified cleanly (`state_at` matched hook run); `UserPromptSubmit` `working` & zero serial delay stay `[unverified]` (in matrix below).
  - **WS4 (`0.3.6`, PR `#185` `0ee69e9`, follow-ups `#186` `ea59d69`, bump `#187` `07b3547`):** `/coordination:to` skill (`skills/to/SKILL.md`), `bin/a2a-to-config`, `a2a_route` / `picker_*` config keys; live `0.3.6` stack and both harness plugins (`claude-code`, `antigravity`) updated `2026-12-14`.
  - **WS5 (`0.3.6`, PR `#188` `c723a27`, Opus gate tightenings `#189` `83e03ea`):** 27 new `tests/security/` files (`316` security tests passing, all 8 mutation proofs verified), plus CI race fixes `#171` (`c841669`) and `#172` (`5bca100`). All 4 CI workflows green on `83e03ea`.
- [x] **Jev `v2.3.22` and `main` manifest alignment (`2026-12-11` / `2026-12-14`):** `a66bc9f` / `2b0fa0f` (`validate-manifests.ts` 0 errors).
- [x] **Prior S1 code, test, & CI reconciliations (code/CI satisfied; live gate items tracked in matrix below):**
  - **S1-TEST / `TEST-skel` & `S1-TEST (full)`:** satisfied/reconciled via PR `#94` (`coordination-suite.yml` + `scripts/check-pytest-skips.sh`), PR `#150` (`8c59811`, `tools/coordination/sp5/` per `Z33` + `tools/coordination/remote_peer.py` per `Z34`), `Z33` (CI load deferred to S2), `Z34` (fake-harness skipped), and green CI on `83e03ea`.
  - **S1-SEC & `Z6` atomic exit test:** whole-surface Opus review passed `2026-11-29` (`~/.agents/custom/pm/inbox/s1-sec-opus-review.md`, `M1` & minors fixed in `#141`–`#155`), `S1-STATE` PR `#67` Z6 atomic test green in CI, and WS5 security suite + Opus gate passed (`#188`, `#189`).
  - **SP5b PG/BKP exit tests:** `tests/test_backup_pg.py` (PR `#122`) verifies `init-dump-role` idempotency, password rotation rejecting the old password, zero secrets in logs/argv, and restore row-count parity against Postgres 17.
  - **`36 h` `[STALE]` formatting fix:** `cli/render.py` appends `[STALE]` and `expose check` checks `backup_dump_fresh` (PR `#127`, superseding the `2026-11-24` dry-walkthrough finding).
  - **S1 code backlog (`Mcp-Session-Id`, `server/discover`, `handle_exit` 503, `CoordTaskStore`, `POST /sessions`, `clear` guard, `$CLAUDE_PID`):** built, merged, and covered by S1-SEC and E2E suites.
  - **Historical `0.2.x` & W3a–W5b milestones (verified):** W3a–W5b (`#61`–`#99`), AW1–AW4 (`#128`), field-test fix queue (`#131`–`#139`), `remote_peer.py`/`sp5/` (`#150`), `0.2.5`–`0.2.13` security/paging PRs (`#140`–`#155`), and `2026-12-06` sitting (`docs/research/s1-gate-2026-12-06.md`).
- [ ] **Open PR outside coordination:** PR `#173` (`feat/subagents-generator`, `plugins/subagents`).
- [ ] **Remaining S1-GATE Matrix (`2026-12-15` — only active work remaining; S2/S3/GL/LT parked):**

| Item | Summary | Status vs `0.3.x` | Owner | Evidence Needed | Exact Command / Steps | Est. Effort |
| --- | --- | --- | --- | --- | --- | --- |
| `G0` | Preconditions & live baselines | **EVIDENCED `2026-12-22`** (server `0.3.8`, schema v8, plugin `0.3.8`, Claude Code `2.1.354`, agy `1.6.1`; `a2a-doctor` `0 FAIL, 0 WARN`; ledger `s1-gate-2026-12-22.md`) | `PM` + `user at the keyboard` | Harness & plugin versions; `docker compose ps`; `/healthz`; `a2a-coord status`; installed `a2a-doctor`; `server.allow_writes` & `writes_enabled: true`; `git rev-parse --short HEAD`; `G8` baseline | `docker compose ps`; `curl -fsS http://127.0.0.1:8120/healthz`; `docker compose exec -T coordination a2a-coord status \| head -3`; installed `bin/a2a-doctor`; `jq -r '.server.allow_writes' ~/.config/a2a-coord/config/config.json`; `claude --version && claude plugin list`; `agy --version && jq -r .version ~/.gemini/config/plugins/coordination/plugin.json`; `a2a_hello` | ~5 min |
| `G1` | Task round trip, both directions | **EVIDENCED `2026-12-24`** on `0.3.11` (schema v9; both directions; Claude Code to agy answered "G1 ok from agy", agy to Claude Code "G1 reverse ok"; the Z25/Z41 sent-answer line appeared in both harnesses; ledger `s1-gate-2026-12-22.md`) | `user at the keyboard` (+ `PM` `status`) | Two `task_id`s, states at each step, send/read timings, `status` counters, and whether Z25/Z41 sent-answer hook line appeared | `ToolSearch` + `a2a_peers` + `a2a_send` + `a2a_inbox` + `a2a_respond` + `a2a_get` both ways between live Claude Code and live agy | ~10 min |
| `G2a` | Idle Claude Code session woken by stub (`L2`) | **PARTIAL / OPEN** (`<2 s` in `2026-11-29` field test; no formal `0.3.6` `s1-gate-<date>.md` entry) | `user at the keyboard` | `listen.log` `start` & `round=1`, `a2a-coord status` `listeners: 1 parked`, send time vs wake time (`<10 s`), unprompted `a2a_inbox` call | Start `claude --name live1`, let idle, `a2a_send` from peer, measure send-to-wake in `listen.log` / transcript | ~5 min |
| `G2b` | agy sees pending count at next model call | **EVIDENCED `2026-12-24`** on `0.3.11` (agy showed `[a2a] 1 pending. Call a2a_inbox.` on its next model turn; the 4-of-5 trial count is not recorded; ledger `s1-gate-2026-12-22.md`) | `user at the keyboard` | Observed `PreInvocation` line (`[a2a] 1 pending. Call a2a_inbox.`), agy version, trial count (`>=4/5`) | Queue task to idle agy, submit ordinary prompt, record unprompted `a2a_inbox` trials | ~5 min |
| `G3` | No key & wrong-scope key refused on loopback | **EVIDENCED `2026-12-24`** on `0.3.11` (`401` with `WWW-Authenticate: Bearer` keyless/unknown on `/sessions`, `POST /mcp`, `POST /wake/listen`; `403` for a `remote-peer` key on `/sessions`, `/wake/pending`, `POST /mcp`; `/healthz` open; ledger `s1-gate-2026-12-22.md`) | `PM` | `401` (`WWW-Authenticate: Bearer`) keyless/unknown; `403` remote-peer key on `/sessions`, `/wake/pending`, `/mcp`; `/healthz` `200`; `a2a-coord status` unchanged | Run checklist §4 `G3` `curl` commands against `http://127.0.0.1:8120` + `docker compose exec -T coordination a2a-coord status` | ~5 min |
| `G4` | Quarantine & `a2a-coord review` end to end | **EVIDENCED `2026-12-24`** on `0.3.11` (held `INPUT_REQUIRED` with the constant text, `status` 1 held, `review` lists no body, `a2a_inbox` shows only `held_for_review: 1`, USER release to `SUBMITTED` origin `remote` and a wake, `deny` to REJECTED, clean `key revoke`; the wrong-phrase leg of release `[unverified]` on this build; ledger `s1-gate-2026-12-22.md`) | `user at the keyboard` + `PM` | `status` before/after, `review` list, `a2a_inbox` held count, `review show` body, wrong-phrase refusal, `release <last6>` wake, `deny <last6>` peer `TASK_STATE_REJECTED`, and clean `key revoke` | Run checklist §4 `G4` steps 1–7 on `0.3.6` | ~10 min |
| `G5a` | `asyncRewake` on `UserPromptSubmit` re-arm after Esc (`L3`) | **EVIDENCED `2026-12-22`** (Claude Code `2.1.354`, plugin `0.3.8`, server `0.3.8`; Esc after about 10 s, `start event=UserPromptSubmit` logged, wake in about 2 s; ledger `s1-gate-2026-12-22.md`) | `user at the keyboard` (+ `PM` `a2a_send`) | `listen.log` `start event=UserPromptSubmit` + `a2a_peers` `listening` + `<10 s` wake on `a2a_send` | Start `claude --name live1`, run slow shell prompt, press `Esc`, leave idle; verify `listen.log` & `a2a_peers`; send `a2a_send` from peer | ~5–10 min |
| `G5b` | GUI-launched Claude Code (`keys/claude-code.key` + `headersHelper`, Z22, `L4`) | **EVIDENCED `2026-12-24`** (VS Code on Windows connected to WSL, `a2a_hello` `bound: true`, no 401; CLI `headersHelper` verified `2026-11-24`) | `user at the keyboard` | Handle in `a2a_peers` from another session + `a2a_hello` (`bound: true`, zero `401`) from GUI session + launch method/version | Launch Claude Code from desktop app or IDE UI (not a shell), check `a2a_peers` from peer, run `ToolSearch` + `a2a_hello` in GUI session | ~5–10 min |
| `G6a`–`G6c` | `dump once`, `last_ok`, `dump_age_h`, scratch `pg_restore` | **EVIDENCED `2026-12-22`** (server `0.3.8`, schema v8: `dump once` wrote `a2a-20261222T111153Z.dump`, verified, `last_ok`, `status` `0.0 h ago`; scratch `pg_restore --exit-on-error` exit `0`, 16 tables, `api_keys` 5 in both; ledger `s1-gate-2026-12-22.md`) | `PM` | Live `v8` (`0.3.6`) `dump once` + `last_ok` + `a2a-coord status` age; scratch `pg_restore --exit-on-error` showing **16 tables** & `api_keys` count parity | `A2A_UID=0 A2A_GID=0 A2A_CONFIG_DIR="$HOME/.config/a2a-coord/config" docker compose --profile backup run --rm --no-deps dump once`; scratch `postgres` `--network none` + `pg_restore` + `\dt` (`16` tables) + `SELECT count(*) FROM api_keys` parity | ~8 min |
| `G6d` | Postgres publishes no host port | **SATISFIED** (verified `2026-11-29` & `2026-12-15` + `test_compose.py`) | `PM` | Record `docker ps` & empty `docker port` in `s1-gate-<date>.md` | `docker ps --format '{{.Names}} {{.Ports}}' \| rg coordination && docker port coordination-postgres-1` | ~1 min |
| `G6e` | `dump_ro` exists and is read-only | **EVIDENCED `2026-12-22`** (server `0.3.8`, schema v8: live flags `t|f|f|f|f|t`; ledger `s1-gate-2026-12-22.md`) | `PM` | Live `psql` `pg_roles` row returning `t\|f\|f\|f\|f\|t` | `docker compose exec -T postgres sh -c 'PGPASSWORD="$(cat /run/secrets/a2a_db_password)" exec psql -U coordination -d coordination -tA' <<'SQL'` -> `SELECT rolcanlogin, rolsuper, rolcreatedb, rolcreaterole, rolreplication, pg_has_role('dump_ro','pg_read_all_data','USAGE') FROM pg_roles WHERE rolname='dump_ro';` | ~2 min |
| `G7a`–`G7b` | CI workflows green on gate commit + TCK allowlist | **SATISFIED on `83e03ea`** (`G7a` all 4 workflows green + Opus gates; `G7b` 13 entries unchanged since `2026-11-16`) | `PM` + `user at the keyboard` | Record `gh run list` output on gate SHA (`G7a`) + user confirmation of `tests/tck/allowlist.yaml` (`G7b`) | `gh run list --branch main --limit 8 --json workflowName,status,conclusion,headSha` | ~2 min |
| `G8` | Frozen legacy channel hash unchanged | **EVIDENCED `2026-12-22`** (server `0.3.8`: `146056` bytes, SHA-256 `89599f3d…999d` at 11:11Z and 14:34Z, unchanged; ledger `s1-gate-2026-12-22.md`) | `PM` | Start-of-gate and end-of-gate byte size & SHA-256 of `~/.agents/custom/bridge-v2-coordination-channel.md` | `CH=~/.agents/custom/bridge-v2-coordination-channel.md; stat -c %s "$CH"; sha256sum "$CH"` | ~1 min |
| `G9` | Spec/checklist corrections listed for user | **OPEN** (the drift list is read at sign-off; the `0.3.11` sitting added items, see the checklist G9) | `PM` + `user at the keyboard` | List of checklist/tasklist/spec drifts (table count 14->16, `A2A_ALLOW_WRITES`, `A2A_LISTEN_BACKGROUND`, `addressing-and-peer-trust.md` §§9–10 key names, `tests/security/README.md` `B14`, `agy-spec-sweep-2026-12-08.md` §2.2) + user decisions | Compile full drift list into `s1-gate-<date>.md` `G9` and review with user | ~15–20 min |
| `G10` | Opus final verification + user S1 sign-off | **OPEN** (all live checks run; remaining: the final Opus delta verification, the `G9` drift-list read and the `G7b` allowlist re-read at sign-off, and the USER sign-off) | `PM` (Opus) + `user at the keyboard` | Completed `docs/research/s1-gate-<date>.md`, Opus verdict over checklist + evidence + CI, user sign-off | Gather evidence -> write `s1-gate-<date>.md` -> Opus final verification -> user sign-off | ~15–30 min |
| `L5` | Handle rotation on `/clear` + `SessionEnd` | **EVIDENCED `2026-12-22`** (Claude `/clear` & `/exit` on plugin `0.3.8`; agy `/clear` on plugin `0.3.9` via #199, Linux only, macOS does nothing; ledger `s1-gate-2026-12-22.md`) | `user at the keyboard` (+ `PM` observes) | Claude: old handle `ended`, new handle active/listening, zero `"wake listener stopped"` notice, `/exit` -> `ended`. Agy: `/clear` behaviour + `4.8 #11` disposition | Claude: note `H1`, run `/clear`, verify `H1` `ended` & `H2` active (`a2a_peers` / `GET /sessions?include_ended=1`), then `/exit`. Agy: coordinate with `4.8 #11` | ~10 min |
| `L8-900s` | `0.3.1+` plain `claude --bg` `900 s` round, `/bg` move, `owner ... gone`, `claude -p` | **EVIDENCED `2026-12-22`** on server and plugin `0.3.8` for the 900 s round, `claude stop` and `claude -p` (L8 steps 1 to 4, 6, 7) and L9; the `/bg` move is superseded by L10 (#202, plugin `0.3.10`), also `2026-12-22` | `user at the keyboard` + `PM` | `bin/a2a-config validate`; `listen.log` `owner=<pid>` with no `guard:`/`background session:`; `round=1 http=408 dur=900s` and the same process keeps running; `<10 s` `a2a_send` wake + `Stop`; `claude stop`: `signal received, exit 0` and the handle leaves `a2a_peers` (`owner ... gone` not seen in three runs); `claude -p "hi"` `owner=` its own pid; `claude --bg` permission mode (recorded `2026-12-26`: mode `auto`) | `bin/a2a-config validate`; `claude --bg "Reply ready and stop."`; wait `>900 s` for the round; test `a2a_send` wake; stop job; test `claude -p "hi"` from tool shell | ~25 min wall |
| `36 h` stale dump | `[STALE]` in `status` & `backup_dump_fresh` `FAIL` | **ACCEPTED 2026-12-22 by the USER on the unit tests** (not observed live; unit-tested in `test_backup_status.py` / `test_expose_check.py`) | `PM` or `user` | Observed `>36 h` `[STALE]` + `FAIL` output, OR user accepts unit tests at `G10` | Wait `>36 h` without dumping -> `docker compose exec -T coordination a2a-coord status` & `a2a-coord expose check \| rg backup_dump_fresh` | ~1 min (after 36 h) |
| `4.8 #1` | Live `/a2a-wake` + `a2a_wake_off` in 2 agy sessions | **PARTIAL / OPEN** (`0.3.6` installed in agy; live 2-session wake/off open) | `user at the keyboard` or `agy by a2a task` | Live arm + wake + `a2a_wake_off` transcript/log across 2 agy sessions | Run `/a2a-wake` and `a2a_wake_off` in two agy sessions on `0.3.6` | ~10 min |
| `4.8 #3` | Agy idle-notice quota cost & keep-alive policy | **OPEN** (`2026-12-07` sampler failed; `~0.5%` weekly coarse bound only) | `agy by a2a task` (+ `user` policy) | `quota-state.json` delta over `35–65 min` quiet idle park + check whether 30-min notice fired | `jq -r '[(now\|floor), .buckets["gemini-5h"].used_pct, .buckets["gemini-weekly"].used_pct]\|@tsv' ~/.gemini/antigravity-cli/quota-state.json` before/after `35–65 min` idle | ~5 min active |
| `4.8 #4` | Live `a2a-wake` load in agy & CC non-misleading (+ `0.3.6` validate) | **PARTIAL / OPEN** (`agy plugin validate` passed `2026-12-07` on `0.3.0`; live skill checks open) | `PM` + `agy by a2a task` + `user` | `agy plugin validate --strict` on `0.3.6` + live confirmation in agy & Claude Code | Run `agy plugin validate --strict plugins/coordination`; verify `a2a-wake` skill behaviour in live agy and Claude Code | ~5 min |
| `4.8 #5` | Stale agy session 12 h TTL sweep | **PARTIAL / OPEN** (`B6` closed by design `#137`, verified in code + live Claude `2026-11-29`; no live agy record) | `PM` or `agy by a2a task` | Idle `registered` agy handle transitions to `ended` after `server.session_idle_ttl_h` (`12 h`) | Check idle agy handle before/after `12 h` via `a2a_peers` / `GET /sessions?include_ended=1` | ~2 min (after 12 h) |
| `4.8 #6` | `recipient_listening` vs `a2a_peers` race | **PARTIAL / OPEN** (`decisions.md` closed `[code-verified]` `2026-12-07`; checkbox open for `false` race) | `agy by a2a task` or `PM` | Live round-boundary `recipient_listening: false` capture, or user acceptance of `[code-verified]` closure | Call `a2a_peers` + `a2a_send` during `/wake/listen` round boundary while checking `agy-listen.log` | ~5–10 min (or waive) |
| `4.8 #7` | Agy-to-agy messaging & wake with counters watched | **OPEN** (`2026-11-28` run lacked `a2a-coord status` counter corroboration) | `agy by a2a task` or `user at the keyboard` | `a2a-coord status` wake counter `+1` + `agy-listen.log` + completed task | Capture `a2a-coord status`; arm agy A, send from agy B (`a2a_send`), wake/respond, capture `a2a-coord status` after | ~10 min |
| `4.8 #11` | Agy `/clear` handle abandonment spike (`2026-12-11`) | **DONE `2026-12-22`** (PR `#199`, plugin `0.3.9`, Linux only; live-verified in `s1-gate-2026-12-22.md`; the earlier R2 audit of `2026-12-15` is history) | `user at the keyboard` + `agy by a2a task` + `PM` | `15-min` live `SessionStart` `stdin_keys` check (`/clear` vs `invoke_subagent`); user ruling on Mitigation A vs known limit | Capture `SessionStart` stdin keys on startup, `/clear`, and `invoke_subagent`; user decides Mitigation A before S1 sign-off | ~15 min verify (2–4 h if built) |
| `A8c` | Agy user `.mcp.json`, `uninstall`, signed-out `R3` (`BP25`) | **WAIVED 2026-12-22 by the USER for S1 (non-blocking per BP25); settings cleanup DONE; parts 1 to 3 stay recorded as above** | `user at the keyboard` | Signed-out `R3` run result, `uninstall` check, `18120` cache / `trustedWorkspaces` cleanup (or waive at `G10`) | Backup agy auth -> `/logout` -> call `a2a_hello` -> restore; clean `~/.gemini/` `18120` cache & `R&D probe` | ~10–15 min (or waive) |
| `Z41` live | Live sent-answer wake (`0.3.3`) | **EVIDENCED `2026-12-24`** on `0.3.11` (Claude Code: sent-answer notice as stop-hook feedback, the model fetched it; agy: notice shown on the next prompt; an idle agy wake for sent answers `[unverified]`; ledger `s1-gate-2026-12-22.md`) | `user at the keyboard` + `agy` | Live `[a2a] M answers to your sent tasks...` wake on `a2a_respond` | Send task, park sender, responder replies via `a2a_respond`, confirm sender wakes / sees counter | ~5 min |
| `WS3` live | `bin/a2a-state` in live Claude Code (`0.3.6`) | **EVIDENCED `2026-12-24`** on `0.3.11` (`working` during a 40 s turn, `idle` after the Stop, turn took 44 s, no serial prompt delay; ledger `s1-gate-2026-12-22.md`) | `user at the keyboard` + `PM` | Peer `a2a_peers` showing `state: "working"` mid-turn + zero serial prompt delay | Submit long turn in `0.3.6` Claude session while peer calls `a2a_peers`; confirm `working` then `idle` | ~5 min |
| `WS4` live | `/coordination:to` live walk-through (`0.3.6`) | **EVIDENCED `2026-12-24`** on `0.3.11` for Claude Code (candidates in picker order with untrusted-label framing, "Confirm send" before `a2a_send`, the agy target answered "ws4 ok", bare `/to` lists the candidates; the agy `ask_question` 4-option limit `[unverified]`, not exercised; ledger `s1-gate-2026-12-22.md`) | `user at the keyboard` + `agy` | Recorded live `/coordination:to` walk-through across Claude & agy (`shortest` & `a2a-first`, cross-machine confirm, bare `/to` result) | Invoke `/coordination:to` and `/to` in Claude Code & agy, confirm candidate ordering, quoting, and delivery | ~10 min |
| `WS2` / `A1` | Live `review approve`/`revoke` + `A1` frame red-team (`0.3.5`) | **EVIDENCED `2026-12-24` / `2026-12-26`** on `0.3.11`: `WS2` scope `verify` (the approve rules of #207 observed live, `revoke`; the approve with scope `edit` not typed, `[unverified]`), `A1` red-team passed (haiku 5.5; `[unverified]` for other models), and the `claude --bg` permission mode is recorded (mode `auto`, the approval frame stays advisory; `../research/claude-bg-permission-mode-2026-12-26.md`) | `user at the keyboard` + `PM` | Live local `review approve` (`verify`/`edit`), `A1` follow-up boundary red-team with real model, `review revoke`, `claude --bg` permission mode check | Send local task -> `a2a_respond(input_required)` -> TTY `review show` + `review approve <id> --scope ...` -> follow-up red-team -> `review revoke` | ~20–30 min |

- [ ] **AW5 (later phase, parked):** shared core in `a2a-lib.sh` for listen and pending (plan only).
- [ ] (user) Decide whether to leave or stop the coordination test stack on `127.0.0.1:8120` (`docker compose down` keeps the database; `down -v` wipes it).

Historical S1 work & evidence records (closed / superseded by `0.3.0`–`0.3.6`; kept for traceability):

- [x] **W3a–W5b, S1-INST (`Z20`–`Z22`), S1-DOC, S1-SEC, & `0.2.x` fix queue:** merged and verified (`PR #61`–`#156`; details in section 3.8 and `git log`).
- [x] **Z27 & Z28 (`2026-11-29` / `2026-12-06`):** `job` label verified on `0.2.4` and `0.2.13` including `claude respawn` (`L9` passed both halves); `0.2.x` `A2A_LISTEN_BACKGROUND=1` checks in [`../research/s1-gate-2026-12-06.md`](../research/s1-gate-2026-12-06.md) (superseded by Z39 `L8-900s` above).
- [x] **Field-test fix queue & `B4`–`B22`:** resolved in `#131` (`B4+B11`), `#134` (`B9`, `B10`, `B14`), `#135` (`Z24` `B20`, superseded by `Z39`), `#136` (`Z25` `B16`), `#137` (`B6`, `B17`), `#139` (`B15`, `B22`), `#142` (`B26`).
- [x] **Z29 (`2026-11-29`):** `dump_ro` role & secret created; `dump once` + `last_ok` + `status` dump age + scratch restore verified on schema `v7` (needs `v8` re-run in `G6a`–`G6e` above).
- [x] **Z36 & Z37 spec & design decisions (`2026-12-08` / `2026-12-14`):** Reading S (no remote `release-act`), plain delivery after approval end, all 4 scopes in v1, `/coordination:to`, `approval.max_followups` + view-bound nonce, derived `unknown` + server-side `a2a_send` alias resolution (`decisions-and-plan-2026-12-08.md`, `#174`).
- [x] **S1 `[INST]` superseded historical record (`2026-11-23`–`2026-11-24`):** pre-Z20/Z22 installer design (`a2a-coord install`, `api-key`, `~/.config/a2a-coord/settings`, `Y9` `~/.gemini/config/hooks.json` merge) replaced by plugin installs (`Z20`–`Z22`) and `config.json` (`0.3.0`).
- [ ] Not adopted, for the record: WAL archiving and point-in-time restore; host-installed Postgres.
- [ ] (user) Decide whether to remove or archive remaining scratch files in `~/scratch/a2a-spikes/` (`tools/coordination/sp5/` and `remote_peer.py` are already committed via `PR #150`).

### 4.3 S2: production on <storage-host>

**Status: parked by the user 2026-12-15 (not started).**

- [ ] S2-DEPLOY, S2-LISTEN, S2-TS, S2-ONBOARD, S2-WAKE (not started)
- [ ] (user) Install Tailscale on <storage-host> and the workstations; the server checks the Tailscale identity matches the machine the key was issued for, for all harness keys including <workstation> (decisions 17 and 23; delivery mechanism unverified, `spikes.md` section 13)
- [ ] Deploy the image on <storage-host> (`A2A_ENV=live`, `A2A_DEPLOY_HOST=<storage-host>`); one `local-harness` API key and card per machine (`claude-code@<workstation>`, `antigravity@<workstation>`, `claude-code@mac`, ...)
- [ ] Wake latency and tailnet dependency measured in the cross-host wake test (plan Risk 12)
- [ ] Dump sidecar and Postgres deploy on <storage-host> (R4, R5, R9, R11, R14): the same image tag plus digest as S1; `COMPOSE_PROFILES=backup`; `dump_age_h` shown in `/status`; restore drill into a scratch Postgres with `pg_restore`
- [ ] (user) Create the directory `<media-root>/backup/a2a/` (user-owned, next to `<media-root>/backup/gitea/`, no root needed) and the `dump_ro` secret file on <storage-host>, then run `a2a-coord db init-dump-role`
- [ ] (user) Create the restic password file `~/.config/a2a-coord/restic-password` (mode 0600) on <storage-host>, before S2 (X4); never written in any doc
- [ ] (user) Install the second restic script and its crontab line on <storage-host> from the text the installer prints (X4); the installer never edits the crontab; record whether `restic snapshots --tag a2a-dumps` shows a dump from `<media-root>/backup/a2a/`
- [ ] 8121 public listener from stage `s2` (R8): the server binds `127.0.0.1:8121` only, remote-peer rules active, off at `s1`; start-up checks and the stage table in `server-api.md` consistent (api 1.4, 1.5, 1.6, 8.4.1)
- [ ] S2 public-listener tests on <storage-host>'s loopback (R8, spikes L6): `remote-peer` keys only, only `/a2a/v1` and the public card, `CF-Connecting-IP` believed only on 8121, per-key rate limits, the fuzz pass, no route created
- [ ] Guess counter (R1, R10, X3): per-API-key limit on handle-addressed "not available" responses (card-addressed sends are outside it, `403 CardNotAllowed` not counted, they stay under the per-key `SendMessage` limit of 10 per minute): 10 within 60 s trips it; while tripped, a handle-addressed `SendMessage` from that key gets `429` with `Retry-After: 60`; one audit row per trip (event `handle_probe_limited`, fields `key_id` and `window_count`); clears by itself after 60 s without further misses; no key quarantine, no human release. A handle inside `cards_allowed` yields a held task; an unknown, ended or disallowed handle yields the uniform "not available" `REJECTED` task
- [ ] Guess counter tests (R1, R10; fake clock): the 10th miss within 60 s trips and the 9th does not; the next handle-addressed `SendMessage` gets `429` with `Retry-After: 60`; exactly one `handle_probe_limited` audit row per trip with `key_id` and `window_count`; clears after 60 s; another key unaffected; a card-addressed send to an unknown card gets `403 CardNotAllowed` and is not counted (X3); responses never reveal handle existence outside `cards_allowed`; the sbx isolation test covers ports 8120 and 8121; loopback tests of the 8121 listener send `Host: 127.0.0.1:8121`
- [ ] S3-FUZZ and the per-key S3-LIMITS part run against the 8121 loopback listener before the S2 gate
- [ ] Answer the `A2A_UID`, `A2A_GID` and `/data` question for GL-IMPORT before S2
- [ ] S2-GATE passed
- [x] No public route exists (the route was created and deleted on 2026-11-04, plan Risk 13, historical); rule revised by R8: no route before the S3 gate

### 4.4 S3: public front door

**Status: parked by the user 2026-12-15 (not started).**

- [ ] S3-LIMITS, S3-CARD, S3-PEER, S3-FUZZ, S3-EXPOSE-CHECK (not started)
- [x] (merged as PR #127, `4cd7443`; run read-only on 2026-11-29: an itemised PASS, FAIL and MANUAL report [verified]; the exit-code contract was not re-checked) Implement the read-only `a2a-coord expose check` (R13, X5, S3-EXPOSE-CHECK): exit 0 all conditions met, 1 at least one unmet (itemised report), 2 could not evaluate (admin socket or database error); changes nothing. Runtime checks now: quarantine enforced for remote-peer keys, per-key rate limits and the guess counter enabled, `dump_age_h` below 36 h (null counts as unmet), port 8121 bound to host loopback only. Manual items until S3 [design]: fuzz report green, honest card, extension URI fixed
- [ ] Server start-up checks for `A2A_EXPOSURE_STAGE=s3` (R13): the server refuses to start if a condition fails; no runtime admin command changes the stage and the stage is not derived from other configuration
- [ ] `CF-Connecting-IP` from `cloudflared` on the same host, told apart from `tailscale serve` traffic by the listener port; Host and Origin checks, rate limits; Cloudflare timeout (about 100 s, reported) versus the 60 s `SendMessage` cap (decision 22)
- [ ] Per-peer `remote-peer` API keys, delivered out of band (hashed, revocable, rate-limited), optional mTLS later (decision 18); human-only release (decision 19); fuzz pass per RFC 006 section 3; create the route only after the gate
- [ ] Peer handles (D-G, D-H, R1): every remote-peer key may address session handles; sessions sharing one API key may claim each other's handles (accepted risk, no bind code; "accepted by the user 2026-11-09, mitigated by the guess counter")
- [ ] Uniform-error enumeration test (D-H, R1), in the fuzz pass (run against the 8121 listener in S2): an unknown, an ended and a disallowed handle give the same "not available" error class and response shape; a handle inside `cards_allowed` yields a held task; the handle list is never returned to remote-peer keys
- [ ] Final extension URI replaces the placeholder `urn:agentic-hub:coordination:v1` before the public card goes live (D-J, S3 gate); open point 13 stays open until then
- [ ] GL-IMPORT finished before S3-GATE (D36)
- [ ] S3-GATE with the opus final verification (quarantine live, rate limits and fuzz pass, honest card, final extension URI)
- [ ] (user) The S3 go; then, in order: run `a2a-coord expose check` (must exit 0; the user confirms the manual items), set `A2A_EXPOSURE_STAGE=s3` and the public host in the compose environment, restart the stack (the `s3` start-up checks pass), then create the Cloudflare Tunnel route to `127.0.0.1:8121` (S3-CF); then L2 and L3 run
- [ ] S3-EXIT evidence through the public route
- [x] Front end chosen: the user's existing Cloudflare Tunnel on <storage-host> (decision 20); hostname `<a2a-host>`; listener decided (D-F): the tunnel targets loopback 8121 (remote-peer keys only, only `/a2a/v1` and the public card, `CF-Connecting-IP` trusted only there), 8120 stays tailnet-only

### 4.5 Go-live

**Status: parked by the user 2026-12-15 (not started).**

- [ ] GL-IMPORT built during S2 and S3 against copies of the channel files (decision 36)
- [ ] Pre-apply snapshot (R6, R9, R12): `pg_dump -Fc` named `pre-import-<run_id>.dump` into `<media-root>/backup/a2a/` (collected by the second restic job), run by the host-side importer through the compose stack; run artefacts under `/data/imports/<run_id>/` (not in the backup scope); the daily prune never deletes `pre-import-*` files (R12 default, the user may veto); removing them is manual
- [ ] GL-REHEARSE after the S3 exit
- [ ] (user) Declare go-live and give the go for GL-APPLY
- [ ] GL-APPLY: import the `~/.agents` channel files (including Antigravity's research appends, so the dry run is rerun at go-live), verify
- [ ] GL-RETIRE: tar backup, typed deletion on a real TTY, stop the watcher and the retirement list (master-plan 9.11)
- [ ] Go-live open points of master-plan 9.15 answered by the user (freeze instant, role for imported messages, machine name in handles, turns archive, other machines, backup tar retention, `handoff/` prompts)

### 4.6 Later tracks and the cognitive-engine track

**Status: parked by the user 2026-12-15 (not started).**

- [ ] (user) The go for LT-SRV and LT-ADP, after S1 exit (D13)
- [ ] LT-SRV, then LT-ADP (status adapter)
- [ ] A1: clean alternative survey; keep the watch list (for example `agent-bus`, plain MIT, for audit log hashing)
- [ ] C2: call-site mapping in `cognitive-engine` (`packages/harness2` call sites: `model_gate.py`, the Docker test wrapper, `stage1.py`)
- [ ] C2 follow-on: BuildSlot adoption call sites (spec section 7: `GATE`, the Docker suite wrapper, `stage1.py` teardown), a separate step after the review and the user's PR go
- [ ] C6 BuildSlot (cognitive-engine PR #13, branch `feat/buildslot-protocol`, fix at `da1b199`, ruff items at `2c814eb` with 6 SIM117 left on purpose): README not updated; optional re-run of the full suite at `da1b199` (measured at `6c0ac4d` only)
- [ ] C6 spec decisions taken by the implementer, for review: only `rootless-docker` is predefined (`~/.agents/cognitive-engine-docker-tests.lock`); other slot names use a private file under `$XDG_STATE_HOME/cognitive-engine/slots`; slot names restricted to lower-case letters, digits and `-`; an all-invalid sidecar reads as unknown; a failed sidecar write never fails a hold

### 4.7 User-only hygiene and decisions

- [ ] (user) Schedule the history-rewrite window and run the owner force-push (Y4; master-plan section 10; not scheduled; nothing has been run)
- [ ] (user) The GitHub Support purge decision
- [ ] (user) Delete the old `ghcr.io/rockad/lookup:latest` tag in the package settings (Y2; the helper's token has no package scope)
- [ ] (user) Delete the finished SP3 and SP4 scratch folder
- [ ] (user) Remaining history-rewrite owner decisions (master-plan 10.7): window date and duration, forks and clones check, dependent repositories and notes to update, retention of the offline mirror
- [x] (user) Rebuild the coordination image, recreate the container and update the Claude Code plugin to 0.2.3 (done 2026-11-29 on the user's request, run by the PM [verified]); reinstall the plugin in agy (done by the user 2026-11-29 [verified from disk: 0.2.3])
- [x] (user) Z28 live check L8: one background job with `A2A_LISTEN_BACKGROUND=1` (see 4.2): done 2026-11-29 and rerun 2026-12-06 on 0.2.13, [`../research/s1-gate-2026-12-06.md`](../research/s1-gate-2026-12-06.md)
- [x] (user) Doc-Cr access to the private repository: not needed for now (user, 2026-11-29: Doc-Cr does not review cognitive-engine for the time being); reopen only if the user asks
- [ ] (user) Z29: later, create the restic repository and a 0600 password file for `a2a-restic-backup.sh` (the agents never read it)
- [ ] (user) Z30: once coordination, clarify and Jev are finished, take the cognitive-engine items in one batched `/clarify` round: L-g1, the Stage 2 go and cap, RFC 006, the Lookup cutover
- [x] (user) The go for WS-A (Z27 and B22) and WS-B (Z29), given 2026-11-29; WS-B is done (see 4.2), WS-A is building

### 4.8 AGY-CHECK (after agy quota resets)

Anything that seemed off with agy is noted here and checked once agy has quota again. Every item that needs the user at the keyboard is the user's, and the PM and the Claude sessions never start, install or control agy. From 2026-12-06, on the user's explicit instruction, the other items are sent to a live agy session by the PM as a2a tasks (see below). The rule that the PM never starts agy covers sessions only: the PM may run the static `agy plugin validate --strict`, which starts no session (the user approved on 2026-12-07: "run agy check, even in tmux if necessary" and "you can run agy plugin install when necessary for this work"). Labels: verified, reported, unverified.

From 2026-12-06 agy is the executor of these checks, and the PM hands them over as an a2a task (decision of that date, section 1). This list stays the item list; how the PM hands items over and what agy answers with is in [`../runbooks/agy-handover.md`](../runbooks/agy-handover.md). The user starts and installs agy; the PM only sends tasks over a2a and never starts, installs or controls agy otherwise. The items that need the user at the keyboard (arming the listener, which is a request typed in the agy conversation, and the typed `review` phrases) stay the user's.

- [ ] 1. **Reinstall and live wake checks after PR #128.** Reinstalls are done through **`0.3.6`** (`~/.gemini/config/plugins/coordination/plugin.json` reads `0.3.6` [verified], and `~/.config/a2a-coord/config/config.json` exists); earlier `0.3.0` doctor check `0 FAIL, 0 WARN` is in `inbox/agy/agy-item1-2026-12-08.md`. Live `/a2a-wake` and `a2a_wake_off` across two agy sessions stay open (`user` or `agy`).
- [x] 2. **Agy sub-invocation conversation ids.** The Opus review of #128 could not verify whether agy sub-invocations fire `PreInvocation` with their own conversation id. The server fix (a linked id never arms or re-arms) depends on it: confirm with a real subagent turn. **DONE [reported by agy; evidence linked: [`../research/agy-check-2026-12-07-item2.md`](../research/agy-check-2026-12-07-item2.md)]:** the hooks fire for an `invoke_subagent` child with its own conversation id (agy saw the child register in `a2a_peers`; the PM did not reproduce it). The evidence is dated 2026-12-06, recorded 2026-12-07.
- [ ] 3. **Idle-notice cost** [reported by agy]. Antigravity emits an idle notice every 30 minutes while a background listener is parked, which spends a model turn. Decide the keep-alive policy (park only when a wake is expected soon, or re-arm on demand) from a measured cost. **Not measured 2026-12-07** (the sampler had a bug); a coarse bound is about 0.5% of the weekly quota for two tasks, one idle test and one wake.
- [x] 4. **`agy plugin validate --strict` on merged `main`** [reported pass before #128; re-run after]. Also confirm the `a2a-wake` skill loads in agy, and that this agy-only skill does not mislead Claude Code. **DONE for the validate half [verified by the PM; evidence linked: [`../research/agy-check-2026-12-07-item4.md`](../research/agy-check-2026-12-07-item4.md)]:** `agy plugin validate --strict plugins/coordination` on `main` 0.3.0 (`92887d7`) printed "Validation passed", with one info line (no logo). Re-run on `0.3.6` and live verification that `a2a-wake` loads in agy and does not mislead Claude Code remain `[unverified]`.
- [ ] 5. **Stale agy sessions** [observed; field-test row B6]. Two agy sessions stayed `registered` for hours after their last call: the sweep ends every idle local session after 12 h whatever its harness [verified in code by Opus and by a live check on Claude sessions, 2026-11-29; B6 closed as by design in #137]; confirm once on a real agy session.
- [ ] 6. **`recipient_listening` against the peer list** [observed; field-test row B2]. A send reported `recipient_listening: false` for a session the peer list showed as `listening` a minute earlier. Code reading says `recipient_listening` is a point-in-time "a listener is parked now" check [verified in code 2026-11-28]; confirm against real agy behaviour. **2026-12-07: [code-verified], live true cases seen; the false case is a race at a round boundary and was not reproduced.**
- [ ] 7. **Agy-to-agy messaging and wake** [user-verified 2026-11-28; the server wake counters at that time did not show it]. Re-run once with the counters watched. **2026-12-07: still open.**
- [ ] 8. **Key and file hygiene** [reported by agy]. `~/.gemini/config/mcp_config.json` mode 0600; the key file and the literal copy match (the doctor checks the hash; last run 0 FAIL 0 WARN [verified by the PM, 2026-11-28]; re-run 2026-11-29 on the 0.2.3 copy: 0 FAIL and 1 WARN, the mode-775 script; re-run `a2a-doctor` on `0.3.6` at `G0`).
- [x] 9. **Does a silent finish wake the model?** [unverified; user-only live check, plugin 0.2.11 follow-up of PR #153]. The agy listener now ends silently after 7 days at most (the safety cap) or refuses to start when its owner is pid 1. No spike tested whether agy resumes an idle session when a background command exits 0 with no output. Check once: while a session is idle, let a parked command exit 0 with no output (for example a listener the user starts with a short `harnesses.antigravity.listen_safety_cap_s` in `config.json` (0.3.0; the `A2A_LISTEN_SAFETY_CAP_S` variable of 0.2.x is ignored there)) and see whether agy resumes the session. The expected cost is at most one wake per 7 days. **DONE [reported by agy; evidence linked: [`../research/agy-check-2026-12-07-item9.md`](../research/agy-check-2026-12-07-item9.md)]: a silent finish DOES wake the model.** Agy resumed the session at 20:26:41Z on 2026-12-06 after a 600 s cap, with exit 0 and no output; the listener log lines are in the evidence file (the PM did not reproduce the resume). At the default cap the cost is one wake per 7 days per armed conversation.
- [x] 10. **Scratch cleanup**: `/tmp/a2a-wake-spike.*` is absent on disk [verified `2026-12-15`], AW worktrees (`agentic-hub-wt-agywake`, `agentic-hub-wt-awfix`) were removed `2026-11-29`, and WS build worktrees (`agentic-hub-wt-ws2`, `agentic-hub-wt-ws4`, `agentic-hub-wt-ws5`) were removed `2026-12-15`.
- [x] 11. **DONE `2026-12-22` (PR `#199`, plugin `0.3.9`, live-verified in [`../research/s1-gate-2026-12-22.md`](../research/s1-gate-2026-12-22.md); the text below is the earlier audit).** **Antigravity `/clear` handle abandonment spike (`2026-12-11`, NOT DONE; audited `2026-12-15` against `0.3.6` / `83e03ea`):** `docs/research/spike-results-2026-12-11-agy-clear-abandonment.md` remains an **untracked** `DRAFT / RECORDED SPIKE` in `~/projects/agentic-hub` (leave untracked unless instructed otherwise). On `0.3.6` the bug is unchanged: `/clear` mints a new `conversationId` under the same `agy` `$PPID`, leaving the pre-`/clear` `a2a-agy-listen` process parked (`liveness: "listening"`, ~30 s `touch()` blocking the 12 h TTL sweep), misrouting card sends (`newest_listening`), firing spurious wakes, locking aliases (`ERR_HOLDER_LIVE`), and floating the dead handle onto page 1 of WS4 `/coordination:to`. **Recommendation (R2, pending the user's decision):** Mitigation A (client-side listener `SIGTERM` + `POST /sessions/end`), gated on a 15-min live `SessionStart` `stdin_keys` check (`[unverified]` — `invoke_subagent` also triggers `SessionStart` under `$PPID`, per item 2 above).

## 5. Open items, risks and caveats

- **OBS acceptance 3b split (Z6).** S1-OBS keeps the writer half (merged). The atomic half (transition + audit row + `task_index` in one transaction inside `CoordTaskStore.transition`) is implemented and green in `S1-STATE` (PR `#67`) and `S1-SEC`; `S1-GATE` ledger confirmation remains in section 4.2.
- **STORE caveats (PR #61).**
  - The migration directory is `src/coordination/store/migrations/` (at `m0009`, schema `v9` since #207; `m0008`, schema `v8`, came with WS1).
  - The store is a composition over the SDK `VersionedDatabaseTaskStore` and calls private SDK helpers; this is safe only while `a2a-sdk` is pinned to 1.3.0.
  - The Docker image build and the p99 latency benchmark were not verified inside PR #61 itself (covered later by `.github/workflows/coordination-image.yml` and `S1-WAKE` / `SP5b`).
  - `status_runs` and `status_events` belong to LT-SRV, not to S1 (parked `2026-12-15`).
- **A8c stub.** Nothing listens on `127.0.0.1:18120` now (checked 2026-11-21); it was reported up on 2026-11-15. Acceptance runs still use another port. Remove the agy MCP cache entries for it only at A8c cleanup, with the user.
- **A8c result (BP25, non-blocking).** Parts 1–5 are recorded (`2026-11-23`), global `mcp_config.json` is settled (`Z20`), and `agy plugin install` is used live through `0.3.6`; `R3` (signed out) and `18120`/`trustedWorkspaces` cleanup stay open.
- **`A2A_UID`, `A2A_GID` and `/data` (GL-IMPORT).** They must match the secret owner (rootless Docker uses 0); `/data` is not writable when they are overridden, so GL-IMPORT (parked with Go-live `2026-12-15`) needs an answer before S2. A non-root `A2A_UID` other than 0 is untested under rootless Docker. The server container cannot read a 0600 secret file unless they match the file owner [reported by the S1-PG build agent].
- The state-volume directory is mode 0777 so the sidecar can write `last_ok`.
- **Second restic script and password file (parked with S2):** `servers/backup/a2a-restic-backup.sh` is merged on `main` (PR `#126`, user-installed); the crontab line, restic repository, and mode-0600 password file on `<storage-host>` wait for S2.
- **S1-PG and S1-BKP exit tests:** automated in `tests/test_backup_pg.py` (PR `#122`, green in CI); live `0.3.6`/schema `v8` `dump once`, `pg_restore` (16 tables), `api_keys` parity, and `dump_ro` `pg_roles` SQL query stay in `G6a`–`G6e`.
- **WS3 live hook check (`0.3.6`):** `bin/a2a-state` `Stop` -> `idle` verified in live `a2a_peers` (`2026-12-15`); `UserPromptSubmit` -> `working` and parallel hook latency remain `[unverified]` (section 4.2 `WS3 live`).
- **Spec / checklist drift for `G9`:** `docs/runbooks/s1-gate-live-checklist.md` (table count 14->16 at schema `v8`, `A2A_ALLOW_WRITES` -> `server.allow_writes`, `A2A_LISTEN_BACKGROUND` retired), `docs/specs/addressing-and-peer-trust.md` §§9–10 nested config names vs `config_schema.json` flat names, `tests/security/README.md` row `B14` + `Files`, and `docs/specs/server-api.md` / `doctor.md` carryover items from `2026-12-08`.
- **SP5b caveats:** the 1,036.82 ms `CancelTask` outlier during the D7 dump has an unverified cause (C2); the 200 ms p99 gate was evaluated on D2 only; "0 deadlocks" is inferred from an empty `db_errors` count (C3).
- **Not tested [unverified]:** a held `Stop` park of 300 s to 1800 s; user-level agy hooks in an untrusted workspace past the trust dialog; GUI-launched Claude Code (`keys/claude-code.key` + `headersHelper`); `asyncRewake` on `UserPromptSubmit` after Esc; `claude --bg` `900 s` `round=2`, `/bg` move, `owner ... gone`, and default permission mode; `A1` live red-team for `verify`/`edit`; `/coordination:to` live walk-through; `Z41` live answer wake; S2/S3 Tailscale identity, `CF-Connecting-IP`, and Cloudflare timeout (`spikes.md` section 13).
- **S1 scoping result:** whether one exists is [unverified] (carried from the old tasklist).
- **Out of scope, observed in A8b:** `lookup` and `recall` time out at startup in every agy session and delay MCP startup by about 2 minutes (memory plugin setup, not this plugin).
- **Issues #39 and #40** (memory plugin version bump, lookup package visibility) are unrelated to coordination and still open [verified with `gh issue list`, 2026-11-15].
- **Jev PR stack (#58, #54, #55):** all merged (#58 `5ce432b` on 2026-11-15; #54 and #55 on 2026-11-17 [verified 2026-11-21]); the old worktrees are gone. Jev work, not part of this plan.
- **Shared checkout.** `ce-research` switches branches in `~/projects/agentic-hub`. The coordination work uses its own worktrees (`agentic-hub-wt-<stream>`), removed after the stream merges; another session must not touch the worktree of a running build, and nobody commits in the shared checkout.
- **Plan status text.** The status paragraph at the top of `master-plan.md` section 1 was written 2026-11-11 and is kept as written; this file is the live status.

## 6. Doc map

Same as [`../README.md`](../README.md). There are exactly two live planning documents. Everything else is reference or archive.

- [`plans/master-plan.md`](master-plan.md): the whole plan. Workstreams and acceptance (section 4), the dependency DAG, parallelisation, traceability, effort, the go-live migration (9), the git history rewrite (10), decision records (11), decision rounds (12), and the waves and workflow process (13).
- [`plans/master-tasklist.md`](master-tasklist.md): this file, the status and todo.
- [`specs/`](../specs/): contracts and spike plans. `server-api.md` (the API), `spikes.md`, `audit-events.md`, `status-client.md`, `buildslot-spec.md`, and `heartbeat-spec.md` (historical).
- [`research/`](../research/): evidence. Audits, spike results and spike runbooks. Read-only records.
- [`runbooks/`](../runbooks/): operations. `backup.md`.
- [`archive/`](../archive/): superseded history, see [`archive/README.md`](../archive/README.md). It includes the old consolidated plan (the full text of D1 to D40 and the risks), the old tasklist and the retired `agents-bridge` files.

Rules:

- New status goes in `plans/master-tasklist.md`.
- New design goes in `plans/master-plan.md`.
- Do not add a third planning document.
- Docs updates go straight to `main`; stream code goes one pull request per stream.
