# Operations runbook: run, back up, restore, rotate, stop

Stream S1-DOC of the master plan ([`../plans/master-plan.md`](../plans/master-plan.md), section "S1-DOC"). It assumes the stack from [`setup.md`](setup.md) is installed. The backup details (retention, failure behaviour, the second restic script text) are in [`backup.md`](backup.md); this runbook gives the procedure and links there instead of repeating the whole text.

Labels:

- **[verified 2026-11-24]** means the step was run in the dry walk-through ([`../research/s1-doc-dry-walkthrough-2026-11-24.md`](../research/s1-doc-dry-walkthrough-2026-11-24.md)) on a throwaway stack and the output was read.
- **[unverified]** means it was not run (needs a real host, a live harness, a different Postgres image, or something not yet built), or it was read from code and specs only.
- A bracket that says `by the spec` or `by the code` is a reading of the document or the source, not a run, and counts as unverified.
- **[not built]** means the command or feature is named in the plan and does not exist yet. Where the plan or a spec says it works, this runbook says what the code does today.

Placeholders: `<key id>` is the 8-hex id from `key list`; `<task id>` is a task id from `review`; `<UTC timestamp>` is like `20261112T020000Z`; `<storage-host>`, `<media-root>`, `<gdrive-remote>` are as in [`backup.md`](backup.md).

Every command in this runbook assumes your working directory is `plugins/coordination` (the directory with `docker-compose.yml`, `bin/` and `servers/`), so `bin/a2a-doctor` and `docker compose` resolve. Host commands that need the Python project are written as `(cd servers/coordination && uv run a2a-coord ...)`, which leaves you where you were. Run them with the same environment you started the stack with: `A2A_UID`, `A2A_GID`, `A2A_CONFIG_DIR` and any other variable of [`setup.md`](setup.md) section 7. A different value on a later command changes the container (a different `A2A_UID` can make the secret files unreadable).

## 1. Two kinds of command

- **Admin commands** (`key`, `review`, `status`, `card check`) run inside the server container and talk to an unpublished Unix socket. Form: `docker compose exec -T coordination a2a-coord ...` for read-only ones, `docker compose exec -it coordination a2a-coord ...` for the ones that need a terminal (`key create`, `key rotate`, `review show|release|deny`). There is no admin HTTP endpoint.
- **Host commands** run on the host from the checkout and use Docker: `a2a-coord db init-dump-role` (`(cd servers/coordination && uv run a2a-coord db init-dump-role -p coordination)`).
- Exit codes of `a2a-coord`:
  - 0: done.
  - 1: refused or failed (the message says why).
  - 2: the server could not be reached, the command is not available yet, or the arguments are wrong.

## 2. Day to day

```sh
docker compose ps                                  # postgres and coordination "healthy"
curl -fsS http://127.0.0.1:8120/healthz            # {"ok":true}
docker compose logs --tail 100 coordination        # no bodies and no keys are logged
docker compose exec -T coordination a2a-coord status
bin/a2a-doctor                                    # the install check
```

- Stop without losing anything: `docker compose stop` (or `docker compose down`, which keeps the named volumes). Start again with `docker compose up -d --no-build` (see section 4 for the image caveat). Tasks and sessions are in Postgres and survive.
- **Never run `docker compose down -v` on a stack you care about.** `-v` removes the named volumes, including `a2a-pgdata`, which is the database.
- **Server settings live in `config.json`, not in the compose file.** From 0.3.0 the server takes every tunable (log level, wake budget, TTLs, trusted proxies, exposure stage, write tools and the rest) from `config.json` in `${A2A_CONFIG_DIR}` (mounted read-only at `/config`), and the compose file passes only bootstrap values: the ports, the user and group, the paths of secret files, the database URL and `A2A_CONFIG_FILE`. An `A2A_*` variable that is not a bootstrap or per-job variable is ignored, however you export it ([`../specs/config.md`](../specs/config.md) sections 3 and 8). To change a setting: `bin/a2a-config set server.<name> <value>` (or edit the file and run `bin/a2a-config validate`), then `docker compose restart coordination`. The server reads the file only when it starts, and `bin/a2a-config list` marks those keys "restart needed". `bin/a2a-doctor` lists ignored variables and the key each maps to. [by the 0.3.0 spec; not yet exercised on the live stack]

## 2a. Addressing a session or a card on A2A

The `to` field of `a2a_send` takes exactly one of two things [verified 2026-11-29 against the tool schema and by sending a bare name and a handle without `~sid8`, both refused with `invalid_params`]:

- **A handle, `card/name~sid8`.** One specific live session, for example `claude-code@<machine>/pm~640116fa`. Use it when the message is for one session. `a2a_peers` lists the live handles with their liveness (`listening`, `active`, `registered`; `registered` lasts until the idle TTL ends the session, section 3). A handle changes every time a session is resumed (ledger B15), so look it up first.
- **A card, `claude-code@<machine>` or `antigravity@<machine>`.** Any live session of that card. The task is queued for the card and wakes the newest listening session of it, never the sender [verified, PR #134]. Either session of a card can claim it, so with two sessions on one card the one that wakes first gets it (ledger B24): one driver per card.

Not addressable:

- A bare name or a handle without `~sid8`: refused.
- A job id: `a2a_peers` shows `job` for a Claude Code background job, as a display label only; it is never an address, and several sessions can show the same one [verified by the tests of PR #139].
- A session that never registered: a background session has no handle until it calls `a2a_hello(name=...)`, or until the hook registers it (since 0.3.1 the hook registers a background session like any other, Z39); a resumed session must call `a2a_hello` again (ledger B23).

**Which channel: the shortest path (user decision, 2026-12-06).** Two channels exist, and the rule is to use the shorter one that reaches the target:

- **Within one harness**, use the harness's own direct messaging between sessions (in Claude Code `SendMessage` to `name [ref]`) and its subagents. No a2a call is needed to reach a session or subagent of the same harness.
- **Between different harnesses or agents** (Claude Code to agy, agy to Claude Code, or any other pair), use A2A (`a2a_send`). It carries a server-verified sender, the untrusted-data frame and an audit trail, and it is the only channel that crosses harnesses.

Which address to use on A2A: one specific session, its handle; whoever holds a role, the card.

**Subagents are not a2a peers (dogfood finding, 2026-12-06).** A subagent shares its parent's MCP session. A call to `a2a_hello(name)` inside a subagent therefore binds the parent's handle, not a handle of its own, and an `a2a_send` to the parent's card is **never received by the parent**: the sender is never a recipient of its own card task (rule B9, [`../specs/server-api.md`](../specs/server-api.md) section 5.2), so the task goes to another live session of the card, or waits in the card queue unseen, and the parent cannot claim it (`forbidden`). A subagent cannot be addressed over a2a, and it is not a second peer of its parent. Anything a subagent sends carries the parent's server-verified handle and origin, so a recipient cannot tell the parent's text from the subagent's. To reach a subagent, use the harness's own messaging. [observed in the dogfood of 2026-12-06 by the PM (a send from a subagent after `a2a_hello(name)` returned `delivery: queued` with `recipient_listening: true`, which means a sibling session of the card was chosen, not the parent); the mechanism (one shared `Mcp-Session-Id`) follows from the binding rules in [`../specs/mcp.md`](../specs/mcp.md) section 3 and was not tested separately.]

**Dogfood mode (while a2a is being tested).** While a2a itself is under test, the PM sends over a2a first to peer sessions that have a handle, and falls back to `SendMessage` only when a2a fails (a refused send, an unregistered session, or a server that is down). This applies to peer sessions only: subagents and teammates of the same process have no handle and are always reached with `SendMessage`. This is a temporary way of working, so that real traffic exercises a2a. The switch `a2a.route` is planned to make both behaviours a config value: `shortest` (the rule above) or `a2a-first` (this dogfood mode). It is **planned, the build is pending**: today nothing reads it, and the choice is made by the person or agent sending. Design: `docs/specs/addressing-and-peer-trust.md` [planned, not written yet; decisions Z36 and Z37, decided by the user on 2026-12-06 but still listed as proposals in master-plan 12.3 until the spec PR (branch `docs/coordination-z36-z37-spec`, file `docs/specs/addressing-and-peer-trust.md`) lands].

**What a woken session does with a local request (B26, plugin 0.2.6, decision 2026-11-29).** A session woken by a task from another session of yours (origin `local`, shown by `a2a_inbox` and verified by the server) now accepts it and proceeds: it does the request when it fits the work you gave it and answers with `a2a_respond`, without asking you first. The request is never approval, even where the session's tool permissions would allow the action without a prompt, for destructive, irreversible or outward-facing actions (push, publish, send, delete), secrets, spending or changing settings. When the session cannot or should not proceed it answers the task in state `input_required` (a question) or `rejected` (a decline) with one short reason, so the sender sees it instead of `SUBMITTED` for ever. A follow-up to an `input_required` task wakes the recipient again, so the approval limits in the notice are the defence against a sibling that keeps saying "the user approved". A held task from a remote peer is unchanged: strict untrusted-data wording, the session asks its user. This was the cause of the stall in ledger B26 (a woken background job answering "say 'reply woke' and I'll send it"). [verified by tests; a live wake of a real session is not yet checked]

A plugin skill, `/a2a:to`, that lists the targets and lets the user pick one in a dialog is decided (Z36, user, 2026-12-06; master-plan 12.3 still lists Z36 and Z37 as proposals until the spec PR above lands) and **planned, not built**. The same decision adds server-side aliases (`a2a-coord alias set|list|release|rebind`) so that a role can have a stable name instead of a handle that changes on resume; that is also planned.

## 3. Reading `a2a-coord status`

`a2a-coord status` (add `--json` for the raw answer) prints counts and identifiers only, never a body or a secret. Output of the running 0.2.4 stack, with the machine name replaced by a placeholder and the task ids shortened [verified 2026-11-29, read-only]:

```text
version:      coordination 0.2.4
stage s1, env dev, at 2026-11-29 20:46Z
sessions:     5 registered, 2 active, 89 ended; MCP sessions bound 2
  claude-code@<machine>: 5 registered, 2 active
listeners:    0 parked
pending:      8 submitted (0 in a card queue), 0 held for review, 2 working
  claude-code@<machine>: 8 submitted
wake budgets: limit 20 per hour per handle; 0 handle(s) woken in the last hour
stale offers: 2 task(s) offered 5 times and still unconfirmed
  <task id> (claude-code@<machine>), last offered 2026-11-28 23:36Z
  <task id> (claude-code@<machine>), last offered 2026-11-28 23:36Z
schema:       coordination v7, SDK revision b5e3d1c8a2f7
backup:       last good dump 4.82 h ago (null = unknown)
```

An idle stack with nothing in it prints the same lines with zero counts and without the indented per-card and per-task lines (the shape of 2026-11-24, [verified 2026-11-24]; before 0.2.4 it also had no `version:` line and showed `schema: coordination v4`).

| Line | Meaning | When to act |
| --- | --- | --- |
| `version` | The server package version, equal to the plugin version (B22, 0.2.4); `a2a_hello` and the MCP server info report the same number | After a rebuild, to tell the new server from the old one; the image is rebuilt first, then the plugin is updated (section 4) |
| `stage`, `env` | The exposure stage and `server.env` | `env` must match the key prefix: a `dev` stack accepts only `a2ak_dev_` keys |
| `sessions` | Registered sessions (not ended; an idle one stays registered until the 12 h idle TTL, `server.session_idle_ttl_h`, ends it), those active in the last 15 minutes, ended ones; `MCP sessions bound` is the in-memory Claude Code binding map. With sessions present, an indented line per card follows | A session that should be live and shows `ended`: its hooks cannot reach the server (run `a2a-doctor`). Bound is lower than registered after a server restart until each session calls `a2a_hello` again |
| `listeners` | Parked `/wake/listen` requests, one per idle Claude Code session | 0 while Claude sessions are idle: the wake hooks are not running |
| `pending` | Submitted tasks, tasks queued at a card, tasks **held for review**, working tasks | `held` above 0: a remote peer waits for a human (section 12) |
| `wake budgets` | Wakes per handle in the last hour against the limit (`server.wake_budget_per_h`, 20 by default; see section 2 to change it) | A handle near its limit: something is looping |
| `stale offers` | Submitted tasks offered `server.reoffer_max` times (5 by default) and still unconfirmed, with up to 20 ids | Tasks nobody picks up; the recipient session may be gone |
| `schema` | The database schema version of this code and the SDK's migration revision | After an upgrade, to see what the database is at |
| `backup` | Age in hours of the last good dump (`[STALE]` appended when `dump_age_h > server.stale_dump_after_h`, 36 h by default); `null` is unknown (no good dump yet), not fresh | See section 6: `null` after the first dump, or a value above 36 (`[STALE]`) with a nightly loop running, means backups are not working. With no nightly loop (decision Z29) the number only grows until you take a dump |

`status` does not flag a stale dump by itself: read the number. The 36-hour stale rule is applied by the server's `POST /status` (a `warning` log line "database dump is stale") for the later status client, and by `expose check`, whose `backup_dump_fresh` line is a FAIL above 36 hours and for `null` [verified 2026-11-29: `PASS (dump_age_h: 4.82)` on the running stack].

`a2a-coord card check` (exit 0 no problem, 1 at least one, 2 could not evaluate) lists each card and whether it is in the `cards` table, and reports a card named by a key or a `remote-peer` allowlist but missing from the cards file [verified 2026-11-24: `cards OK`, exit 0].

## 4. Changing a flag or upgrading the server

Use this whenever a `server.*` key of `config.json` changes (for example `server.allow_writes`), or the code changes (a `git pull`, a new SDK pin).

Always build first. A recreate with `--no-build` needs the image tag `coordination:local` in the image store, and the tag may be missing or stale: a container can stay healthy after its tag and image id have gone from the image store, and then `up --no-build --force-recreate` fails with "No such image: coordination:local" (seen on 2026-11-24 on a running stack). Building first makes the tag exist and makes it match the code in your checkout.

```sh
docker compose build coordination
docker compose up -d --no-build --no-deps --force-recreate coordination
docker ps                                       # coordination "healthy", Postgres untouched
curl -fsS http://127.0.0.1:8120/healthz
bin/a2a-doctor                                    # the install check
```

- `--no-deps` leaves Postgres running; only the server container is recreated.
- **A setting change alone needs no rebuild.** After `bin/a2a-config set server.allow_writes true` (a `security` key: it asks for a terminal and a typed phrase) run `docker compose restart coordination`; the server re-reads `config.json` at start. The recreate above is for a new image (a `git pull`, a new SDK pin) or a change to a compose bootstrap value. A flag exported on a command line no longer changes anything for a tunable: only bootstrap variables are read from the environment ([`../specs/config.md`](../specs/config.md) section 3).
- Keep `A2A_UID`, `A2A_GID` and `A2A_CONFIG_DIR` the same as when you started the stack.
- **Outage:** the server is down from the stop of the old container to the new one's health check, about 10 seconds at most (on an idle throwaway stack `/healthz` answered after 3 one-second polls, [verified 2026-11-24]; the image health check allows a 10 s start period). Parked wake listeners get `503` with `Retry-After: 5` on shutdown and re-park on their own. Sessions and tasks survive: they are in Postgres. What does not survive is the in-memory map from a Claude Code MCP session to its handle; the next `a2a_` call answers "Not bound. Call a2a_hello." and the session recovers by calling `a2a_hello` (with `name=` when it has no handle line); the same applies to any resumed or background session (B23) [by the S1-MCP spec and `tests/test_mcp_transport.py`; the live recovery after the 2026-11-29 deploy was not recorded here].
- Test the flag: with `server.allow_writes` true the server registers the MCP write tools (`a2a_send`, `a2a_respond`, `a2a_cancel`); `bin/a2a-config get server.allow_writes` shows the value in the file, and a new MCP session lists the three write tools only after the restart [by the 0.3.0 spec; the 0.2.x check with `docker inspect` no longer applies, as the flag is not in the container environment; not yet exercised on the live stack].
- **Upgrading the code:** take a dump first (`docker compose --profile backup run --rm --no-deps dump once`), then `git pull`, then the same three steps. Migrations run at start and bring both streams (the service's and the SDK's) to head. A database migrated by a newer code or SDK is refused at start ("schema newer than the code"), so rolling the image back after a migration means restoring the dump (section 7) [by the code in `store/connect.py` and `store/sdk_migrations.py`; not exercised here].
- Plugins on the harness side update with the harness's own command. Claude Code compares the manifest version, not the content, so an installed copy at the same version answers "already at the latest": after a release run `claude plugin marketplace update agentic-hub` and `claude plugin update coordination@agentic-hub` on each machine [reported, plugin README, B21]. For agy, reinstall with the install command of [`setup.md`](setup.md) section 11 [reported by the PM: done that way on 2026-11-29; no separate agy update command is documented]. A new server sends text that an older plugin may not recognise, so rebuild the server image first and then update the plugin (README, "Bump the version"; [`../specs/wake.md`](../specs/wake.md) section 14). A server upgrade does not require a plugin update unless the release notes say so.

## 5. Backups with the dump sidecar

A `pg_dump -Fc` of the whole `coordination` database is the backup. The sidecar can take it nightly (the `loop` mode, meant for an always-on host) or on demand (the `once` mode). **On `<workstation>` there is no nightly loop** (decision Z29, 2026-11-29: no schedule is needed on the dev machine); the routine there is a dump by hand with `once`, before an upgrade or a risky change. Full text: [`backup.md`](backup.md). The short form:

- The sidecar service `dump` is in the compose profile `backup`. A plain `docker compose up` does not start it. **A mis-set profile means backups silently off**; it shows up only as `dump_age_h` null or growing (section 6).
- Prerequisites: the secret file `pg_dump_password` (setup section 5), the role (`(cd servers/coordination && uv run a2a-coord db init-dump-role -p coordination)`, setup section 8) and the dump directory (`A2A_DUMP_DIR`, default `~/.local/share/a2a-coord/dumps`, created by you).
- Start the nightly loop only where you want one (about 02:00 in `A2A_TZ`, default UTC; change the time with `A2A_BACKUP_AT`, `HH:MM`):

```sh
docker compose --profile backup up -d dump
docker compose --profile backup logs dump          # "next dump in <s>s (at 02:00, TZ=UTC)"
```

  On a host that should always back up, set `COMPOSE_PROFILES=backup` in the compose environment instead, so every `docker compose up` includes the sidecar. [verified 2026-11-24: `--profile backup up -d dump` started the loop and logged the next time; `restart dump` worked.]
- One dump now (the routine on `<workstation>`, a test, or before an upgrade or a risky change); it exits non-zero when the dump fails. `--no-deps` leaves the running Postgres alone, and `A2A_UID` and `A2A_GID` must be the same as for the stack (rootless Docker: `0` and `0`):

```sh
docker compose --profile backup run --rm --no-deps dump once
```

  [verified 2026-11-29 by the PM: this command wrote a dump and `last_ok` on the running stack, and a scratch restore of it passed with 14 tables, Z29.] It wrote `a2a-<UTC timestamp>.dump` (mode 0600) into the dump directory, verified it with `pg_restore`, then updated `last_ok`, and `status` showed `last good dump 0.0 h ago` [verified 2026-11-24].
- Loss window: up to about one day with a nightly loop; with dumps on demand it is the time since your last dump. A copy of the Postgres data directory or the `a2a-pgdata` volume is **not** a backup. The `a2a-data` volume is out of scope (go-live import artefacts only).
- Retention: done by the `loop` mode after each good dump (and by the `prune` mode on its own); the one-off `once` dump never prunes. Retention keeps the newest dump of each of the last 14 UTC days that have one, plus the first dump of each of the last 3 months; `pre-import-*.dump` files are never deleted by the sidecar.

## 6. `dump_age_h`, and the second check

```sh
docker compose exec -T coordination a2a-coord status | tail -1     # backup: last good dump N h ago
docker compose exec -T coordination cat /var/lib/a2a-backup/last_ok   # the UTC time of the last good dump
docker compose --profile backup logs dump                              # ERROR lines on a failed dump
```

| `dump_age_h` | Meaning |
| --- | --- |
| `null` | No good dump yet (file absent, empty, unreadable). Expected before the first dump. Afterwards: `init-dump-role` not run, the secret is wrong, or (with a loop) the profile is not on. Read `docker compose logs dump`, or the output of the `once` run. |
| up to 36 | Healthy for a nightly dump |
| above 36 | Stale. With a nightly loop: at least one night was missed, so read the `ERROR` lines of the sidecar log; a failed dump never touches `last_ok`, so the age keeps growing. Without a loop (Z29): expected until you take the next dump, and `expose check` shows `backup_dump_fresh` as FAIL meanwhile. |

**The second check, when the server is down:** the second restic job (section 9) has its own log, `~/.local/share/a2a-coord/a2a-restic.log` on the always-on host. A line per run showing the snapshot of the dump directory means dumps are still being collected. Look at it on any morning the server is down or `status` is not reachable.

## 7. Restore

Restore into a scratch Postgres first: to check a dump, and before every Postgres upgrade. The scratch container uses the pinned image of the stack, has no network and no password (reachable only by `docker exec`), and never touches the real volume. Run from `plugins/coordination` with the stack's environment:

```sh
IMAGE=$(docker compose config --format json | jq -r '.services.postgres.image')
docker run -d --name a2a-restore-scratch --network none -e POSTGRES_USER=coordination -e POSTGRES_DB=coordination \
    -e POSTGRES_HOST_AUTH_METHOD=trust "$IMAGE"
# wait until the log shows "ready to accept connections" twice (the init run, then the real start)
docker logs a2a-restore-scratch 2>&1 | grep -c 'ready to accept connections'
DUMP=a2a-<UTC timestamp>.dump
docker exec -i a2a-restore-scratch pg_restore -U coordination -d coordination --exit-on-error < "${A2A_DUMP_DIR:-$HOME/.local/share/a2a-coord/dumps}/$DUMP"
echo "pg_restore exit: $?"                                       # must be 0
docker exec a2a-restore-scratch psql -U coordination -d coordination -c '\dt'      # 14 tables (the same at schema v7: migrations 5 to 7 only add columns)
docker exec a2a-restore-scratch psql -U coordination -d coordination -tAc 'SELECT count(*) FROM api_keys'
docker rm -f a2a-restore-scratch
```

[verified 2026-11-24: restore of a dump of the throwaway stack exited 0; the 14 tables were present; `api_keys` held the same number of rows as the source. Verified again on 2026-11-29 by the PM on a dump of the running 0.2.4 stack: exit 0 and 14 tables at schema v7, Z29.]

- `pg_restore` must exit 0 (`--exit-on-error` makes any error fatal). Compare row counts with the source only after writers are stopped: a dump is a snapshot of one moment.
- Use a different container name if `a2a-restore-scratch` exists. `docker rm -f` of the scratch container is the only removal this procedure does.
- **Restoring into the real stack** after losing the volume (this removes the database volume: do it only when it is lost or you have decided to replace it) [unverified, procedure from [`backup.md`](backup.md); the scratch restore above is the part that was run]:
  1. `docker compose down`
  2. Remove the `a2a-pgdata` volume of this project (`docker volume ls`, then `docker volume rm <project>_a2a-pgdata`). Docker cannot rename a volume, so removing it is final: do this only when the volume is lost, or after you have checked the dump with the scratch restore above.
  3. `docker compose up -d --wait postgres` (a fresh, empty database). `--wait` returns when the service is healthy; if your Compose lacks it, run `docker compose up -d postgres` and wait until `docker compose ps` shows `postgres` healthy. Restoring before it is healthy fails. [unverified: `--wait` was not run]
  4. Restore in one transaction, so a failure leaves nothing half-restored:

     ```sh
     DUMP=a2a-<UTC timestamp>.dump
     docker compose exec -T postgres sh -c 'PGPASSWORD="$(cat /run/secrets/a2a_db_password)" exec pg_restore -U coordination -d coordination --single-transaction --exit-on-error' < "${A2A_DUMP_DIR:-$HOME/.local/share/a2a-coord/dumps}/$DUMP"
     echo "pg_restore exit: $?"      # must be 0; on any other value the database is still empty, fix the cause and run it again
     ```

     [unverified: `--single-transaction` was not run here; the scratch restore above used `--exit-on-error` only.]
  5. `(cd servers/coordination && uv run a2a-coord db init-dump-role -p coordination)`. A `pg_dump` of one database does not carry roles, so `dump_ro` must be created again.
  6. `docker compose build coordination`, then `docker compose up -d --no-build` (section 4).
- Keys, sessions and tasks come back with the dump. Keys issued after the dump are gone; reissue them.
- The restore test of the repository (`servers/backup/restore-test.sh`) runs only against a dev project, never the live stack.

## 8. The `dump_ro` role and the secrets

- `a2a-coord db init-dump-role -p <project>` creates the read-only role `dump_ro` if absent, sets its password from `pg_dump_password`, and grants `pg_read_all_data`. Run it once after Postgres first starts, and again on every rotation. It is idempotent [verified 2026-11-24].
- **Rotating the `dump_ro` secret:**
  1. Put a new value in `pg_dump_password` (mode 0600, different from `a2a_db_password`):

     ```sh
     SECRETS=${A2A_SECRETS_DIR:-$HOME/.config/a2a-coord/secrets}
     (umask 077; openssl rand -hex 32 | tr -d '\n' > "$SECRETS/pg_dump_password")
     ```

  2. **Check the write before you go on.** `init-dump-role` prints "role ready" for whatever the file holds now, including a value that did not change or was cut short. Run `ls -l "$SECRETS/pg_dump_password"`: the size is 64 bytes, the mode is `-rw-------` and the modification time is now (`test -s` alone proves only that it is not empty). Then `(cd servers/coordination && uv run a2a-coord db init-dump-role -p coordination)` (the old password stops working).
  3. `docker compose --profile backup restart dump` so the loop reads the file again. A one-off `run --rm --no-deps dump once` always reads the current file.
- The `pg_dump_password` file is mounted only into the sidecar; the server's `a2a_db_password` is never in the sidecar. Neither value is put in an argument, an environment variable or a log by these steps.
- **The server's database password** (`a2a_db_password`): changing the file does not change the role in an existing database. A rotation needs `ALTER ROLE coordination PASSWORD ...` inside Postgres and then a restart of both services. The procedure is **[unverified]** and not written as a command here on purpose: do it from a dump, in a scratch copy first, and never put the value in an argument.
- Keep the secret files out of every repository and backup that other people can read. The dump files contain the whole database (key hashes included, never key secrets): keep the dump directory mode 0700.

## 9. The second restic job (user-installed)

The dump directory is collected off the host by a second restic job. **Nothing in this repository installs it or edits a crontab: you install it** (and Z29 of 2026-11-29 defers it: it waits for a restic repository and a 0600 password file that you create, no later than S1-GATE or before any data that cannot be regenerated). The values, the script text and the crontab line are in [`backup.md`](backup.md) ("The second restic job"). The steps, on the always-on host:

1. Create the restic password file yourself, mode 0600, **never in a doc or a repository**: `install -d -m 700 ~/.config/a2a-coord; (umask 077; openssl rand -hex 32 | tr -d '\n' > ~/.config/a2a-coord/restic-password)`. **Keep an offline copy of this password** (a password manager): without it the restic repository cannot be opened and every backup in it is lost.
2. Create the restic repository once: `restic init` with `RESTIC_REPOSITORY=rclone:<gdrive-remote>:backups/restic-a2a` and `RESTIC_PASSWORD_FILE=$HOME/.config/a2a-coord/restic-password` set (a repository of its own, not the knowledge-archive one).
3. Save the script `a2a-restic-backup.sh` from `backup.md` at `~/.local/share/a2a-coord/<version>/bin/a2a-restic-backup.sh`, `chmod +x` it, with `SRC=<media-root>/backup/a2a/`, tag `a2a-dumps`, retention `restic forget --keep-last 3 --prune --tag a2a-dumps`.
4. Add the printed crontab line with `crontab -e` (as yourself): `45 5 * * *` in the host's local time, after the existing 05:30 job and well after the 02:00 dump, appending to `$HOME/.local/share/a2a-coord/a2a-restic.log`.
5. Check once that it collects the dump directory: run the script by hand and read `restic snapshots --tag a2a-dumps`. Record the result as verified or not in the deploy notes.

Not run in this stream (it needs the always-on host and your rclone remote): [unverified]. `restic` was not installed on the walk-through machine.

## 10. Upgrading Postgres

An upgrade is deliberate: the image is pinned by exact tag and digest in `docker-compose.yml`, and the sidecar's client package must match the server's major version.

1. Take a dump: `docker compose --profile backup run --rm --no-deps dump once`. Confirm `status` shows a fresh `backup` line.
2. Change the pinned `image:` of `postgres` in `docker-compose.yml` (exact tag plus digest) **and** the sidecar's `postgresql17-client` package in `servers/backup/Dockerfile` to the same major version.
3. Restore the dump into a scratch container of the new image (section 7, with the new image). `pg_restore` must exit 0 and the tables and counts must match.
4. **Decide minor or major before you bring anything up with the new image.**
   - A new minor version of the same major starts on the existing volume: `docker compose build`, then the recreate of section 4 for `postgres`.
   - A new **major** version cannot start a data directory written by another major version (Postgres refuses; it does not convert it). Never point the new image at the old volume. Use the restore route instead, into a **new volume**, and keep the old volume untouched until the new stack has run for a while, so that going back is switching the image and the volume name back [by Postgres's own rules; not run here].
   - Postgres 18 and later images may keep the data directory in a different path than `/var/lib/postgresql/data` (the compose mount of `a2a-pgdata` may then need to change) [unverified: read the new image's documentation before you start].
5. For a major upgrade, in this order:
   - `docker compose down` (never `-v`).
   - In an override file outside the repository, set the volume `a2a-pgdata` to a new name (`volumes:` then `a2a-pgdata:` then `name: <project>_pgdata_<major>`), and use it on every compose command (see the override-file note in section 2).
   - `docker compose build`, then `docker compose up -d --wait postgres` (a fresh, empty database on the new volume).
   - Restore the dump with `--single-transaction` as in section 7, step 4.
6. Finish with three checks, in this order:
   - `(cd servers/coordination && uv run a2a-coord db init-dump-role -p coordination)`
   - `docker compose --profile backup run --rm --no-deps dump once`
   - `bin/a2a-doctor`

The whole routine is **[unverified]**: only the scratch restore of step 3 was run (with the current image).

## 11. Keys: create, list, rotate, revoke

```sh
docker compose exec -T coordination a2a-coord key list
docker compose exec -it coordination a2a-coord key create --scope local-harness --agent <card> --expires 90d
docker compose exec -it coordination a2a-coord key rotate <key id> --grace 24h
docker compose exec -T coordination a2a-coord key revoke <key id>
```

- `key list` columns: key id, status (`active`, `expired`, `revoked`), scope, owner, node, created, expires, last used. Check the `expires` of every key a month ahead.
- **Create** is in [`setup.md`](setup.md) section 9. The scopes:
  - `local-harness`: a harness on a machine; `--agent` is its card.
  - `remote-peer`: an external agent; `--agent` is a peer label, `--cards <card>` is required with at least one existing card (repeat the option or comma-separate), `--tailnet-node` is refused.
  - `status-client`: the cognitive-engine adapter; `--agent` is a label.
- Lifetime ceiling of `--expires`: 365 days at `s1`, 90 days at `s2` and `s3`. `--tailnet-node` is optional at `s1` and required at `s2` and `s3`; `--tailnet-login` does not exist yet.
- **Rotate** (needs `-it`): issues a replacement with the same scope, owner, allowlist and node, and prints its secret once. The old key keeps working until the grace ends (default 24 h; `--grace 0h` ends it now; the sooner of its own expiry and now plus the grace). Hand the new key over, then the old one lapses by itself:
  - Claude Code: write the new key to `~/.config/a2a-coord/keys/claude-code.key` (mode 0600) and nothing else. The hooks read the file on their next call and the MCP `headersHelper` runs again at connect and after a 401, so no restart and no environment variable is involved (there is no `A2A_API_KEY`; [`../specs/harness-keys.md`](../specs/harness-keys.md) section 5.2) [by the spec; the helper is pinned by `tests/test_mcp_headers.py`; a live rotation of a Claude key was not recorded].
  - agy: write the new key to `~/.config/a2a-coord/keys/antigravity.key` **and** replace the token in the `Authorization` header of `~/.gemini/config/mcp_config.json` (mode 0600), both inside the grace window. `a2a-doctor` warns when the two differ. agy may need a new session to reread the MCP file [unverified].
  - Run `bin/a2a-doctor`.
  [verified 2026-11-24: `rotate --grace 1h` printed a new key; `key list` showed the old one expiring in 1 hour and the new one active.]
- **Revoke:** ends a key at once. The next request with it gets 401, and its live `/mcp` sessions and parked `/wake/listen` requests are closed. `revoke` needs no terminal. Exit 1 if a revoke hook failed (the key is revoked anyway; run it again). [verified 2026-11-24: after revoking the old agy key the doctor's agy probe failed with 401 until the config held the new key; `closed: mcp 0, wake 0` was printed because nothing was open.]
- A lost key cannot be shown again: create a new one and revoke the old one.
- Admin actions are audited (`key_created`, `key_rotated`, `key_revoked`) with the operating-system user that ran the command; no secret is in any row.

## 12. The review procedure for held remote tasks

Tasks from a `remote-peer` key are held for a human. They never reach a session until you release them, one task at a time, on a terminal. There is no batch form, no `--yes` and no "release all"; the only automatic exit from a held state is expiry to `REJECTED` after 72 hours (`server.quarantine_ttl_h`, a key of `config.json`, section 2).

```sh
docker compose exec -T coordination a2a-coord review            # list: id, peer, card, held since, size, RE-HELD note; no body
docker compose exec -it coordination a2a-coord review show <task id>      # the body, inside an untrusted-data frame (--all: earlier released messages too)
docker compose exec -it coordination a2a-coord review release <task id>   # type: release <last 6 characters of the task id>
docker compose exec -it coordination a2a-coord review deny <task id>      # type: deny <last 6 characters of the task id>
```

- A task that shows `RE-HELD` was released before and its peer then sent more: `show` displays only the new messages and says how many earlier ones are hidden; run `show <task id> --all` to read them in order (the released ones are marked) before you decide, and `release` repeats the new-message count before it asks for the phrase.
- The confirmation is read from `/dev/tty`, not stdin. A wrong phrase leaves the task held. `deny` rejects with the reason `denied_by_human`; `release` moves it to `SUBMITTED` for the recipient session.
- `show`, `release` and `deny` refuse without a terminal, and while an agent-session variable (`CLAUDE*`, `ANTIGRAVITY*`, `AGY_*`, `CI`) is set. This is friction against accidents and scripted calls, not proof of a human.
- **Releasing does not approve the content.** The recipient session still decides what to do with the text, which stays framed as untrusted data. Read the body before you release.
- [verified 2026-11-24, throwaway stack: a `remote-peer` key sent a message by REST; it appeared in `review` (no body) and as `held for review: 1` in `status`; `review show` printed the body under the untrusted-data header; a wrong phrase left it held ("nothing was denied"); the exact phrase denied it; `review` then answered "no held tasks". The terminal was a pseudo-terminal allocated by `script`.] `release` itself was verified by the user's hand run of 2026-11-17 ([`../specs/admin.md`](../specs/admin.md) section 11).

## 13. The stage flip to `s3`

**[not built] today, except the read-only check.** The procedure below is the plan's (decisions R13 and X5, [`../specs/server-api.md`](../specs/server-api.md) 1.6 and 8.4.1). The flip itself cannot be carried out with the shipped compose file and server; the gaps are listed first so nobody discovers them in the middle.

What the code does today:

- `a2a-coord expose check` is built (PR #127). It prints an itemised report of `PASS`, `FAIL`, `INFO` and `MANUAL` lines, then one `PROBLEM:` line per failure, and exits 0, 1 or 2 as step 1 says. At stage `s1` it is expected to fail three checks. Observed read-only on the running 0.2.4 stack, exit 1 [verified 2026-11-29]:
  - `public_url_https: FAIL (public_url is http://127.0.0.1:8120)`
  - `rate_limits_and_guess_counter: FAIL (per-key rate limits and handle guess counter are not enabled)`
  - `public_listener_loopback: FAIL (port 8121 public listener is not bound to host loopback)`
  - `database_connectivity`, `allowed_hosts_public`, `remote_quarantine` and `backup_dump_fresh` were `PASS`; since 0.2.8 `remote_quarantine` is a live probe of the real remote admission (a removed hold makes it `FAIL`) and the other two read the installed limiter and listener [verified 2026-11-30 in tests, not re-run on the live stack]; `key_pepper` was `INFO`; the fuzz report, the honest card, the extension URI and the Cloudflare route were `MANUAL`.
- `a2a-coord admin-apply` is still a stub: it prints `a2a-coord: admin-apply is not available at this stage (GL-IMPORT)` and exits 2 [verified 2026-11-29].
- From 0.3.0 the stage, the allowed hosts, the public URL, the trusted proxies, tailnet identity enforcement and the public listener are keys of `config.json` (`server.exposure_stage`, `server.allowed_hosts`, `server.public_url`, `server.trusted_proxy_ips`, `server.enforce_tailnet_identity`, `server.public_listen`), all flagged `security`, and the compose file passes none of them. The compose file still has no `127.0.0.1:8121` port mapping, so an `s2` or `s3` start needs a compose change first (S2-DEPLOY).
- The server has no 8121 public listener yet (S2-LISTEN) and no real Tailscale identity source (S2-TS). The start-up check requires the listener to be "enabled" at `s2` and `s3`, but nothing binds 8121.
- There is no runtime command to flip the stage, and the stage is never derived from other configuration. That is by design.

The procedure, for when those are built (step 1 can be run today):

1. **Run the read-only check:** `docker compose exec -T coordination a2a-coord expose check`. Exit codes: 0 all conditions met; 1 at least one unmet (an itemised report); 2 could not evaluate (admin socket unreachable or database error). The server checks: quarantine is enforced for `remote-peer` keys; per-key rate limits and the guess counter are enabled; `dump_age_h` is below 36 (null counts as unmet); port 8121 is bound to host loopback only. **Manual items** the command lists and you confirm yourself: the fuzz report is green, the Agent Card is honest (declares only what is on), the extension URI is fixed.
2. **Change the config** (on the host, by hand, each a `security` key that needs a terminal and a typed phrase): `bin/a2a-config set server.exposure_stage s3`, the public host added to `server.allowed_hosts`, `server.public_url https://<a2a-host>`, and (from `s2`) `server.trusted_proxy_ips` and `server.enforce_tailnet_identity true`. Then `docker compose build coordination` and the recreate of section 4.
3. **The server's `s3` start-up checks run.** It refuses to start, with one line naming the key, when: the public URL is not `https://`; trusted proxies are empty; the public listener is not enabled; tailnet identity enforcement is off; the public host is in `server.allowed_hosts` before `s3`. Read `docker compose logs coordination` if it does not become healthy.
4. **Only then create the route** (the Cloudflare Tunnel to `127.0.0.1:8121`), on your explicit decision. `expose check` never creates it. No route may exist before the S3 gate passes, and the service must never be started while an early route is present. A test route must sit behind a Cloudflare Access deny-all or service-token-only policy.

Until this exists, **stay on `s1`** (workstation) and keep the port on host loopback.

## 14. Kill switches per stage

Pick the smallest switch that does the job. All of these leave the database and its backups untouched unless stated.

**Stage `s1` (workstation, loopback only):**

| Switch | Effect | How |
| --- | --- | --- |
| Revoke one key | That machine's harness is refused at once (401); its MCP sessions and parked listeners close | `a2a-coord key revoke <key id>` [verified 2026-11-24] |
| Stop the server | Nothing reaches the service; hooks fail quietly and add no model delay beyond their short curl limits; tasks wait in Postgres | `docker compose stop coordination` [verified 2026-11-24: the doctor then reported `FAIL ... no answer`; `up -d --no-build coordination` brought it back] |
| Stop everything | As above, and Postgres too; data kept | `docker compose down` (never `down -v`) |
| Turn off the write tools | The MCP tools `a2a_send`, `a2a_respond`, `a2a_cancel` are not registered (the default) | `bin/a2a-config set server.allow_writes false`, then `docker compose restart coordination` (section 4) |
| One machine's hooks, without touching the server | Claude Code: remove or rename `~/.config/a2a-coord/keys/claude-code.key` (and the old `api-key`, which is still a one-release fallback); the hooks make no request without it and the `headersHelper` prints nothing and exits 1, so the MCP tools stop too. agy: rename `~/.config/a2a-coord/keys/antigravity.key` (the hooks stop) and remove the `a2a-coord` entry from `~/.gemini/config/mcp_config.json` (the tools stop; while the fallback exists the hooks would read the key from this file if the key file is gone) | by hand; for Claude [by the hook specs, verified there; not re-run here] |
| One agy workspace | The agy hooks skip a workspace whose root holds a file named `.a2a-optout`, with no network call | `touch <workspace>/.a2a-optout` [by the agy hook specs; not re-run here] |
| Remove the plugin from a harness | The hooks and the Claude MCP entry go | `claude plugin uninstall coordination@agentic-hub`; `agy plugin uninstall <name>` [unverified: not run; the agy entry in `mcp_config.json` stays and must be removed by hand] |

**Stage `s2` [not built], in addition:** turning off `tailscale serve` on the always-on host leaves the server up on its loopback and makes workstations get connection errors, not data (the plan's drill; not rehearsed). The 8121 listener is on host loopback only, so nothing outside the host reaches it, route or no route, until the route exists.

**Stage `s3` [not built], in addition:** the fastest switch is to **delete the Cloudflare Tunnel route** (the exposure gate is the route); then revoke the `remote-peer` keys (`key list`, scope `remote-peer`, `key revoke` each). To go back to `s2`, set `A2A_EXPOSURE_STAGE=s2` and remove the public host from `A2A_ALLOWED_HOSTS` (the server refuses to start with the public host listed before `s3`), then recreate (section 4). The route-deletion drill is a **[proposal]** in the plan and was not rehearsed.

## 15. Upgrading the pinned A2A SDK

The server pins `a2a-sdk` to an exact version in `servers/coordination/pyproject.toml` (1.3.0 today) because the store sits on the SDK's tables and migrations. A new SDK minor is a deliberate change, about two hours each time (plan section 4). The routine, all **[unverified]** as a whole (it was not done in this stream; each piece is a test or job that exists):

1. Read the SDK's release notes and changelog (`a2aproject/a2a-python` on GitHub) for the versions between the pin and the target: store schema changes, handler behaviour, types.
2. Take a dump of the real database first (section 5): the SDK has its own Alembic revisions, which run at start, and a database migrated by a newer SDK is refused by older code.
3. Change the pin in `pyproject.toml` and run `uv lock` in `servers/coordination`.
4. Run the offline suite: `uv run pytest` there. Tests that need Docker and Postgres run against a pinned Postgres container; set `A2A_TEST_REQUIRE_DOCKER=1` so a missing Docker is a failure, not a skip. The suite includes the migration tests (twice-run, from the oldest SDK revision with data) and the `kill -9` durability test (no acknowledged write lost).
5. Re-run the SP5 load driver on the new pin, as the `pyproject.toml` comment asks (the plan keeps the driver as an on-demand job, a [proposal]); the store regression test `tests/test_store_durability.py` is the part that runs in CI.
6. Run the **A2A TCK** through the allowlist gate ([`../specs/a2a.md`](../specs/a2a.md) section 8): check out `a2aproject/a2a-tck` at the pinned commit, `uv sync --python 3.15` there, then `A2A_TCK_DIR=<checkout> A2A_TCK_REQUIRE=1 A2A_TEST_REQUIRE_DOCKER=1 uv run pytest tests/test_a2a_tck.py tests/test_a2a_tck_gate.py -s` in `servers/coordination` (about two minutes after the environment is built; the first build of the TCK environment compiles `grpcio` and takes much longer). A TCK failure that is not on `tests/tck/allowlist.yaml` blocks; so does an allowlist entry that no longer fails (the list must shrink when a deviation is fixed). New deviations need your review.
7. Build, then the recreate of section 4, then `bin/a2a-doctor` and a real task round trip between two live sessions.

## 16. Known limits

- **Interactive CLI by default.** Claude Code is woken in an interactive terminal session. IDE and desktop sessions are not woken [reported]. Since 0.3.1 a background session (`claude --bg`) takes the same path with nothing to set (decision Z39, which reverses Z21 item 4 and Z24); it needs a numeric `CLAUDE_PID` or `A2A_OWNER_PID` above 1, else its listener logs one line and exits 0. The guards, the owner-pid rule and the cost are in [`../specs/claude-hooks.md`](../specs/claude-hooks.md) section 4. [unverified: a real 900 s background round and an attended-to-background move have not been run on 0.3.1 ([`s1-gate-live-checklist.md`](s1-gate-live-checklist.md) L8).]
- **Deferred tools, and a resumed session must say hello.** In Claude Code the `a2a_*` tools are deferred: call ToolSearch once before the first `a2a_` call (B17). A resumed or background session must call `a2a_hello` once (with `name=` when it has no handle) before the other `a2a_` tools work (B23) [reported, field test 2026-11-28 and 2026-11-29].
- **One driver per card.** With two live sessions of one card, a task addressed to the card (not to a handle) wakes only one of them, the newest parked listener (B24; [`../specs/server-api.md`](../specs/server-api.md) 5.2 and 7.4). Address a handle to reach a particular session, and keep one PM or driver session per card [reported, field test; by the spec for the routing rule].
- **The Esc gap.** `Stop` does not fire when Esc interrupts a turn, so a session whose turn was interrupted has no wake listener until its next turn ends or the next prompt. The plugin re-arms the listener from a `UserPromptSubmit` hook; whether Claude Code honours `asyncRewake` on that hook is **[unverified]** (a live check, L3 in [`../specs/claude-hooks.md`](../specs/claude-hooks.md) section 9). Tasks stay queued on the server in the meantime.
- **The idle window of a Claude Code session is bounded.** The wake listener runs inside a hook whose timeout is 604800 seconds (7 days) and re-polls in rounds of 900 seconds. When the harness ends the hook at its timeout, nothing re-arms the listener until the session's next completed turn or its next `SessionStart`. A session left idle for longer than that stops being woken, and its tasks stay queued on the server [by the spec, server-api 7.6; plan decision BP2; not exercised over that long a time].
- **Blocking tool calls are capped at 50 seconds.** `a2a_wait` (`timeout_seconds`) and `a2a_send` (`wait_seconds`) block inside one MCP tool call, and Claude Code's per-call limit is 60 seconds and agy's is 180 seconds. The server caps both to `server.max_wait_s` (default 50, at most 55, not refused when you ask for more, and a key of `config.json`, section 2). A longer wait means calling again [plan decision BP8, Z15; measured limits in server-api 4.5].
- **agy has no idle wake unless you opt in (Z23).** By default a pending task shows at agy's next model call (the `PreInvocation` hook), at session start (the injected instruction) and on demand (`a2a_wait`), and an idle agy session is not woken. An agy session whose user asked it to arm the listener (skill `a2a-wake`, `bin/a2a-agy-listen`) is woken while idle, and `a2a_wake_off` switches that off; the listener has no timer (it ends on a wake, a supersede, when its owner process is gone, or silently after 7 days at most, when agy may resume the session once [unverified: needs a live check]), there is no heartbeat, and a CLI close or restart stops it, so a resumed session must re-arm ([`../specs/agy-hooks.md`](../specs/agy-hooks.md) section 11). The live wake checks in agy are still open (the PM's tasklist, 2026-11-29).
- **Binding is an assertion by a key holder.** A session binds to a handle by presenting a key; the server cannot tell two sessions sharing one key apart other than by the handle they assert, and `a2a_hello(handle)` lets a key holder claim any handle of its card. It is not authentication of a session.
- **Tasks are parked, never executed.** The server does not run, drive or message any harness.
- **Wake budget.** At most 20 wakes per handle per hour (`server.wake_budget_per_h` in `config.json`, section 2); past that, tasks wait for the next turn.
- **One server process, one worker, one workstation at stage s1.** Sessions on two machines need stage `s2`, which is not built.
- **The dump is a snapshot, nightly only where a loop runs.** With a nightly loop, up to about a day of tasks can be lost on a total failure of the volume; with dumps on demand (the dev machine, Z29), everything since the last dump. There is no point-in-time restore.
- **No public exposure is available.** The stage flip, the 8121 listener and Tailscale identity are not built; `expose check` is built and fails three checks at `s1` (section 13).

## 17. Still unverified

What no run covered, so far as this runbook and the specs it rests on go:

- Some behaviour of Claude Code or agy against this server: `asyncRewake` on `UserPromptSubmit` after Esc, a GUI-launched Claude through the `headersHelper` (G5b), the real background listener (L8), the agy idle wake in a live session, `"type": "http"` in agy's global MCP file, `agy plugin validate --strict` on current `main`. The two harness installs and the live task exchanges of the field test (2026-11-28 and 2026-11-29) are [reported by the PM], not re-run by the author of this runbook.
- The second restic job on the always-on host, and `restic` itself.
- A Postgres upgrade, and a restore into the real stack's volume.
- Rotation of the server's database password.
- The stage flip, the 8121 listener, Tailscale identity, the Cloudflare route. `expose check` was read at `s1` only (section 13).
- The SDK upgrade routine as a whole, and the SP5 driver.
- The doctor and the hook scripts on macOS (BSD `stat`, `sed`, `tr`) [by the doctor spec].
