# S1-GATE live checklist

Stream S1-GATE of the master plan ([`../plans/master-plan.md`](../plans/master-plan.md), section "S1-GATE": the checklist, all items must hold; acceptance: the user signs off S1, and the next step is the user's go for S2). This is the runnable form of that checklist, the "live checklist in `docs/`" that the S1-TEST acceptance asks for. It is a draft prepared on 2026-11-29 for the PM and the user to review; nothing in it was run by its author except the read-only observations marked below.

Build under test: drafted against server and plugin 0.2.4 (deployed locally on 2026-11-29, container recreated, schema v7, `main` at `613d34f`) [reported by the tasklist; the server version, schema and dump age were read again on 2026-11-29 with `a2a-coord status`, read-only]. The live sitting of 2026-12-06 ran on server and plugin 0.2.13 (schema v7, `main` at `f36cd5b`, Claude Code 2.1.337); each item's status line names the build it was evidenced on.

## 1. How to use this file

Decisions of 2026-11-29 that shape the run (master plan 12.3, Z31 to Z34):

- **G4 is rerun on 0.2.4 in one sitting** (Z31; run on 0.2.13 on 2026-12-06, [`../research/s1-gate-2026-12-06.md`](../research/s1-gate-2026-12-06.md)): the user types the three TTY commands, the PM scripts the rest with the standalone test peer (Z34, once it is on `main`; until then the `curl` steps below), and the evidence goes into `docs/research/s1-gate-<date>.md`. The runs of 2026-11-17 and 2026-11-21 are not gate evidence.
- **L8 and L9 run in the same sitting** with one background job started with `A2A_LISTEN_BACKGROUND=1` (Z32). Their result is recorded; neither blocks the sign-off.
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
| G0 | Preconditions and baselines | PM | open |
| G1 | Task round trip, both directions | USER | evidenced |
| G2a | Idle Claude Code session woken | USER | evidenced |
| G2b | agy sees the pending count at its next model call | USER | evidenced |
| G3 | No key and wrong-scope key refused on loopback | PM | evidenced |
| G4 | Quarantine and `a2a-coord review` end to end | USER (PM prepares) | evidenced |
| G5a | `asyncRewake` re-arm after Esc | USER | open |
| G5b | GUI-launched Claude Code (D34, D39) | USER | open |
| G6a | `pg_restore` of a `-Fc` dump into a scratch Postgres | PM | evidenced |
| G6b | Dump sidecar wrote a dated dump and `last_ok` | PM | evidenced |
| G6c | `dump_age_h` shows in `status` | PM | evidenced |
| G6d | Postgres publishes no port | PM | evidenced |
| G6e | `dump_ro` exists and is read-only | PM | open |
| G7a | Offline suites, S1-SEC and TCK green | CI | evidenced |
| G7b | TCK deviation allowlist reviewed by the user | USER | evidenced |
| G8 | Frozen channel hash unchanged | PM | open |
| G9 | Spec corrections listed for the user | PM | open |
| G10 | Sign-off | USER | open |

## 3. G0 Preconditions and baselines

Who: PM (USER for the versions of the harnesses). Status: `open`, a few minutes before anything else.

1. The stack is up and the install is healthy:

   ```sh
   docker compose ps                                              # postgres and coordination "healthy"
   curl -fsS http://127.0.0.1:8120/healthz                        # {"ok":true}
   docker compose exec -T coordination a2a-coord status | head -3 # first line: version: coordination 0.2.4
   bin/a2a-doctor                                                 # ends "0 FAIL"; a WARN is read, not ignored
   ```

2. The MCP write tools are on (`a2a_send`, `a2a_respond`, `a2a_cancel` are registered only with `A2A_ALLOW_WRITES=1`, [`../specs/mcp.md`](../specs/mcp.md)): in a Claude session `a2a_send` is listed. A session sent and answered tasks in the field test, so they are on [reported].
3. Record the versions in the evidence file:
   - `claude --version`, and `claude plugin list` for the `coordination` version.
   - `agy --version`, and the installed agy plugin version: `jq -r .version ~/.gemini/config/plugins/coordination/plugin.json` [unverified: the installed path is the one the specs name for a user-level plugin].
   - The commit under test: `git rev-parse --short HEAD` in the checkout, and the server version line of `status`.
4. Record the frozen-channel baseline now, see G8.
5. Both harnesses are attended sessions started by the user from a shell, with the plugin installed from `main`. A background job is not used here (see "Known open checks").

## 4. Items

### G1 Task round trip, both directions

Plan item: task round trip in both directions between a live Claude Code session and a live agy session (A sends, B reads with `a2a_inbox`, B answers with `a2a_respond`, A reads with `a2a_get`; then reversed).

Who: USER. The PM may read `a2a-coord status` counters beside it, read-only.

Steps, Claude Code to agy:

1. In the Claude session, load the tools once (the `a2a_*` tools are deferred tools in Claude Code, so a direct call fails until their schemas are loaded): ToolSearch with `select:mcp__plugin_coordination_a2a-coord__a2a_hello,mcp__plugin_coordination_a2a-coord__a2a_inbox,mcp__plugin_coordination_a2a-coord__a2a_peers,mcp__plugin_coordination_a2a-coord__a2a_send,mcp__plugin_coordination_a2a-coord__a2a_respond,mcp__plugin_coordination_a2a-coord__a2a_get`.
2. `a2a_peers`: find the agy session handle (`antigravity@<machine>/<name>~<sid8>`) and note its liveness.
3. `a2a_send` with `to` set to that handle and `text` "G1 ping from Claude Code, please answer with a2a_respond state completed". Expected result: `task_id`, `state` SUBMITTED, and `delivery`.
4. In the agy session, the pending count appears at its next model call (see G2b). Call `a2a_inbox`: the task is listed inside the untrusted-data frame with a server-derived origin. Call `a2a_respond` with that `task_id`, `state` `completed` and a short text.
5. In the Claude session, the next prompt shows `[a2a] 1 of your sent tasks have an answer. Call a2a_get.` (decision Z25; not yet seen in a live session [unverified], so record whether it appeared). Call `a2a_get` with the `task_id`: state COMPLETED and the answer text, in the untrusted frame.

Steps, agy to Claude Code: the same with the roles swapped. The Claude session reads with `a2a_inbox` and answers with `a2a_respond`; the agy session reads with `a2a_get`.

Expected: both directions complete. No task text appears in any hook line, only counts. The wake text is the constant stub.

Evidence: the two `task_id`s, the states seen at each step, the timings of send and read, and the `status` counters before and after.

Status: `evidenced`. The field test of 2026-11-28 and 2026-11-29 showed Claude Code to agy and agy to Claude Code round trips, and an attended Claude session answered; the user verified agy messaging and wake [user-verified, field test, per [`../plans/master-tasklist.md`](../plans/master-tasklist.md) sections 1 and 4.2]. A formal run in the shape above, recorded in the evidence file, is what remains for the record.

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

Status: `evidenced` for the plan item. Pending count and `a2a_inbox` in agy worked in both directions in the field test, and agy-to-agy messaging and wake worked [user-verified, 2026-11-28; see the tasklist section 4.8 item 7]. The 4-of-5 trial and the sub-invocation conversation id question stay in the tasklist section 4.8 and do not block this item.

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

Status: `evidenced` on 2026-12-06 against the running dev stack (server and plugin 0.2.13, schema v7): `401` for every keyless and unknown-key request, `403` for the `remote-peer` key (key id `a5922a89`) on `/sessions`, `/wake/pending` and `POST /mcp`, `/healthz` open [verified by the PM; [`../research/s1-gate-2026-12-06.md`](../research/s1-gate-2026-12-06.md)]. Before that it was held by offline tests (`servers/coordination/tests/security/test_scopes_on_the_real_routes.py` runs every method of every route of the real app with no key, a `remote-peer` key and a `status-client` key, and `test_auth_middleware.py`); the unknown-key 401 was seen live in the dry walk-through of 2026-11-24 on a throwaway stack [verified, [`../research/s1-doc-dry-walkthrough-2026-11-24.md`](../research/s1-doc-dry-walkthrough-2026-11-24.md)]. Before 2026-12-06, no run against the running dev stack was recorded.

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

2. PM (or USER) sends a message as that peer over REST. The key goes to curl on stdin and is in no argument. The `A2A-Version: 1.0` header is required:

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

### G5a `asyncRewake` re-arm after Esc (D39, live check L3)

Plan item: `asyncRewake` on a `UserPromptSubmit` command hook re-arms the listener after Esc.

Who: USER.

Steps (from [`../specs/claude-hooks.md`](../specs/claude-hooks.md) section 9, L3):

1. In `live1` (attended, from a shell) send a prompt that runs about 60 seconds, for example "run `sleep 50` in the shell and then answer". Press Esc during the turn and leave the session idle.
2. Read `~/.local/state/a2a-coord/listen.log`: there must be a `start event=UserPromptSubmit` line for that prompt, and `a2a_peers` from another session must show `live1` as `listening`.
3. From `live2`, `a2a_send` to the handle of `live1`.

Expected: `live1` wakes within 10 seconds. A fail with no `UserPromptSubmit` start line means `asyncRewake` is not honoured on that hook, and the "not listening" flag branch of decision BP3 applies.

Evidence: the `listen.log` lines (they carry the session tag and no key) and the wake time.

Status: `open`. No run exists; the repository records `asyncRewake` as honoured in an exit-2 wake on `Stop` in a background session (a 21-second test on 2026-11-28 with Claude Code 2.1.332) but not on `UserPromptSubmit` after Esc [reported in the spec; the tasklist keeps this item among the user's live checks].

### G5b GUI-launched Claude Code (D34, D39)

Plan item: the GUI-launched Claude test for D34 passes. Since Z22 the key no longer comes from `A2A_API_KEY`: the hooks read `~/.config/a2a-coord/keys/claude-code.key` and the MCP entry gets its header from the plugin's `headersHelper` ([`../specs/harness-keys.md`](../specs/harness-keys.md) section 4.1). The test is therefore: does a Claude Code started without a shell environment register and bind?

Who: USER.

Steps:

1. Start Claude Code from the desktop launcher or an IDE extension, not from a shell, with the plugin installed.
2. In a second session, `a2a_peers`: the new session's handle is listed (the hooks registered it).
3. In the GUI session, load the tools and call `a2a_hello`: expected `bound: true`, no 401.

Expected: both pass with no variable exported anywhere.

Evidence: the handle, the `a2a_hello` result, the Claude Code version and how it was launched.

Status: `open`. A plugin `headersHelper` that read a key file delivered its header, and a real `a2a_hello` returned `bound: true` with no `A2A_API_KEY`, in Claude Code 2.1.331 on 2026-11-24 [verified, an experiment recorded in [`../specs/harness-keys.md`](../specs/harness-keys.md); not a GUI launch]. No GUI-launched session is recorded.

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

Expected: the dump prints that it verified the file and updated `last_ok`; `pg_restore` exits 0; the restored table count equals the source's (14 tables were seen at schema v4 and on 2026-11-29; read the source's `\dt` rather than trusting the number after later migrations); the `api_keys` counts are equal; `status` shows a small age. A restore into the real volume is not part of the gate ([`operations.md`](operations.md) section 7 has it, unverified).

Status G6a: `evidenced`. A scratch restore of a dump of the dev database passed (exit 0, 14 tables) on 2026-11-29 [verified by the PM, per the tasklist section 4.2 and master-plan decision Z29]; earlier, a restore on a throwaway stack exited 0 with 14 tables and an equal `api_keys` count on 2026-11-24 [verified, dry walk-through]. The offline test `servers/coordination/tests/test_backup_pg.py` pins row-count parity against a Postgres container. The row-count comparison on the live dump is not recorded for 2026-11-29: run it when the gate is recorded.

Status G6b: `evidenced`. One dump was taken by hand with `docker compose --profile backup run --rm --no-deps dump once` on 2026-11-29 and `last_ok` was written [verified by the PM, tasklist section 4.2]. The nightly `loop` mode is not running on the dev machine by the user's decision of 2026-11-29 (no nightly schedule is needed there), so the gate evidence is the `once` mode; whether that satisfies "the dump sidecar has written a dated dump" is the user's call.

Status G6c: `evidenced`. `a2a-coord status` on 2026-11-29 read `backup: last good dump 4.71 h ago` and `expose check` passed `backup_dump_fresh` (`dump_age_h: 4.71`), both read-only against the running container for this draft.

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

Status: `open`. The role exists on the dev stack (the user created the role and its secret and the dump ran as that role on 2026-11-29 [verified by the PM, tasklist section 4.2]); its read-only bounds are asserted by `test_backup_pg.py` on a throwaway Postgres, and no live query of the role's flags or an attempted write as `dump_ro` is recorded. [unverified: the exact query above was not run on the dev stack.]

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

Status G7a: `evidenced`. All four workflows were `success` on `6e6a843` and `d6cae41` (2026-11-29) and, on `613d34f`, `Coordination TCK`, `Coordination image` and `CI` were `success` while `Coordination suite` was still running when this draft read them [verified with `gh run list`, read-only]. Re-read on the gate commit. The adversarial review of S1-SEC by Opus is a separate stream item that the tasklist still lists beside "TEST full" in its W6 line (section 4.2); whether it is done is for the PM to confirm before sign-off. It is not a green-run item.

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

Status: `open`. No baseline hash is recorded in the repository (only the size, 146056 bytes, in an inventory of the channel files in the master plan, section 9). Record the baseline in G0.

### G9 Spec corrections found during S1, listed for the user

Plan item: spec corrections found during S1 are listed for the user, not silently applied.

Who: PM compiles, USER decides.

The list so far, from reading the documents for this draft. Update 2026-11-29: the docs audit (`0d7b3e2`) applied items 1 to 5; the frozen channel path, the long-poll wording and the dump sidecar wording were corrected in the plan the same day (the user's `/clarify` round settled the backup item as `dump once`, Z29):

- [`setup.md`](setup.md) sections 10, 11 and 12.1 and [`operations.md`](operations.md) sections 11 and 14 still describe the Claude key at `~/.config/a2a-coord/api-key`, an exported `A2A_API_KEY` and the agy key read from `mcp_config.json`. Since Z22 the keys are `~/.config/a2a-coord/keys/claude-code.key` and `keys/antigravity.key`, the Claude MCP header comes from `headersHelper`, and `A2A_API_KEY` is read by nothing ([`../specs/harness-keys.md`](../specs/harness-keys.md)).
- [`operations.md`](operations.md) sections 3, 13, 14, 16 and 17 and [`setup.md`](setup.md) section 2 call `a2a-coord expose check` a stub that exits 2. It is real since PR #127: an itemised PASS, FAIL and MANUAL report, observed read-only on 2026-11-29 (at stage `s1` it fails `public_url_https`, `rate_limits_and_guess_counter` and `public_listener_loopback`, as expected).
- [`operations.md`](operations.md) section 16 says agy has no idle wake. Decision Z23 (PR #128) added an opt-in idle wake ([`../specs/agy-hooks.md`](../specs/agy-hooks.md) section 11), and the README bullet "agy sessions are not woken while idle" needs the same note.
- [`operations.md`](operations.md) section 3 shows `schema: coordination v4` and no `version:` line; the live `status` prints a `version:` line, schema v7 and per-card session lists. The "14 tables at schema v4" remark in section 7 and in [`backup.md`](backup.md) is a version-dependent number.
- [`../specs/claude-hooks.md`](../specs/claude-hooks.md): the status line says the stream is "not on `main`" (it is merged as PR #94), and live check L4 still tests an exported `A2A_API_KEY` and its SessionStart warning; G5b above replaces it.
- The S1-GATE text of the master plan names `~/.agents/bridge-v2-coordination-channel.md`; the file is under `~/.agents/custom/` (G8).
- The S1-GATE text asks for "the dump sidecar (run with the `backup` profile) has written a dated dump"; decision Z29 settled on no nightly loop on the dev machine, so the evidence is the `once` mode (G6b).
- The S1-TEST text says long-poll tests run "against a real `uvicorn` in a container". They run against a real uvicorn in a thread of the test process, and in a real `python -m coordination` process for the SIGTERM case (`test_wake_e2e.py`); the container is only smoke-tested by the image job. Either the text or the test changes.

Status: `open`. Add whatever the live run finds, then hand the list to the user.

### G10 Sign-off

Plan acceptance: the user signs off S1; the next step is the user's go for S2.

Who: USER. The final verification of the evidence runs on the highest tier available in the subscription (Opus), once, at the end, reading this checklist and `docs/research/s1-gate-<date>.md`.

Steps: all items above are `evidenced` or have a recorded pass in the evidence file; the "Known open checks" are either passed or explicitly accepted as open by the user; the spec-corrections list of G9 is read.

Status: `open`.

## 5. Known open checks

These are live checks the field test did not settle. None is a hard gate item by the plan's text; the user decides at sign-off whether each must pass first. Labels are as in section 1.

- **L8, a background job with `A2A_LISTEN_BACKGROUND=1`** (decision Z24 and Z28; USER). **Z39 (2026-12-08, plugin 0.3.1): the opt-in is gone, so on 0.3.1 start a plain `claude --bg` job and expect `start` with `owner=<pid>` and no `background session:` line [unverified until run]; the text below is the 0.2.x procedure.** Does one background job have `CLAUDE_PID` and inherit the variable?
  1. `claude --bg --settings '{"env":{"A2A_LISTEN_BACKGROUND":"1"}}' "Reply ready and stop."` (the variable in that one job's settings: a variable set in the launching shell does not reach a background job's hooks, verified 2026-11-29).
  2. Read `~/.local/state/a2a-coord/listen.log`. A line `background session: A2A_LISTEN_BACKGROUND=1 ...` followed by `start event=SessionStart` and `round=1 http=...` means the job has a numeric owner pid and inherited the variable. A line `no numeric CLAUDE_PID or A2A_OWNER_PID` means the opt-in does nothing there.
  3. From another session `a2a_send` to its handle: it must wake within 10 seconds, and after the reply a new `start event=Stop` line must appear. End the job: the line `owner ... gone` appears and the session is `ended`.
  Status: `evidenced` on 2026-11-29 (Claude Code 2.1.332): the job logged `background session: A2A_LISTEN_BACKGROUND=1` with a numeric `owner`, armed the listener at SessionStart, UserPromptSubmit and Stop, registered and showed `listening`, and a task sent to the idle job woke it in the same second. The job read its inbox (two a2a calls) and then did NOT answer: by design it will not act on a request from another agent without its own user, so it showed `blocked` and asked [verified by the user with `claude attach`, 2026-11-29]; a job that must answer peers needs a standing instruction in its prompt. Not seen: the `owner ... gone` line on job end.
  Rerun on 2026-12-06 (Claude Code 2.1.337, server and plugin 0.2.13), job `4e284c84`: `background session: A2A_LISTEN_BACKGROUND=1`, `start event=SessionStart ... owner=4152894 round=900s`, later `UserPromptSubmit` and `Stop` starts, `a2a_peers` showed `listening`, and a held-then-released task woke it (G4 wake leg: the trigger was a release, not an `a2a_send` from another session, and the 10-second limit was not measured). The SessionStart and first `UserPromptSubmit` listeners ended with `409 superseded`, the expected hand-over, so the `round=1` line after SessionStart is a 409. Job end (12:44:37Z, after the L9 respawn; how the job was ended is not recorded): `signal received, exit 0`, 0 listeners parked, the ended-session count rose by one. The `owner ... gone` line was again not seen, because the signal ended the listener first. Pass except that line and the step 3 conditions [verified by the PM; [`../research/s1-gate-2026-12-06.md`](../research/s1-gate-2026-12-06.md)].
  **Steps on 0.3.1 (Z39, no opt-in) [unverified until run]:** (1) update the plugin and `bin/a2a-config validate` first; (2) `claude --bg "Reply ready and stop."` with nothing set; (3) in `listen.log` expect `start event=SessionStart` with `owner=<pid>` and `round=1 http=...`, and no `background session:` line and no `guard:` line; (4) from another session `a2a_send` to its handle: it must wake within 10 seconds, and after the reply a new `start event=Stop` line must appear (one real 900 s round: leave it idle past one round and see `round=2`); (5) the move test: start an attended session, arm it, then move it to the background (`/bg`) and send again: the listener of the new process must take over (the old one exits 409) [unverified: not run]; (6) end the job: `owner ... gone`, session `ended`; (7) **inherited `CLAUDE_PID`:** from a tool shell of a running session start `claude -p "hi"` and read its `owner=`: if it equals the parent session's pid, a child killed early leaves its listener until the parent exits (bounded only by the parent session's exit) [unverified: record what you see].
- **L9, the job id reaches the hook** (decision Z27; USER, the same job as L8). After the job registered, `a2a_peers` from another session must show `"job": "<id>"` for its handle, where `<id>` is the 8-hex id of `claude agents`. Then `claude respawn <id>` and check the new handle shows the same `job`. `job: null` means the hook did not inherit `CLAUDE_JOB_DIR`. Nothing else depends on it.
  Status: `evidenced` on 2026-11-29 for the first part: the job `65c0cdf3` registered as `<machine card>/65c0cdf3~65c0cdf3` and `a2a_peers` showed `"job": "65c0cdf3"`, the id of `claude agents`. Not tested: `claude respawn <id>` keeping the same `job` on the new handle.
  Second part `evidenced` on 2026-12-06 (job `4e284c84`): `a2a_peers` showed `"job": "4e284c84"`; after `claude respawn 4e284c84` the same handle (derived from the session id) stayed `listening` with `"job": "4e284c84"`, and the listener log showed `SessionStart source=resume owner=23685` (a new owner pid; the old listener `signal received, exit 0`). Both halves pass [verified by the PM; [`../research/s1-gate-2026-12-06.md`](../research/s1-gate-2026-12-06.md)].
- **The 36-hour stale-dump flag** (USER or PM). The boundary is unit-tested (`servers/coordination/tests/test_backup_status.py::test_stale_boundary_is_strictly_over_36_hours`, `tests/test_expose_check.py`), and the live flag has not been exercised. `status` does not flag a stale dump by itself; `expose check` shows `backup_dump_fresh` as FAIL above 36 hours, and the server logs "database dump is stale" on `POST /status` for the status client. If no further dump is taken after the 2026-11-29 one (age 4.71 hours read at about 20:39 UTC that day), the age passes 36 hours at about 04:00 UTC on 2026-12-01 [computed from that reading]; read `docker compose exec -T coordination a2a-coord expose check | rg backup_dump_fresh` then. Taking a new dump resets the clock, so decide this before G6 runs another dump. Status: `open`.
- **`asyncRewake` after Esc** (G5a). Status: `open`.
- **The handle after `/clear`** (USER; live check L5 and decision BP11). In a Claude session run `/clear`: the old handle must end, a new one register, and no "wake listener stopped" notice appear in the cleared session. In an agy session run `/clear`: `SessionStart` fires after `/clear` [verified in the SP2 agy half, 2026-11-08] and the conversation must get a handle; check with `a2a_peers`. Status: `open`.

## 6. After the run

- The PM writes `docs/research/s1-gate-<date>.md` from the evidence of each item and links it from the tasklist (the PM edits the plan and the tasklist, not the author of this file).
- USER: revoke the test peer key (G4 step 7) and delete the throwaway key file; end any background throwaway job of L8 and L9 and remove `A2A_LISTEN_BACKGROUND` from any settings file where it was set only for the test.
- PM: confirm `docker ps` shows no leftover `a2a-restore-scratch` container, and re-run the frozen-channel check of G8.
