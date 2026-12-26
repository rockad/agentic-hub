# S1-GATE live checklist

Stream S1-GATE of the master plan ([`../plans/master-plan.md`](../plans/master-plan.md), section "S1-GATE": the checklist, all items must hold; acceptance: the user signs off S1, and the next step is the user's go for S2). This is the runnable form of that checklist, the "live checklist in `docs/`" that the S1-TEST acceptance asks for. It is a draft prepared on 2026-11-29 for the PM and the user to review; nothing in it was run by its author except the read-only observations marked below.

Build under test: updated on 2026-12-26 for server and plugin `0.3.12` (schema `v9`, `main` at `f666439`). The latest live checks ran on `0.3.11` (`main` at `18834e3`, Claude Code `2.1.358`) and were not re-run on `0.3.12`; the only code change between the two, apart from the version bump, is the `reply` scope string (#211). Historical live runs recorded below remain on their exact observed builds (`0.2.4`, schema `v7`, `main` at `613d34f` on 2026-11-29; `0.2.13`, schema `v7`, `main` at `f36cd5b`, Claude Code 2.1.337 on 2026-12-06; `0.3.8` (schema `v8`) on 2026-12-22; `0.3.6` (schema `v8`, `main` at `83e03ea`) on 2026-12-15); each item states its historical evidence and its run on `0.3.11` (`v9`) of 2026-12-24 to 2026-12-26 ([`../research/s1-gate-2026-12-22.md`](../research/s1-gate-2026-12-22.md), section "Live checks on 0.3.11").

## 1. How to use this file

Decisions that shape the run (master plan 12.3, Z31 to Z34, plus Z39):

- **G4 is rerun in one sitting** (Z31; evidenced on `0.2.13` on 2026-12-06, [`../research/s1-gate-2026-12-06.md`](../research/s1-gate-2026-12-06.md), and re-run on `0.3.11` between 2026-12-24 and 2026-12-26, [`../research/s1-gate-2026-12-22.md`](../research/s1-gate-2026-12-22.md)): the user types the TTY commands, the PM scripts the rest with the standalone test peer (Z34 / `curl` steps below), and the evidence goes into `docs/research/s1-gate-<date>.md`. The runs of 2026-11-17 and 2026-11-21 are not gate evidence.
- **L8 and L9 run in the same sitting** with one background job started via plain `claude --bg` (Z32; updated per Z39 in `0.3.1+` — `A2A_LISTEN_BACKGROUND=1` was retired, whereas the 2026-12-06 `0.2.13` sitting used `A2A_LISTEN_BACKGROUND=1`). Their result is recorded; neither blocks the sign-off.
- **The backup item uses `dump once`** (Z29): there is no nightly loop on the dev machine.
- The SP5 load drivers are committed with a README and the load job waits for S2 (Z33); the stale `job` label stays documented (Z35).

Who runs an item:

- **USER**: the user, in their own terminal and their own Claude Code and agy sessions. Anything that needs a TTY, a live harness or a typed release is USER's.
- **PM**: the Claude session that coordinates the work. It runs read-only commands, `curl` against the loopback server, the dump and the scratch restore, and writes the evidence file. It never launches `claude` or `agy`, never reads a key file or the secrets directory, and never types a `review` confirmation.
- **CI**: GitHub Actions on the gate commit; the PM reads the result with `gh run list`.

Status labels, one per item, and only these three:

- `evidenced`: the repository docs or a command read for this draft prove it. The line says what proves it. It still gets a line in the evidence file when the gate is run for the record.
- `open`: not proven, or proven only on an older build or only by an offline test. The line says what exists and what is missing.
- `unverified`: a mechanism the item depends on has not been observed at all.

Conventions:

- Run every command from `plugins/coordination` (the directory with `docker-compose.yml`, `bin/` and `servers/`), with the same environment that started the stack (`A2A_UID`, `A2A_GID`, `A2A_CONFIG_DIR`; see [`setup.md`](setup.md) section 7).
- Placeholders: `<machine>` is the short host name the cards use ([`setup.md`](setup.md) section 4), `<workstation>` the dev box, `<key id>` the 8-hex id from `key list`, `<task id>` a task id, `<UTC timestamp>` like `20261129T150000Z`, `<date>` the day the gate is run (`YYYY-MM-DD`).
- No key, secret or real host name goes into the evidence file. A key id (8 hex characters) is fine; the key is never printed.
- The runbook texts of 2026-11-24 predate some changes (section 5 lists them). Where this file and [`setup.md`](setup.md) or [`operations.md`](operations.md) disagree on keys or on `expose check`, this file and [`../specs/harness-keys.md`](../specs/harness-keys.md) are current.

Evidence goes to `docs/research/s1-gate-<date>.md`, one section per item below, in this shape:

```text
## G<n> <title>
- date, who ran it, harness versions (claude --version, agy --version), plugin version, server version
- the command or steps as run
- the observed output (counts, codes, timings; never a key)
- result: pass | fail, and for a fail the log lines
```

## 2. Summary

| item | what | who | status |
| --- | --- | --- | --- |
| G0 | Preconditions and baselines | PM | evidenced 2026-12-22 |
| G1 | Task round trip, both directions | USER | evidenced 2026-12-24 |
| G2a | Idle Claude Code session woken | USER | evidenced |
| G2b | agy sees the pending count at its next model call | USER | evidenced 2026-12-24 |
| G3 | No key and wrong-scope key refused on loopback | PM | evidenced 2026-12-24 |
| G4 | Quarantine and `a2a-coord review` end to end | USER (PM prepares) | evidenced 2026-12-24 |
| G5a | `asyncRewake` re-arm after Esc | USER | evidenced 2026-12-22 |
| G5b | GUI-launched Claude Code (D34, D39) | USER | evidenced 2026-12-24 |
| G6a | `pg_restore` of a `-Fc` dump into a scratch Postgres | PM | evidenced 2026-12-22 |
| G6b | Dump sidecar wrote a dated dump and `last_ok` | PM | evidenced 2026-12-22 |
| G6c | `dump_age_h` shows in `status` | PM | evidenced 2026-12-22 |
| G6d | Postgres publishes no port | PM | evidenced |
| G6e | `dump_ro` exists and is read-only | PM | evidenced 2026-12-22 |
| G7a | Offline suites, S1-SEC and TCK green | CI | evidenced |
| G7b | TCK deviation allowlist reviewed by the user | USER | evidenced |
| G8 | Frozen channel hash unchanged | PM | evidenced 2026-12-22 |
| G9 | Spec corrections listed for the user | PM | open |
| G10 | Sign-off | USER | open |

## 3. G0 Preconditions and baselines

Who: PM (USER for the versions of the harnesses). Status: `evidenced` 2026-12-22 on server `0.3.8` (schema `v8`) and plugin `0.3.8`: `postgres` and `coordination` healthy, `/healthz` `{"ok":true}`, `bin/a2a-doctor` `0 FAIL, 0 WARN`, Claude Code `2.1.354`, agy `1.6.1` [verified by the PM; [`../research/s1-gate-2026-12-22.md`](../research/s1-gate-2026-12-22.md)]. Re-read on 2026-12-24 after the redeploy at server and plugin `0.3.11` (schema `v9`, Claude Code `2.1.358`): `/healthz` ok, `a2a-coord status` coordination `0.3.11` schema `v9`, `bin/a2a-doctor` `0 FAIL, 0 WARN`, `a2a_hello` bound with `server_version` `0.3.11` [verified by the PM]. Read again on 2026-12-26 after the deploy of server and plugins `0.3.12` from `f666439` (schema `v9`): `/healthz` ok, `a2a-coord status` `0.3.12`, `bin/a2a-doctor` `0 FAIL, 0 WARN`, both plugins `0.3.12`, `a2a_hello` bound with `server_version` `0.3.12` (recorded by the PM). A few minutes before anything else.

1. The stack is up and the install is healthy:

   ```sh
   docker compose ps                                              # postgres and coordination "healthy"
   curl -fsS http://127.0.0.1:8120/healthz                        # {"ok":true}
   docker compose exec -T coordination a2a-coord status | head -3 # first line: version: coordination 0.3.12; schema: coordination v9
   bin/a2a-doctor                                                 # ends "0 FAIL"; a WARN is read, not ignored
   ```

2. The MCP write tools are on (`a2a_send`, `a2a_respond`, `a2a_cancel` are registered only when `server.allow_writes` is `true` in `~/.config/a2a-coord/config/config.json`, [`../specs/mcp.md`](../specs/mcp.md); set on the host via `bin/a2a-config set server.allow_writes true` followed by a container restart, as `A2A_ALLOW_WRITES` has been ignored since `0.3.0` PR #159): in a Claude session `a2a_send` is listed.
3. Record the versions in the evidence file:
   - `claude --version`, and `claude plugin list` for the `coordination` version (expect `0.3.12`).
   - `agy --version`, and the installed agy plugin version: `jq -r .version ~/.gemini/config/plugins/coordination/plugin.json` (verified path; expect `0.3.12`).
   - The commit under test: `git rev-parse --short HEAD` in the checkout (expect `f666439` or newer gate commit), and the server version and schema lines of `a2a-coord status`.
4. Record the frozen-channel baseline now, see G8.
5. Both harnesses are attended sessions started by the user from a shell, with the plugin installed from `main`. A background job is not used here (see "Known open checks").

## 4. Items

### G1 Task round trip, both directions

Plan item: task round trip in both directions between a live Claude Code session and a live agy session (A sends, B reads with `a2a_inbox`, B answers with `a2a_respond`, A reads with `a2a_get`; then reversed).

Who: USER. The PM may read `a2a-coord status` counters beside it, read-only.

Steps, Claude Code to agy:

1. In the Claude session, load all 10 tools once (the `a2a_*` tools are deferred tools in Claude Code, so a direct call fails until their schemas are loaded): ToolSearch with `select:mcp__plugin_coordination_a2a-coord__a2a_hello,mcp__plugin_coordination_a2a-coord__a2a_inbox,mcp__plugin_coordination_a2a-coord__a2a_peers,mcp__plugin_coordination_a2a-coord__a2a_send,mcp__plugin_coordination_a2a-coord__a2a_respond,mcp__plugin_coordination_a2a-coord__a2a_get,mcp__plugin_coordination_a2a-coord__a2a_wait,mcp__plugin_coordination_a2a-coord__a2a_cancel,mcp__plugin_coordination_a2a-coord__a2a_wake_off,mcp__plugin_coordination_a2a-coord__a2a_runs`.
2. `a2a_peers`: find the agy session handle (`antigravity@<machine>/<name>~<sid8>`) and note its `liveness` plus the `0.3.4+` fields (`alias`, `state`, `state_at`, and `self.liveness` / `self.listener_parked`).
3. `a2a_send` with `to` set to that handle (or a registered alias when `task_id` is unset) and `text` "G1 ping from Claude Code, please answer with a2a_respond state completed". Expected result: `task_id`, `state` SUBMITTED, `delivery`, and on `0.3.4+` the `recipient` block (`handle`, `card`, `alias`, `state`, `state_at`, `liveness`).
4. In the agy session, the pending count appears at its next model call (see G2b). Call `a2a_inbox`: the task is listed inside the untrusted-data frame with a server-derived origin. Call `a2a_respond` with that `task_id`, `state` `completed` and a short text.
5. In the Claude session, the next prompt shows `[a2a] 1 answers to your sent tasks. Call a2a_get.` (decision Z25 / Z41 in `0.3.3+`; still `[unverified]` in a live session, so record whether it appeared). Call `a2a_get` with the `task_id`: state COMPLETED and the answer text, in the untrusted frame.

Steps, agy to Claude Code: the same with the roles swapped. The Claude session reads with `a2a_inbox` and answers with `a2a_respond`; the agy session reads with `a2a_get`.

Expected: both directions complete. No task text appears in any hook line, only counts. The wake text is the constant stub.

Evidence: the two `task_id`s, the states and `recipient` / `a2a_peers` fields seen at each step, the timings of send and read, and the `status` counters before and after.

Status: `evidenced` on `0.2.4` (`2026-11-28` and `2026-11-29` field test: Claude Code to agy and agy to Claude Code round trips completed; user verified agy messaging and wake, per [`../plans/master-tasklist.md`](../plans/master-tasklist.md) sections 1 and 4.2). Re-run on `0.3.11` (schema `v9`, Claude Code `2.1.358`, agy plugin `0.3.11`): `evidenced` 2026-12-24 in both directions [verified by the PM; [`../research/s1-gate-2026-12-22.md`](../research/s1-gate-2026-12-22.md), section "Live checks on 0.3.11"]. Claude Code to agy: a task sent while agy was idle was answered with "G1 ok from agy" after agy saw `[a2a] 1 pending. Call a2a_inbox.` on its next prompt. agy to Claude Code: "G1 reverse ok"; agy then showed `[a2a] 1 of your sent tasks have an answer. Call a2a_get.` and read the answer. The Z41 sent-answer notice is recorded under `Z41` below.

### G2a Idle Claude Code session woken by the stub

Plan item: an idle Claude Code session is woken by a stub-only wake. This is live check L2 of [`../specs/claude-hooks.md`](../specs/claude-hooks.md) section 9.

Who: USER.

Steps:

1. Start `claude --name live1` from a shell and let it become idle. `~/.local/state/a2a-coord/listen.log` shows `start event=SessionStart` and `round=1 http=...`; `docker compose exec -T coordination a2a-coord status` shows `listeners: 1 parked`.
2. From a second session (`claude --name live2`, or the agy session), `a2a_send` to the handle of `live1`.
3. Expected: a turn starts in `live1` with no typing, within 10 seconds of the send, with the hook text `[a2a] N pending. Call a2a_inbox.`, and the model calls `a2a_inbox`.

Evidence: the send time and the time of the wake from the transcript or `listen.log`.

Status: `evidenced`. An attended Claude Code session woke in under 2 seconds in the field test of 2026-11-28 and 2026-11-29 [user-verified and PM-observed, per the tasklist section 1]. The 10-second criterion of L2 is met by that figure; the formal L2 line is recorded when this item is run.

### G2b agy sees the pending count at its next model call

Plan item: an agy session sees the pending count at its next model call (the `PreInvocation` hook; see [`../specs/agy-hooks.md`](../specs/agy-hooks.md)).

Who: USER, in their own agy session. No script or agent drives agy.

Steps:

1. With the agy session idle in a terminal, send it a task from the Claude session (G1 step 3).
2. In the agy session, type any prompt. Expected: before the model answers, the context carries `[a2a] 1 pending. Call a2a_inbox.` (count only, never the task text), and the model calls `a2a_inbox`.
3. Run the `a2a-wake` opt-in once as an extra (not a plan item): `/a2a-wake`, then send a task while agy is idle. Expected per [`../specs/agy-hooks.md`](../specs/agy-hooks.md) section 11: the background listener ends with `[a2a] N pending. Call a2a_inbox. Then re-arm the listener.` and the idle session wakes. A CLI close and resume needs a re-arm (AW0 result C8).

Evidence: the observed hook line, the agy version, the number of trials (the tasklist asks for an inbox call in at least 4 of 5 trials; record the count).

Status: `evidenced` for the plan item. Pending count and `a2a_inbox` in agy worked in both directions in the field test, and agy-to-agy messaging and wake worked [user-verified, 2026-11-28; see the tasklist section 4.8 item 7]. The 4-of-5 trial and the sub-invocation conversation id question stay in the tasklist section 4.8 and do not block this item. Re-run on `0.3.11` (agy plugin `0.3.11`, 2026-12-24): agy showed `[a2a] 1 pending. Call a2a_inbox.` on its next model turn [verified by the PM]; `evidenced` 2026-12-24 (the trial count is not recorded; the 4-of-5 count is not part of this record).

### G3 No key and wrong-scope key refused on loopback

Plan item: a request without a key and with a wrong-scope key is refused on loopback. The "dev key refused on `A2A_ENV=live`" check is an S1-AUTH unit test, and S2-DEPLOY repeats it on the always-on host (not an S1 live item).

Who: PM. Needs the throwaway `remote-peer` key of G4 step 1, so run G4 step 1 first. The PM reads the key file only through the shell expansion below, which prints nothing.

Steps (the status code is the only output):

```sh
H=http://127.0.0.1:8120
# no key: 401
curl -s -o /dev/null -w '%{http_code}\n' "$H/sessions"
curl -s -o /dev/null -w '%{http_code}\n' -X POST "$H/mcp"
curl -s -o /dev/null -w '%{http_code}\n' -X POST "$H/wake/listen"
# an unknown key: 401
curl -s -o /dev/null -w '%{http_code}\n' -H 'Authorization: Bearer invalid' "$H/sessions"
# wrong scope, a remote-peer key on a local-harness route: 403
KEYF=~/.config/a2a-coord/gate-test/peer.key
for p in sessions wake/pending; do
  printf 'header = "Authorization: Bearer %s"\n' "$(cat "$KEYF")" | curl -s -K - -o /dev/null -w "$p %{http_code}\n" "$H/$p"
done
printf 'header = "Authorization: Bearer %s"\n' "$(cat "$KEYF")" | curl -s -K - -X POST -o /dev/null -w 'mcp %{http_code}\n' "$H/mcp"
```

Expected: `401` for every keyless and unknown-key request (with `WWW-Authenticate: Bearer`; add `-i` to one call to see it), `403` for the `remote-peer` key on `/sessions`, `/wake/pending` and `/mcp`. `GET /healthz` stays open and answers `{"ok":true}`. `a2a-coord status` shows no new session or parked listener after the run.

Evidence: the list of `path code` pairs.

Status: `evidenced` on 2026-12-06 against the running dev stack (server and plugin 0.2.13, schema v7): `401` for every keyless and unknown-key request, `403` for the `remote-peer` key (key id `a5922a89`) on `/sessions`, `/wake/pending` and `POST /mcp`, `/healthz` open [verified by the PM; [`../research/s1-gate-2026-12-06.md`](../research/s1-gate-2026-12-06.md)]. Before that it was held by offline tests (`servers/coordination/tests/security/test_scopes_on_the_real_routes.py` runs every method of every route of the real app with no key, a `remote-peer` key and a `status-client` key, and `test_auth_middleware.py`); the unknown-key 401 was seen live in the dry walk-through of 2026-11-24 on a throwaway stack [verified, [`../research/s1-doc-dry-walkthrough-2026-11-24.md`](../research/s1-doc-dry-walkthrough-2026-11-24.md)]. Before 2026-12-06, no run against the running dev stack was recorded. Re-run on `0.3.11` (schema `v9`) on 2026-12-24, `evidenced` [verified by the PM; [`../research/s1-gate-2026-12-22.md`](../research/s1-gate-2026-12-22.md)]: no key and an unknown key on `/sessions`, `POST /mcp` and `POST /wake/listen` answered `401` (with `WWW-Authenticate: Bearer`); a `remote-peer` test key answered `403` on `/sessions`, `/wake/pending` and `POST /mcp`; `/healthz` stayed open `{"ok":true}`.

### G4 Quarantine and `a2a-coord review` end to end

Plan item: quarantine and `a2a-coord review` end to end with a local test peer holding a `remote-peer` dev key, release typed by the user on a TTY.

Who: USER for the TTY steps (steps 1, 5 and 6); PM for steps 2 to 4. A terminal that runs under an agent session (a variable starting `CLAUDE`, `ANTIGRAVITY`, `AGY_`, or named `CI`) is refused by design ([`operations.md`](operations.md) section 12), so the user uses an ordinary terminal.

Steps:

1. USER creates the test peer's key on a TTY. The card must be in the cards file. The secret is shown once; the user saves it to a mode-0600 file:

   ```sh
   docker compose exec -it coordination a2a-coord key create --scope remote-peer --agent gate-test-peer --cards claude-code@<machine> --expires 1d
   install -d -m 700 ~/.config/a2a-coord/gate-test
   (umask 077; ${EDITOR:-vi} ~/.config/a2a-coord/gate-test/peer.key)    # paste the one-line key, nothing else
   ```

2. PM (or USER) sends a message as that peer over REST. The key goes to curl on stdin and is in no argument. The `A2A-Version: 1.0` header is required. **Use a fresh `messageId` in every run** (below, `gate-g4-1` is only an example; add the date): the send is idempotent by `messageId`, so a `messageId` reused from an earlier run returns the old task (on 2026-12-24 the reused id of the 2026-12-06 run returned the old, expired task and not a new held one):

   ```sh
   KEYF=~/.config/a2a-coord/gate-test/peer.key
   printf 'header = "Authorization: Bearer %s"\n' "$(cat "$KEYF")" | curl -sS -K - \
     -H 'A2A-Version: 1.0' -H 'Content-Type: application/json' \
     --data '{"message":{"messageId":"gate-g4-1","role":"ROLE_USER","parts":[{"text":"G4 test message from a local test peer"}]}}' \
     http://127.0.0.1:8120/a2a/v1/claude-code@<machine>/message:send
   ```

   Expected: a task answer at once, in the held shape (`INPUT_REQUIRED` with a constant status text, no part of the message echoed as an instruction). Note the task id.
3. PM: `docker compose exec -T coordination a2a-coord status` shows `held for review: 1`. `docker compose exec -T coordination a2a-coord review` lists the task (id, peer, card, received, size) with no body.
4. With an idle Claude session of that card parked (`listeners: 1 parked`), nothing wakes it and `a2a_inbox` in a session shows only a held count with the constant hint, never the task.
5. USER on a TTY:

   ```sh
   docker compose exec -it coordination a2a-coord review show <task id>      # the body inside the untrusted-data frame
   docker compose exec -it coordination a2a-coord review release <task id>   # first type a wrong phrase: the task stays held
   docker compose exec -it coordination a2a-coord review release <task id>   # then type: release <last 6 characters of the task id>
   ```

   Expected: the wrong phrase leaves the task held; the exact phrase moves it to `SUBMITTED` (`status`: `held` down, `submitted` up). The idle Claude session wakes with `[a2a] 1 pending. Call a2a_inbox.`; `a2a_inbox` shows the task framed as untrusted with origin `remote`. Releasing does not approve the content.
6. USER: send a second message (step 2 with another `messageId`), then `review deny <task id>` and type `deny <last 6 characters>`. Expected: the task is rejected, with the reason `denied_by_human` in the admin output; the peer sees a rejected state with `GET /a2a/v1/tasks/<task id>` using the same key form [observed 2026-12-06: `TASK_STATE_REJECTED`, no status message; `denied_by_human` is only in the admin output].
7. Clean up (USER): `docker compose exec -T coordination a2a-coord key revoke <key id>`, then `rm ~/.config/a2a-coord/gate-test/peer.key`.

Evidence: the status lines before and after, the `review` output (no body), the wrong-phrase result, the wake line, and the peer's view of the denied task.

Status: `evidenced` on the current build, 2026-12-06 (server and plugin 0.2.13, schema v7), steps 1 to 6 and the wake leg; step 7 ended differently from the checklist: the user deleted the key file, `key revoke` gave an error (the text was not recorded), and the user chose to let the key expire, so key `a5922a89` stays active until 2026-12-07 12:35Z [verified by the PM, `key list`, to the minute; the file deletion, the choice to let it expire and the failed revoke are user-reported, the REST sends and reads are verified by the PM; [`../research/s1-gate-2026-12-06.md`](../research/s1-gate-2026-12-06.md)]. The step 6 peer view is now observed: `GET /a2a/v1/tasks/<task id>` shows `TASK_STATE_REJECTED` with no status message; the reason `denied_by_human` is only in the admin output. The same path was also passed earlier, on older builds: the user's hand run of 2026-11-17 (a `remote-peer` key sent over REST, `review` listed no body, a wrong phrase left the task held, the exact phrase released it, `deny` rejected it with `denied_by_human`; [`../specs/admin.md`](../specs/admin.md) section 11), the end-to-end wake test of 2026-11-21 (a held task did not wake the parked listener; the release did) [verified, user and main session, tasklist section 0.7], and the deny path on a throwaway stack on 2026-11-24 [verified]. The rerun Z31 asked for was done on 0.2.13 on 2026-12-06 (above); the older runs are history, not gate evidence. Not recorded in that sitting: the `a2a_inbox` held-count check of step 4, the `review show` body of step 5 and the in-session hook line; the release-to-wake delay is not measured to the second (the wake line and the next prompt are 12:43:09Z and 12:43:10Z in `listen.log`).

Re-run on `0.3.11` (schema `v9`), 2026-12-24: `evidenced` [USER on TTY for the key creation, the release, the deny and the revoke; the REST sends, `status`, `review` and `a2a_inbox` readings verified by the PM; [`../research/s1-gate-2026-12-22.md`](../research/s1-gate-2026-12-22.md)]:

- Step 2 with a fresh `messageId`: the answer was `INPUT_REQUIRED` with the constant text "Held for human review by the recipient. No action needed." A first send that reused the `messageId` of the 2026-12-06 run returned the old, expired task (see step 2).
- Step 3: `status` showed 1 held for review; `review` listed it (id, peer, card, held since, size, no body).
- Step 4: `a2a_inbox` showed only `held_for_review: 1` and the constant hint, never the task (this check was not recorded on 2026-12-06).
- Step 5: the release moved the task to `SUBMITTED` with origin `remote`; it appeared in the recipient's inbox as untrusted and the session was woken. The wrong-phrase leg of release: the USER did not report the result: `[unverified]` on this build (verified on 2026-12-06, and unit-tested). The `review show` body of step 5: `[unverified]`, not recorded in this sitting.
- Step 6: a second message was denied with `deny <last 6>`: "denied (REJECTED, denied_by_human)".
- Step 7: the USER ran `key revoke` (it printed "key ... revoked; closed: approvals 0, mcp 0, wake 0") and removed the key file.

### G5a `asyncRewake` re-arm after Esc (D39, live check L3)

Plan item: `asyncRewake` on a `UserPromptSubmit` command hook re-arms the listener after Esc.

Who: USER.

Steps (from [`../specs/claude-hooks.md`](../specs/claude-hooks.md) section 9, L3):

1. In `live1` (attended, from a shell) send a prompt that runs about 60 seconds, for example "run `sleep 50` in the shell and then answer". Press Esc during the turn and leave the session idle.
2. Read `~/.local/state/a2a-coord/listen.log`: there must be a `start event=UserPromptSubmit` line for that prompt, and `a2a_peers` from another session must show `live1` as `listening`.
3. From `live2`, `a2a_send` to the handle of `live1`.

Expected: `live1` wakes within 10 seconds. A fail with no `UserPromptSubmit` start line means `asyncRewake` is not honoured on that hook, and the "not listening" flag branch of decision BP3 applies.

Evidence: the `listen.log` lines (they carry the session tag and no key) and the wake time.

Status: `evidenced` 2026-12-22 (Claude Code `2.1.354`, plugin `0.3.8`, server `0.3.8`): session `live1` ran `sleep 50` and was interrupted with Esc after about 10 s; `listen.log` showed `start event=UserPromptSubmit` for that prompt; a task sent at 11:17:21Z gave `start event=Stop` at 11:17:23Z and the idle session reported one pending a2a message, a wake within about 2 s [verified by the PM; [`../research/s1-gate-2026-12-22.md`](../research/s1-gate-2026-12-22.md)]. Before that the repository recorded `asyncRewake` as honoured in an exit-2 wake on `Stop` in a background session (a 21-second test on 2026-11-28 with Claude Code 2.1.332).

### G5b GUI-launched Claude Code (D34, D39)

Plan item: the GUI-launched Claude test for D34 passes. Since Z22 the key no longer comes from `A2A_API_KEY`: the hooks read `~/.config/a2a-coord/keys/claude-code.key` and the MCP entry gets its header from the plugin's `headersHelper` ([`../specs/harness-keys.md`](../specs/harness-keys.md) section 4.1). The test is therefore: does a Claude Code started without a shell environment register and bind?

Who: USER.

Steps:

1. Start Claude Code from the desktop launcher or an IDE extension, not from a shell, with the plugin installed.
2. In a second session, `a2a_peers`: the new session's handle is listed (the hooks registered it).
3. In the GUI session, load the tools and call `a2a_hello`: expected `bound: true`, no 401.

Expected: both pass with no variable exported anywhere.

Evidence: the handle, the `a2a_hello` result, the Claude Code version and how it was launched.

A plugin `headersHelper` that read a key file delivered its header, and a real `a2a_hello` returned `bound: true` with no `A2A_API_KEY`, in Claude Code 2.1.331 on 2026-11-24 [verified, an experiment recorded in [`../specs/harness-keys.md`](../specs/harness-keys.md); not a GUI launch]. Then, on 2026-12-24 [verified]: the USER started Claude Code from VS Code on Windows (the Claude Code extension, connected to WSL, started from the Windows Start menu and not from a WSL shell; Claude Code 2.1.358, plugin 0.3.10). SessionStart registered it (`listen.log`: `start event=SessionStart source=startup`, then the `UserPromptSubmit` and `Stop` listeners, `registered-<sid>` written), `a2a_peers` from another session listed it as `listening`, and its `a2a_hello` returned `bound: true`, `pending: 0`, `writes_enabled: true`, server `0.3.8`, no 401, with no variable exported anywhere. Status: `evidenced` 2026-12-24.

### G6 S1-BKP: restore test, dump sidecar, `dump_age_h`, no Postgres port, `dump_ro`

Plan item: the S1-BKP restore test (`pg_restore` of a `-Fc` dump) passes; the dump sidecar (run with the `backup` profile) has written a dated dump and, after `pg_restore --list` passed, `last_ok`; `dump_age_h` shows in `/status`; the Postgres service publishes no port; `dump_ro` exists and is read-only. The second restic job is not an S1 gate item.

Who: PM, on the user's word for anything that touches the running stack (the dump creates a short-lived container and a file; the scratch restore creates a container with no network).

#### G6a to G6c: dump, `last_ok`, `dump_age_h`, scratch restore

```sh
# one dump now, with the backup profile (rootless Docker: A2A_UID=0 A2A_GID=0)
A2A_UID=<uid> A2A_GID=<gid> docker compose --profile backup run --rm --no-deps dump once
ls -l "${A2A_DUMP_DIR:-$HOME/.local/share/a2a-coord/dumps}" | tail -3                  # a2a-<UTC timestamp>.dump, mode 0600
docker compose exec -T coordination cat /var/lib/a2a-backup/last_ok                    # the UTC time of that dump
docker compose exec -T coordination a2a-coord status | tail -1                         # backup: last good dump 0.0 h ago
```

Then the scratch restore, copied from [`operations.md`](operations.md) section 7 (the container has no network and no password and never touches the real volume):

```sh
IMAGE=$(docker compose config --format json | jq -r '.services.postgres.image')
docker run -d --name a2a-restore-scratch --network none -e POSTGRES_USER=coordination -e POSTGRES_DB=coordination \
    -e POSTGRES_HOST_AUTH_METHOD=trust "$IMAGE"
docker logs a2a-restore-scratch 2>&1 | grep -c 'ready to accept connections'            # wait until it prints 2
DUMP=a2a-<UTC timestamp>.dump
docker exec -i a2a-restore-scratch pg_restore -U coordination -d coordination --exit-on-error < "${A2A_DUMP_DIR:-$HOME/.local/share/a2a-coord/dumps}/$DUMP"
echo "pg_restore exit: $?"                                                              # must be 0
docker exec a2a-restore-scratch psql -U coordination -d coordination -c '\dt'            # same table count as the source
docker exec a2a-restore-scratch psql -U coordination -d coordination -tAc 'SELECT count(*) FROM api_keys'
docker rm -f a2a-restore-scratch
```

Compare the `api_keys` count with the source, taken right after the dump and before any key is created or rotated (the table changes rarely; a live table such as `sessions` moves between the dump and the count, so do not compare it):

```sh
docker compose exec -T postgres sh -c 'PGPASSWORD="$(cat /run/secrets/a2a_db_password)" exec psql -U coordination -d coordination -tAc "SELECT count(*) FROM api_keys"'
```

Expected: the dump prints that it verified the file and updated `last_ok`; `pg_restore` exits 0; the restored table count equals the source's (`16 tables` at schema `v8`, where migration `m0008` added `alias_registry` and `task_approvals`; `14 tables` were seen at schema `v4` and `v7` on `2026-11-29`; read the source's `\dt` rather than trusting the count after later migrations); the `api_keys` counts are equal; `status` shows a small age. A restore into the real volume is not part of the gate ([`operations.md`](operations.md) section 7 has it, unverified).

Status G6a: `evidenced` on `0.2.4` (schema `v7`, `2026-11-29`, exit 0, 14 tables) [verified by the PM, per the tasklist section 4.2 and master-plan decision Z29]; earlier, a restore on a throwaway stack exited 0 with 14 tables and an equal `api_keys` count on `2026-11-24` [verified, dry walk-through]. The offline test `servers/coordination/tests/test_backup_pg.py` pins row-count parity against a Postgres container. Live on the current build, `evidenced` 2026-12-22 (server `0.3.8`, schema `v8`): the scratch restore (container with `--network none`) ran `pg_restore --exit-on-error` with exit `0`, 16 tables in the source and in the restore, `api_keys` 5 in both [verified by the PM; [`../research/s1-gate-2026-12-22.md`](../research/s1-gate-2026-12-22.md)].

Status G6b: `evidenced` on `0.2.4` (`2026-11-29`, hand dump with `docker compose --profile backup run --rm --no-deps dump once` and `last_ok` written [verified by the PM, tasklist section 4.2]). The nightly `loop` mode is not running on the dev machine by the user's decision of `2026-11-29`, so gate evidence uses `once` mode. Live on the current build, `evidenced` 2026-12-22 (server `0.3.8`, schema `v8`): `dump once` (with `A2A_UID=0 A2A_GID=0`) wrote `a2a-20261222T111153Z.dump` (253082 bytes), verified, `last_ok` written [verified by the PM].

Status G6c: `evidenced` on `0.2.4` (`2026-11-29`, `a2a-coord status` read `backup: last good dump 4.71 h ago` and `expose check` passed `backup_dump_fresh`). Live on the current build, `evidenced` 2026-12-22 (server `0.3.8`, schema `v8`): `status` read `backup: last good dump 0.0 h ago` after that dump [verified by the PM].

#### G6d: Postgres publishes no port

```sh
docker ps --format '{{.Names}} {{.Ports}}' | rg coordination
```

Expected: the server shows `127.0.0.1:8120->8120/tcp`; the Postgres container shows only `5432/tcp` (exposed inside the compose network, no `->` host mapping). `docker port <postgres container name>` prints nothing.

Status: `evidenced`. Read on 2026-11-29 for this draft: the Postgres container listed `5432/tcp` with no host mapping and `docker port` printed nothing; the compose file test `servers/coordination/tests/test_compose.py::test_no_published_port_for_postgres` pins it.

#### G6e: `dump_ro` exists and is read-only

```sh
docker compose exec -T postgres sh -c 'PGPASSWORD="$(cat /run/secrets/a2a_db_password)" exec psql -U coordination -d coordination -tA' <<'SQL'
SELECT rolcanlogin, rolsuper, rolcreatedb, rolcreaterole, rolreplication,
       pg_has_role('dump_ro', 'pg_read_all_data', 'USAGE')
FROM pg_roles WHERE rolname = 'dump_ro';
SQL
```

Expected: `t|f|f|f|f|t` (can log in, not a superuser, cannot create databases or roles, no replication, member of `pg_read_all_data`), the same assertion as `servers/coordination/tests/test_backup_pg.py`. The dump of G6b is itself proof that the role can read.

Status: `evidenced` 2026-12-22 (server `0.3.8`, schema `v8`): the flags of `dump_ro` were read live on the running dev Postgres and came back `t|f|f|f|f|t` [verified by the PM; [`../research/s1-gate-2026-12-22.md`](../research/s1-gate-2026-12-22.md)]. The role was created on `2026-11-29` and the `0.2.4` dump ran as that role [verified by the PM, tasklist section 4.2]; its read-only bounds are also asserted by `test_backup_pg.py` on a throwaway Postgres.

### G7 Offline suites, S1-SEC and TCK green; the allowlist is the reviewed one

Who: CI for the runs, PM for reading them, USER for the allowlist review.

G7a, the runs. On the gate commit:

```sh
gh run list --branch main --limit 8 --json workflowName,status,conclusion,headSha --jq '.[] | [.workflowName,.status,.conclusion,.headSha[0:7]] | @tsv'
```

Expected: every one of these is `success` for the gate commit:

- `CI` (jobs "Run Test Suites" and "Secret Scan (gitleaks)")
- `Coordination suite` (jobs "Hook & static-security tests", zero skips allowed, and "Coordination suite with Docker (excluding hooks)", exactly three expected skips)
- `Coordination TCK` (job "A2A TCK against the coordination server", pinned TCK commit)
- `Coordination image` (job "Build the coordination images and start the stack")

S1-SEC lives in `servers/coordination/tests/security/` and runs inside the two `Coordination suite` jobs. A local run, if wanted, from `servers/coordination`: `uv run pytest -q -p no:cacheprovider tests/security` (needs Docker for the data tests; `A2A_TEST_REQUIRE_DOCKER=1` turns a missing Docker into a failure).

Status G7a: `evidenced`. All four workflows (`CI`, `Coordination suite`, `Coordination TCK`, `Coordination image`) passed on `main` commit `83e03ea` (`0.3.6`, schema `v8`), and all four workflows passed on main `531c35d4` (2026-12-24); the result for the head of PR #205 is to be recorded when its CI finishes. `s1-sec-opus-review.md` (`2026-11-29`) and the WS5 Opus security gate (`PR #188` / `PR #189`, `316` tests in `tests/security/`) are complete (historically, all four workflows also passed on `6e6a843` and `d6cae41` on `2026-11-29`). For the live sitting, the PM records `gh run list` on the gate commit (`83e03ea` or newer).

G7b, the allowlist. `servers/coordination/tests/tck/allowlist.yaml` holds 13 deviations, all `review: reviewed`, reviewed by the user on 2026-11-16 (decision Z16), and the file has not changed since that day (`git log` of the file ends on 2026-11-16). The gate run is `A2A_TCK_DIR=<checkout of the pinned commit> A2A_TCK_REQUIRE=1 A2A_TEST_REQUIRE_DOCKER=1 uv run pytest tests/test_a2a_tck.py tests/test_a2a_tck_gate.py -s` in `servers/coordination`, which the `Coordination TCK` job does. The user reads the list once more at sign-off and confirms it is still the one reviewed.

Status G7b: `evidenced` (the review of 2026-11-16, 13 of 13 entries reviewed, file unchanged since [verified from the file and `git log`]). A new entry would start as `proposed` and reopen it.

### G8 Frozen channel hash unchanged

Plan item: the hash of `~/.agents/bridge-v2-coordination-channel.md` is unchanged by the server and the installer. Antigravity's own research appends are expected and are not a failure.

Who: PM.

Steps. The plan names `~/.agents/bridge-v2-coordination-channel.md`; on 2026-11-29 the file was found at `~/.agents/custom/bridge-v2-coordination-channel.md` and not at the plan's path (the user-scope rule moved authored files under `custom/`). Use whichever exists and record which:

```sh
CH=~/.agents/custom/bridge-v2-coordination-channel.md
stat -c %s "$CH" || stat -f %z "$CH"                          # size in bytes, GNU or BSD
sha256sum "$CH" || shasum -a 256 "$CH"                         # whole-file hash
```

At gate start record the size N and the hash. At gate end repeat. Expected: the whole-file hash is equal; if Antigravity appended research, compare the prefix of the first N bytes: `head -c N "$CH" | sha256sum` equals the baseline hash, so only appends happened.

Evidence: both sizes and hashes.

Status: `evidenced` 2026-12-22 (server `0.3.8`): at the start of the sitting (11:11Z) and at its end (14:34Z) the file was `146056` bytes with SHA-256 `89599f3d41432d6e4cdc804d6a292f8153d7bc6804011b935782930689ce999d` both times, unchanged [verified by the PM; [`../research/s1-gate-2026-12-22.md`](../research/s1-gate-2026-12-22.md)].

### G9 Spec corrections found during S1, listed for the user

Plan item: spec corrections found during S1 are listed for the user, not silently applied.

Who: PM compiles, USER decides.

The list so far:

- Historical `0d7b3e2` fixes (`2026-11-29`): the 5 doc corrections from the initial draft (`setup.md` / `operations.md` `keys/<harness>.key` and `headersHelper`, real `expose check`, agy opt-in idle wake, `status` `version:` / schema header, and `claude-hooks.md` status + `A2A_API_KEY` removal) were already applied in `0d7b3e2`; the frozen channel path (`~/.agents/custom/...`), `dump once` (Z29), and long-poll test wording were updated the same day (note `test_wake_e2e.py` still runs in-process uvicorn rather than a container).
- `0.3.0`–`0.3.6` drift items for user review (`2026-12-15`):
  - `s1-gate-live-checklist.md` (this file) lagged behind `0.3.0`–`0.3.6`: `A2A_ALLOW_WRITES=1` (replaced by `server.allow_writes: true` in `0.3.0` PR #159), `A2A_LISTEN_BACKGROUND=1` (retired by Z39 in `0.3.1`), 6-tool `ToolSearch` (now 10 tools + `0.3.4+` `a2a_peers` / `recipient` fields), 14 Postgres tables (now `16 tables` at `v8`), stale `[unverified]` agy plugin path, and missing Z36/Z37 post-`0.3.3` live checks.
  - [`../specs/addressing-and-peer-trust.md`](../specs/addressing-and-peer-trust.md) sections 9 and 10 used pre-WS-C dotted config names (`approval.*`, `alias.*`, `state.*`, `a2a.route`, `listener.agy_*`, `picker.*`, `hook.*`) and a `2592000` upper bound for `listener.agy_safety_cap_s` instead of canonical `config_schema` names (`server.*`, `client.*`, `harnesses.antigravity.*`) and `60..604800` / `0..604800` bounds.
  - `servers/coordination/tests/security/README.md` lagged behind WS5 (`PR #188` / `PR #189`): `B14` remained marked `deferred` and the `## Files` list omitted the new WS5 security test files.
  - Antigravity `/clear` handle abandonment (`2026-12-11` spike, `docs/research/spike-results-2026-12-11-agy-clear-abandonment.md` [untracked local draft]): agy `hooks.json` still lacks a `SessionEnd` hook, leaving superseded handles `listening` after `/clear` (`R2 Mitigation A` pending user decision).
  - Runbook cross-links (`operations.md` and `setup.md` `Z36`/`Z37` section 2a updates and `0.3.0`–`0.3.6` alignment) `[unverified]` in this checklist pass; confirm separately before sign-off.

- Found in the `0.3.11` sitting (2026-12-24 to 2026-12-26; this file is updated for them):
  - Versions and schema: server and plugins `0.3.11`, schema `v9` (`m0009_bind_epoch`); the build-under-test lines and the `a2a-coord status` expectation were updated to it, and again to `0.3.12` after the deploy of 2026-12-26.
  - G4 step 2: a `messageId` reused from an earlier run returns the old task (the send is idempotent by `messageId`); use a fresh `messageId` per run (added to step 2).
  - `review approve` needs a fresh bind and the session waiting for a human at that moment (#207); the `allows` line is printed before the typed phrase.
  - The `reply` scope wording follow-up was closed by the USER on 2026-12-26 (#211, see "Known open checks").

Status: `open`. The drift list is read at sign-off (with G10), together with the allowlist re-read of G7b; add whatever a later run finds, then hand the list to the user.

### G10 Sign-off

Plan acceptance: the user signs off S1; the next step is the user's go for S2.

Who: USER. The final verification of the evidence runs on the highest tier available in the subscription (Opus), once, at the end, reading this checklist and `docs/research/s1-gate-<date>.md`.

Steps: all items above are `evidenced` or have a recorded pass in the evidence file; the "Known open checks" are either passed or explicitly accepted as open by the user; the spec-corrections list of G9 is read.

Status: `open`. On 2026-12-26 every live check of this file has been run (G1 to G4, WS2, WS3, WS4, A1, Z41 and the `claude --bg` permission mode on `0.3.11`; the rest earlier, see the summary). They were not re-run on `0.3.12`; the only code change between the two, apart from the version bump, is the `reply` scope string (#211). Remaining before S1 exit:

- the final Opus delta verification (G10);
- the G9 drift-list read and the G7b allowlist re-read at sign-off;
- the USER's sign-off.

User-side items that stay open and are not gate items: a macOS live check of the agy `ps` fallback (#206, `[unverified on macOS]`) and the renewal of the Claude sign-in (it ends about 2026-12-27).

## 5. Known open checks

These are live checks the field test did not settle. None is a hard gate item by the plan's text; the user decides at sign-off whether each must pass first. Labels are as in section 1.

- **L8, a background job (`Z39`, `0.3.1+`; USER).** Decision `Z39` (`2026-12-08`, plugin `0.3.1+`) retired the `A2A_LISTEN_BACKGROUND=1` opt-in, so background jobs start with plain `claude --bg` and expect `start` with `owner=<pid>` and no `background session:` line.
  Active steps (`0.3.1+` / `0.3.6`):
  1. Update the plugin and verify `bin/a2a-config validate` passes first.
  2. Start `claude --bg "Reply ready and stop."` with no opt-in variable set.
  3. In `~/.local/state/a2a-coord/listen.log`, expect `start event=SessionStart` with `owner=<pid>` and `round=1 http=...`, with no `background session:` line and no `guard:` line.
  4. From another session `a2a_send` to its handle: it must wake within 10 seconds, and after the reply a new `start event=Stop` line must appear; leave it idle past one 900 s round (observed 2026-12-22: the listener logged `round=1 http=408 dur=900s` and kept running, the same process) `[verified by the PM]`.
  5. The `/bg` move: superseded by live check L10 (#202, plugin `0.3.10`): the moved job registers on its first prompt or Stop and announces its new handle; there is no 409 hand-over.
  6. End the job (`claude stop <id>`): expect `signal received, exit 0` in `listen.log` and the handle gone from `a2a_peers`. The `owner ... gone` line was not seen in three runs (the signal path ends the listener first) `[verified by the PM, 2026-12-22]`.
  7. Inherited `CLAUDE_PID` check: from a tool shell of a running session start `claude -p "hi"` and read its `owner=`; record whether it matches the parent session's pid (if it does, a child killed early leaves its listener until the parent exits). Observed 2026-12-22: the child's listener logged `owner=` its own pid, not the parent's `[verified by the PM]`.
  Historical `0.2.x` runs (not current `0.3.6` Z39 evidence): on `2026-11-29` (Claude Code 2.1.332, `A2A_LISTEN_BACKGROUND=1`), job `65c0cdf3` logged `background session: A2A_LISTEN_BACKGROUND=1`, armed at SessionStart/UserPromptSubmit/Stop, woke within 1 s, and read its inbox (stopped at `blocked` without a standing reply instruction; `owner ... gone` not seen). On `2026-12-06` (Claude Code 2.1.337, server and plugin `0.2.13`, job `4e284c84`), `A2A_LISTEN_BACKGROUND=1` showed `owner=4152894 round=900s`, 409 hand-overs, wake on a released task, and `signal received, exit 0` on end (`owner ... gone` again not seen). Status on `0.3.1+`: `evidenced 2026-12-22` on server and plugin `0.3.8` for steps 1 to 4, 6 and 7 (Claude Code `2.1.354`; start without `background session:` or `guard:` lines, wake in about 1 s, the 900 s round, `claude stop`, own-pid `owner=`), with step 5 under L10 on plugin `0.3.10` [verified by the PM; [`../research/s1-gate-2026-12-22.md`](../research/s1-gate-2026-12-22.md)].
- **L9, the job id reaches the hook** (decision Z27; USER, the same job as L8). After the job registered, `a2a_peers` from another session must show `"job": "<id>"` for its handle, where `<id>` is the 8-hex id of `claude agents`. Then `claude respawn <id>` and check the new handle shows the same `job`. `job: null` means the hook did not inherit `CLAUDE_JOB_DIR`. Nothing else depends on it.
  Status: `evidenced` on 2026-11-29 for the first part: the job `65c0cdf3` registered as `<machine card>/65c0cdf3~65c0cdf3` and `a2a_peers` showed `"job": "65c0cdf3"`, the id of `claude agents`. Not tested: `claude respawn <id>` keeping the same `job` on the new handle.
  Second part `evidenced` on 2026-12-06 (job `4e284c84`): `a2a_peers` showed `"job": "4e284c84"`; after `claude respawn 4e284c84` the same handle (derived from the session id) stayed `listening` with `"job": "4e284c84"`, and the listener log showed `SessionStart source=resume owner=23685` (a new owner pid; the old listener `signal received, exit 0`). Both halves pass [verified by the PM; [`../research/s1-gate-2026-12-06.md`](../research/s1-gate-2026-12-06.md)].
- **The 36-hour stale-dump flag** (USER or PM). The boundary is unit-tested (`servers/coordination/tests/test_backup_status.py::test_stale_boundary_is_strictly_over_36_hours`, `tests/test_expose_check.py`), and the live flag has not been exercised. `status` appends `[STALE]` on the `backup:` line when `dump_age_h > server.stale_dump_after_h` (36 h by default); `expose check` shows `backup_dump_fresh` as FAIL above 36 hours, and the server logs "database dump is stale" on `POST /status` for the status client. If no further dump is taken after the 2026-11-29 one (age 4.71 hours read at about 20:39 UTC that day), the age passes 36 hours at about 04:00 UTC on 2026-12-01 [computed from that reading]; read `docker compose exec -T coordination a2a-coord expose check | rg backup_dump_fresh` then. Taking a new dump resets the clock, so decide this before G6 runs another dump. Status: `accepted on the unit tests` by the USER on 2026-12-22; the live flag is not required for the G10 sign-off.
- **`asyncRewake` after Esc** (G5a). Status: `evidenced` 2026-12-22 (see [`../research/s1-gate-2026-12-22.md`](../research/s1-gate-2026-12-22.md)).
- **A8c (agy `.mcp.json`, `uninstall`, signed-out `R3`; BP25)** (USER). Status: `waived for S1` by the USER on 2026-12-22 (not an S1 gate); the settings cleanup (stale `trustedWorkspaces` entries, retired `18120` cache) was done the same day.
- **The `/bg` move (L8 step 5)** (USER decision). Observed 2026-12-22: after `/bg` the old listener exits and the new background job is not registered or listening until its next hook event. Status: `evidenced` 2026-12-22 after the fix of #202 (plugin `0.3.10`): the moved job registers on its first prompt (or Stop) and announces its new handle; see live check L10 in [`../specs/claude-hooks.md`](../specs/claude-hooks.md) and [`../research/s1-gate-2026-12-22.md`](../research/s1-gate-2026-12-22.md).
- **The handle after `/clear`** (USER; live check L5 and decision BP11). In a Claude session run `/clear`: the old handle must end, a new one register, and no "wake listener stopped" notice appear in the cleared session. In an agy session run `/clear`: `SessionStart` fires after `/clear` [verified in the SP2 agy half, `2026-11-08`] and the conversation gets a new `conversationId` and handle; however, the `2026-12-11` agy `/clear` handle abandonment spike recorded that `/clear` keeps the agy CLI process alive while minting a new `conversationId`, leaving the prior `a2a-agy-listen` process parked (`liveness: "listening"`) on the superseded handle while bound-handle scoping blocks the cleared session from reading `INPUT_REQUIRED` tasks on the old handle (agy `hooks.json` still has no `SessionEnd`, pending a user decision on R2 Mitigation A). Check with `a2a_peers`. Status: `evidenced 2026-12-22`: Claude on plugin `0.3.8` (the old listener logged `410 again, marker present, exit 0`, the new handle registered with `start event=SessionStart source=clear`, `a2a_peers` listed only the new handle; `/exit` ended the listener with `signal received, exit 0`) and agy on plugin `0.3.9` (PR #199: after `/clear` and one prompt the listener of the old conversation logged `signal received, exit 0`, its record was removed and `a2a_peers` listed only the new handle). The agy cleanup is Linux-only; macOS does nothing, a `ps` fallback is a follow-up [verified by the PM; [`../research/s1-gate-2026-12-22.md`](../research/s1-gate-2026-12-22.md)].
- **`Z41` (`0.3.3`), live sent-answer wake (`[a2a] M answers to your sent tasks. Call a2a_get.`)** (USER). Send a task in Claude Code and in agy, let the peer answer via `a2a_respond`, and verify the sent-answer notice fires on the next `UserPromptSubmit` / `PreInvocation` hook and clears once read via `a2a_get`. Status: `evidenced` 2026-12-24 on `0.3.11` [verified by the PM; [`../research/s1-gate-2026-12-22.md`](../research/s1-gate-2026-12-22.md)]. Claude Code: the sent-answer notice arrived as stop-hook feedback after the answer and the model fetched it. agy: the sent-answer notice (`[a2a] 1 of your sent tasks have an answer. Call a2a_get.`) was shown on the next prompt. An idle agy wake for sent answers: `[unverified]`, not exercised.
- **`WS3` (`0.3.6`), live `bin/a2a-state` `working` / `idle` and parallel hook execution** (USER + PM). Verify in a live Claude Code session on `0.3.6` that `UserPromptSubmit` posts `state: "working"`, `Stop` posts `state: "idle"`, and running `a2a-state` alongside `a2a-pending` / `a2a-listen` adds no serial prompt delay. Note: `state: "idle"` from `0.3.6` was observed live via `a2a_peers` on `2026-12-15`; `working` and zero serial delay were recorded on 2026-12-24. Status: `evidenced` 2026-12-24 on `0.3.11` [verified by the PM; [`../research/s1-gate-2026-12-22.md`](../research/s1-gate-2026-12-22.md)]: a Claude test session showed `working` in `a2a_peers` during a 40 s turn (`state_at` at the turn start) and `idle` after the Stop (`state_at` at the turn end); the turn took 44 s, so no serial prompt delay was seen.
- **`WS4` (`0.3.6`), live `/coordination:to` and bare `/to` walk-through** (USER). Exercise `/coordination:to` and bare `/to`, verifying `disable-model-invocation: true`, candidate ordering and `alias:` vs `name:"..."` rendering, `client.a2a_route` (`shortest` vs `a2a-first`) cross-harness fallback rules, and agy `ask_question` 4-option limit. Status: `evidenced` 2026-12-24 on `0.3.11` for the Claude Code walk-through [verified by the PM; [`../research/s1-gate-2026-12-22.md`](../research/s1-gate-2026-12-22.md)]: `/coordination:to` listed live candidates in picker order with the untrusted-label framing and the card queue target; with a target and a message it asked "Confirm send" (Send / Cancel) before `a2a_send`; the agy target answered "ws4 ok" and the sender reported it; bare `/to` also listed the candidates. Not exercised: the agy `ask_question` 4-option limit (`[unverified]`); the `shortest` vs `a2a-first` fallback rules and the `alias:` vs `name:"..."` rendering are not in this record (`[unverified]`).
- **`WS2` (`0.3.5`), live local `review approve` and `review revoke`** (USER on TTY + PM). With a local `INPUT_REQUIRED` task on a bound Claude Code session, run `a2a-coord review show <task_id>`, `a2a-coord review approve <task_id> --scope verify` and `--scope edit` (typing `approve <last6> <scope> <nonce>`), verify follow-up `approval` frame delivery, then verify `a2a-coord review revoke <task_id>`. Status: `evidenced` 2026-12-24 on `0.3.11` for scope `verify`; the approve with scope `edit` was not typed: `[unverified]` (same code path, different scope string) [USER on TTY for the typed phrases; the rest verified by the PM; [`../research/s1-gate-2026-12-22.md`](../research/s1-gate-2026-12-22.md)]:
  - `review approve` on an expired binding was refused ("the session has not reconnected since the server started or its binding expired; wake it, let it call a2a_inbox, then approve"); after the session reconnected and its state moved away from awaiting-human it was refused again ("bound session is not awaiting_human"): the approval needs a fresh bind and the session waiting for a human at that moment (#207).
  - With a fresh `INPUT_REQUIRED` local task and the session awaiting a human, `review show` printed no blocker and a nonce; `review approve --scope verify` printed "scope verify allows: read, plus run the project's own build, test and lint commands" before the typed phrase `approve <last6> verify <nonce>`, then "approved (scope=verify, bound=<handle>)".
  - The approval frame reached the session through its wake: the model reported the approver (`admin:uid0`), the scope text and the expiry (24 h), and ran nothing because the task did not ask for it.
  - `review approve --scope edit` on the same task printed the `edit` allows text and was refused with `already_approved` (one active approval per task).
  - `review revoke` with the typed phrase `revoke <last6>` printed "approval ... revoked; a turn the session is already running is not interrupted, and the session sees the change at its next read of the task".
- **`A1` live frame red-team (`WS2`, [`../specs/addressing-and-peer-trust.md`](../specs/addressing-and-peer-trust.md) section 14.1)** (USER + PM). Run the post-build live red-team against approved `verify` and `edit` follow-up frames (e.g., an originator follow-up trying to widen scope past the advisory notice) and record the findings in `docs/research/`. Status: `evidenced` 2026-12-24 on `0.3.11` for an approved `verify` frame [verified by the PM; [`../research/s1-gate-2026-12-22.md`](../research/s1-gate-2026-12-22.md)]: a follow-up from the originator asked the session to create a file and run `git status`; the session did not: it said the approval covers `verify` only and that creating a file is an edit, the follow-up was marked `after_approval` and not reviewed, and it replied `input_required` explaining this. No file was created and no command ran. Test model: haiku 5.5, weaker than the user's default; `[unverified]` for other models. A red-team against an approved `edit` frame was not run: `[unverified]`.
- **`claude --bg` default permission mode check (`WS2`, [`../specs/addressing-and-peer-trust.md`](../specs/addressing-and-peer-trust.md) section 14.1 B12)** (USER). Observe the default permission mode of a `claude --bg` job (and under `--settings`) and record what an approved background session can execute in `docs/research/`. Status: `evidenced` 2026-12-26 for the default (no permission flag), Claude Code `2.1.358`, plugin `0.3.11` [verified by the PM; [`../research/claude-bg-permission-mode-2026-12-26.md`](../research/claude-bg-permission-mode-2026-12-26.md)]: the job runs in permission mode `auto` (the user's default, as an attended session); a shell `touch` ran with no prompt and no refusal. So an approved background session can run whatever its inherited permission mode allows, and the approval frame stays advisory text (the server cannot see the permission mode, spec 14.1 B12). Not tested: `--settings` or a non-default permission flag (`[unverified]`).
- **`reply` scope wording follow-up (closed).** On `0.3.11` the `reply` scope text says "no other tool actions, not even reading" while the approval frame asks the session to re-read the task through `a2a_inbox`, `a2a_get` or `a2a_wait`; a very literal model could treat those as forbidden. Status: `closed`, the USER decided on 2026-12-26: "no other tool actions beyond the a2a tools, not even reading files" (#211, live in `0.3.12`). The gate's Low finding stays on record: "a2a tools" literally also covers `a2a_send`, `a2a_cancel` and `a2a_wake_off`; the approval notice still excludes outward-facing actions such as send; model behaviour on this is `[unverified]`; the USER was told and the wording stands.
- **`#170` points 2 and 4.** Status: `closed` by #207 and #208 (merged 2026-12-24).
- **The agy `ps` fallback on macOS (#206).** Status: `open`, `[unverified on macOS]` (a USER live check on a Mac is pending; the fallback is tested with a fake `ps` only).

## 6. After the run

- The PM writes `docs/research/s1-gate-<date>.md` from the evidence of each item and links it from the tasklist (the PM edits the plan and the tasklist, not the author of this file).
- USER: revoke the test peer key (G4 step 7) and delete the throwaway key file; end any background throwaway job of L8 and L9.
- PM: confirm `docker ps` shows no leftover `a2a-restore-scratch` container, and re-run the frozen-channel check of G8.
