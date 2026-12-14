# The coordination config file (`config.json`)

Status: built in plugin and server 0.3.0 (work stream WS-C, decided by the user in a `/clarify` session on 2026-12-06). This is the contract of every setting of the server, the hooks and the tools. The tables in section 8 are generated from the schema and a test fails when this text and the schema differ (`tests/test_config_docs.py`).

## 1. What it is

One JSON file holds every setting that is not a secret and not a bootstrap value:

- **Host path:** `~/.config/a2a-coord/config/config.json` (`$XDG_CONFIG_HOME` respected). `A2A_CONFIG_FILE` names another path.
- **Container path:** `/config/config.json`. Compose bind-mounts the host directory `${A2A_CONFIG_DIR}` read-only at `/config` (the directory that already holds `cards.yaml`), so the server reads the same file through the mount it already has.
- **Never mount the parent directory.** `~/.config/a2a-coord/` also holds `keys/` and `secrets/`. `A2A_CONFIG_DIR` points at the `config/` directory inside it and at nothing wider.
- **Mode 0600**, owned by you, no secret inside it. A key file stays where it is; the config may hold its path (`harnesses.<h>.key_file`), never a key.
- **One schema** (`servers/coordination/src/coordination/config_schema.json`) drives validation, defaults, `a2a-coord config list`, the doctor and the tables below.

## 2. Format

```json
{
  "server":   { "session_idle_ttl_h": 12, "exposure_stage": "s1" },
  "client":   { "server_url": "http://127.0.0.1:8120", "listen_round_s": 900 },
  "harnesses": {
    "claude-code": { "card": "claude-code@<machine>" },
    "antigravity": { "card": "antigravity@<machine>", "key_file": "~/.config/a2a-coord/keys/antigravity.key" }
  }
}
```

- `server`: read by the server at start. `client`: read by the hooks, the doctor and the CLI. `harnesses.<claude-code|antigravity>`: the per-harness keys, and a per-harness value for any `client` key.
- Every section and key is optional in the file; `a2a-coord config init` writes all of them at their defaults.
- A key that is not in the schema, a section that is not `server`, `client` or `harnesses`, a value of the wrong type or outside its bounds, and a cross-key constraint that fails (for example `server.wait_default_s` above `server.max_wait_s`) are errors that name the key. Nothing is clamped and nothing falls back to a default silently.

## 3. Precedence and environment variables

Per key, highest first:

1. **Environment**, only for a key the schema marks `env override` (two: `server.log_level` as `A2A_LOG_LEVEL`, and `client.a2a_route` as `A2A_ROUTE`, which is reserved for the Z36 work streams and has no reader yet). `harnesses.antigravity.listen_max_s` (the old `A2A_LISTEN_MAX_S`) is **not** an env override: a positive value lifts the listener's owner-is-pid-1 refusal, so it is a file-only security key. An invalid value is an error, not a fallback.
2. `harnesses.<harness>` in the file.
3. The `client` or `server` section in the file.
4. The schema default.

Environment variables remain only for:

- **Bootstrap**: where the file is (`A2A_CONFIG_FILE`, `A2A_CONFIG_DIR`), the user and group of the container, the ports, the paths of secret files, the database URL and the compose plumbing. They cannot be in the file because they say where to find it, or they are secrets.
- **Per job**: `A2A_OWNER_PID`. (`A2A_LISTEN_BACKGROUND`, the opt-in of 0.2.x and 0.3.0, is an ignored variable since 0.3.1: decision Z39, a background session listens like an attended one.)
- **Tests**: `A2A_TEST_*` and `A2A_TCK_*`.

Any other `A2A_*` variable is **ignored**, whatever it holds. `bin/a2a-doctor` lists each one it finds and the config key it maps to. The old `~/.config/a2a-coord/settings` file is no longer read; the doctor names it and the key each of its lines maps to.

## 4. Changing it

- **By hand**: edit the file, then `bin/a2a-config validate`.
- **With the CLI**: `bin/a2a-config list|get|set|unset|validate|init|docs`, a wrapper for `a2a-coord config ...` that runs on the host through `uv`, never over the admin socket and never inside the container (the mount is read-only).
  - `list` shows each key's effective value, its source (`env`, `harness`, `section` or `default`), its bounds and its flags (`security`, `restart needed`).
  - `set` and `unset` check the value against the schema (type, bounds, constraints) and write nothing when it is invalid. The write is atomic (a temporary file in the same directory, fsync, mode 0600, rename).
  - A key flagged `security` needs a real terminal on standard input and output, no agent-session variable in the environment, and the phrase `set <key name>` (or `unset <key name>`) typed on `/dev/tty`. There is no flag that skips it. **This is friction against accidents and scripted calls, not proof of a human, and it binds only `a2a-coord config set` and `unset`.** Any process that runs as you, an agent's shell included, can edit the 0600 file by hand, and the hooks and the server accept the result (the mode and owner rule of section 5 only keeps other accounts out). The residual risk is an agent editing `server.allow_writes`, `server.exposure_stage` or `client.server_url` directly; `bin/a2a-config list` shows which security keys differ from their default.
- **No MCP tool and no skill writes this file.** The server mounts it read-only.
- **When it takes effect**: the server reads the file only when it starts. After changing a `server.*` key run `docker compose restart coordination`. A hook reads the file at each run, so `client.*` and `harnesses.*` keys apply at the next hook run (a running listener keeps the values it started with).

## 5. A missing or invalid file

There is no silent default for a missing file.

| who | missing or invalid `config.json` |
| --- | --- |
| the server | exits non-zero at start with one line naming the file and the fix: `config file <path> is missing: create it with `a2a-coord config init`` or `config file <path> is invalid: <first problem>; fix: a2a-coord config validate` |
| a hook (`a2a-register`, `a2a-pending`, `a2a-listen`, `a2a-agy-session`, `a2a-agy-pending`, `a2a-agy-listen`) | writes one line to its log naming the file and the fix, prints the constant line `[a2a] config.json is missing or invalid: run bin/a2a-doctor` where the hook prints a line at all, and exits 0 so the harness is never wedged. It never prints any content of the file. |
| `bin/a2a-doctor` | `FAIL` with the fix (`bin/a2a-config init` for a missing file, `bin/a2a-config validate` for an invalid one) |

A hook also refuses a file it cannot trust, the rule the old settings file had: a file you do not own, or one with a group or other write bit, is treated as invalid (another account could otherwise change `client.server_url` and collect the bearer key). **The server refuses it too**, at start, with one line naming the file and the fix (`is writable by group or others (mode 664); fix: chmod 600 on the host`, or `is owned by uid N, not by the account that runs the reader`). A checkout under umask 002 leaves the repository's `config/config.json` at 0664, and the server then refuses to start: run `chmod 600 config/config.json` (under umask 022 the file is 0644 and is accepted). The file is bind-mounted, so the container sees the numeric owner of the host file: compose runs the server as `${A2A_UID}:${A2A_GID}`, which is your own id on rootful Docker and `0` under rootless Docker (where you are container root), and in both cases the owner matches; a file owned by root is trusted too. A root container (`A2A_UID=0` on rootful Docker) reading a file you own is refused: run it as the file's owner.

**First file.** On a fresh install run `bin/a2a-config init`: it writes a valid file with every key at its default, mode 0600, and refuses to overwrite an existing file. Because it writes **every** key, an initialised file pins every default: the `A2A_PORT`-based derivation of `server.allowed_hosts` and `server.public_url` (which applies only when those keys are absent) never applies to it, and a later release that changes a default does not reach an install that was initialised before (delete a key with `bin/a2a-config unset <key>` to follow the default again). The doctor prints that command when the file is missing. `docker compose up` needs the file in `${A2A_CONFIG_DIR}` (the repository's `config/config.json` is a valid defaults file for a plain checkout).

## 6. `jq` is a hard dependency

The hooks and the doctor read the file with `jq` (the schema is read with `jq` too). A missing `jq` is a doctor `FAIL` and a log line in the hook, never a silent default. Install it (`apt install jq`, `brew install jq`).

## 7. Upgrading to 0.3.0 (hard cut)

0.3.0 removes the old sources in one release: about 70 `A2A_*` tunables and the settings file stop being read. There is no bridge, no `config migrate` and no deprecation fallback. Before the first 0.3.0 start, write `config.json` by hand (`bin/a2a-config init`, then `set` the keys you had changed; the "old env var or literal" column of the table below says which key replaces which variable), and remove the removed variables from `.env` and from compose overrides.

## 8. Inventory

### 8.1 Keys

Class: `file only` keys are set in the file; an `env override` key can also be set in the environment for one run. `security` keys need a terminal and a typed phrase to change through the CLI. A `client` key can also be set per harness (`harnesses.<h>.<name>`) unless its "takes effect" is `none`.

**Reserved keys.** A key whose "what it does" starts with "Reserved for" is not in effect yet. The keys marked WS1-WS5 belong to the addressing and peer-trust design (`addressing-and-peer-trust.md` section 10, decisions Z36 and Z37; that spec is not on `main` yet, so it is not linked here). It is in the schema so the file, `config validate`, `config list` and the doctor already know it, but it has no effect yet: nothing reads it, or (the retention keys `server.retention_interval_s`, `server.retention_batch` and `server.retain_days`, which a `RetentionJob` would read) the server does not start the job; `server.deploy_host` has no reader either. Setting such a key changes nothing until its work stream lands. Names are flat inside their section, so the spec's dotted `approval.ttl_h` is `server.approval_ttl_h` here (and `listener.agy_max_s` and `listener.agy_safety_cap_s` are `harnesses.antigravity.listen_max_s` and `harnesses.antigravity.listen_safety_cap_s`, which exist today). Every security key of that design is file-only on the host: no environment form, no MCP tool, no skill and no admin-socket command writes it, and `config set` is a host command with a terminal and a typed phrase.

<!-- config:begin keys -->
| key | default | bounds | class | security | takes effect | old env var or literal | what it does |
| --- | --- | --- | --- | --- | --- | --- | --- |
| `server.env` | `"dev"` | dev\|live | file only | yes | server restart | A2A_ENV | Environment label. `live` turns on the live-only start-up checks. |
| `server.exposure_stage` | `"s1"` | s1\|s2\|s3 | file only | yes | server restart | A2A_EXPOSURE_STAGE | Exposure stage: s1 loopback only, s2 and s3 add the public listener and tailnet identity. |
| `server.allow_writes` | `false` | true\|false | file only | yes | server restart | A2A_ALLOW_WRITES | Register the MCP write tools (a2a_send, a2a_respond, a2a_cancel). |
| `server.allowed_hosts` | `["127.0.0.1:8120", "localhost:8120"]` | list of strings | file only | yes | server restart | A2A_ALLOWED_HOSTS | Host header values the server accepts. When the key is absent and the bootstrap A2A_PORT is not 8120, the default is 127.0.0.1:<port> and localhost:<port>. |
| `server.allowed_origins` | `[]` | list of strings | file only | yes | server restart | A2A_ALLOWED_ORIGINS | Origin header values the server accepts on browser-style requests. Empty: none. |
| `server.trusted_proxy_ips` | `[]` | list of strings (CIDR) | file only | yes | server restart | A2A_TRUSTED_PROXY_IPS | IP addresses or CIDR ranges whose forwarded headers are trusted. Empty: none. |
| `server.public_url` | `"http://127.0.0.1:8120"` | url | file only | yes | server restart | A2A_PUBLIC_URL | URL the Agent Cards advertise. When the key is absent and the bootstrap A2A_PORT is not 8120, the default is http://127.0.0.1:<port>. |
| `server.public_listen` | `null` | text | file only | yes | server restart | A2A_PUBLIC_LISTEN | Public listener address host:port. null follows the stage (off at s1, on at s2 and s3); an empty string is off; a value is on. |
| `server.deploy_host` | `"local"` | text | file only | no | server restart | A2A_DEPLOY_HOST | Reserved for a reader in status and audit (none exists yet): it has no effect yet. A label for where the server runs. Never a trust input. |
| `server.cards_file` | `"/config/cards.yaml"` | text | file only | yes | server restart | A2A_CARDS_FILE | Path of the cards file inside the container. |
| `server.push_enabled` | `false` | true\|false | file only | yes | server restart | A2A_PUSH_ENABLED | Turn on push notification delivery. Needs the secret A2A_PUSH_ENC_KEY. |
| `server.push_allow_hosts` | `[]` | list of strings | file only | yes | server restart | A2A_PUSH_ALLOW_HOSTS | Hosts a push webhook may point at. |
| `server.status_enabled` | `false` | true\|false | file only | yes | server restart | A2A_STATUS_ENABLED | Register POST /status for the status client. |
| `server.enforce_tailnet_identity` | `null` | true\|false | file only | yes | server restart | A2A_ENFORCE_TAILNET_IDENTITY | Require the tailnet identity on local-harness keys. null follows the stage (off at s1, on at s2 and s3). |
| `server.log_level` | `"info"` | debug\|info\|warning\|error\|critical | env override `A2A_LOG_LEVEL` | no | server restart | A2A_LOG_LEVEL | Server log level. The environment variable overrides the file for one run. |
| `server.wake_round_s` | `900` | 1..3600 | file only | no | server restart | A2A_WAKE_ROUND_S | Length of one wake long-poll round. |
| `server.wake_budget_per_h` | `20` | 1..1000 | file only | no | server restart | A2A_WAKE_BUDGET_PER_H | Wakes one session may be given per hour. |
| `server.reoffer_after_s` | `600` | 1..86400 | file only | no | server restart | A2A_REOFFER_AFTER_S | First re-offer delay of an unanswered task (it triples each time). |
| `server.reoffer_max` | `5` | 0..100 | file only | no | server restart | A2A_REOFFER_MAX | How many times an unanswered task is offered again. |
| `server.submitted_ttl_h` | `168` | 1..8760 | file only | no | server restart | A2A_SUBMITTED_TTL_H | Hours an unconfirmed SUBMITTED task lives before it is rejected. |
| `server.quarantine_ttl_h` | `72` | 1..8760 | file only | yes | server restart | A2A_QUARANTINE_TTL_H | Hours a remote task is held for human review before it is rejected. |
| `server.working_ttl_h` | `24` | 1..8760 | file only | no | server restart | A2A_WORKING_TTL_H | Hours after its session ended that a WORKING task is failed. |
| `server.session_idle_ttl_h` | `12` | 1..8760 | file only | no | server restart | A2A_SESSION_IDLE_TTL_H | Hours without a call after which a session is marked ended. |
| `server.retain_days` | `30` | 1..3650 | file only | no | server restart | A2A_RETAIN_DAYS | Reserved for the retention job (the server does not start it yet): it has no effect yet. Days a terminal task is kept before it is purged. |
| `server.max_body_bytes` | `65536` | 1024..16777216 | file only | no | server restart | A2A_MAX_BODY_BYTES | Largest request body. |
| `server.max_wait_s` | `50` | 1..55 | file only | no | server restart | A2A_MAX_WAIT_S | Longest blocking wait an MCP call (a2a_wait, a2a_send wait_seconds) may ask for; at most 55 s because Claude Code's per-call limit is 60 s (agy's is 180 s, measured limits in server-api 4.5). |
| `server.send_block_max_s` | `60` | 1..600 | file only | no | server restart | A2A_SEND_BLOCK_MAX_S | Longest a blocking A2A SendMessage waits for the answer (the A2A protocol path over HTTP, not an MCP tool call, so it is not capped at 55 s like server.max_wait_s; default 60). |
| `server.max_pages` | `16` | 1..64 | file only | no | server restart | MAX_PAGES (service/types.py) | Most pages one result is cut into; content beyond it is named as omitted and a held task that needs more cannot be released. |
| `server.max_result_bytes` | `65536` | 4096..1048576 | file only | no | server restart | MAX_RESULT_BYTES (mcp/frame.py) | Largest MCP tool result frame, nextCursor included (the 64 KiB cap). |
| `server.max_part_bytes` | `32768` | 1024..262144 | file only | no | server restart | MAX_PART_BYTES (mcp/frame.py, service/service.py) | Largest text or data part of a message. |
| `server.max_data_bytes` | `16384` | 1024..262144 | file only | no | server restart | MAX_DATA_BYTES (mcp/tools.py) | Largest serialised `data` object a tool call may carry. |
| `server.max_scan_bytes` | `4194304` | 65536..67108864 | file only | no | server restart | MAX_SCAN_BYTES (mcp/frame.py) | Most part bytes one tool call examines. |
| `server.max_scan_parts` | `1024` | 16..65536 | file only | no | server restart | MAX_SCAN_PARTS (mcp/frame.py) | Most parts one tool call examines. |
| `server.cursor_ttl_s` | `900` | 60..86400 | file only | no | server restart | CURSOR_TTL_S (mcp/tools.py) | Seconds a nextCursor stays usable. |
| `server.wait_default_s` | `30` | 1..55 | file only | no | server restart | WAIT_DEFAULT_S (mcp/tools.py) | a2a_wait default timeout. Must not exceed server.max_wait_s. |
| `server.max_watched_tasks` | `20` | 1..1000 | file only | no | server restart | MAX_WATCHED_TASKS (mcp/tools.py) | Most tasks one a2a_wait watches. |
| `server.max_parts` | `8` | 1..64 | file only | no | server restart | MAX_PARTS (service/service.py) | Most parts in one message. |
| `server.max_history` | `200` | 10..10000 | file only | no | server restart | MAX_HISTORY (service/service.py) | Most messages kept in one task history. |
| `server.max_reason_bytes` | `1024` | 64..65536 | file only | no | server restart | MAX_REASON_BYTES (service/service.py) | Longest cancel or reject reason. |
| `server.held_per_peer_max` | `20` | 1..1000 | file only | yes | server restart | MAX_HELD_PER_PEER (service/quotas.py) | Held tasks one remote peer may have at once. |
| `server.sends_per_window` | `10` | 1..1000 | file only | yes | server restart | SENDS_PER_WINDOW (service/quotas.py) | Sends one peer may make per send window. |
| `server.send_window_s` | `60` | 1..3600 | file only | no | server restart | WINDOW_S (service/quotas.py) | Length of the send-rate window. |
| `server.held_quota_retry_after_s` | `60` | 1..3600 | file only | no | server restart | HELD_QUOTA_RETRY_AFTER_S (service/service.py) | Retry-After sent when the held-task quota is full. |
| `server.wake_park_limit` | `30` | 1..1000 | file only | no | server restart | PARK_LIMIT (wake/rules.py) | Times one listener may park per park window. |
| `server.wake_park_window_s` | `60` | 1..3600 | file only | no | server restart | PARK_WINDOW_S (wake/rules.py) | Length of the park-rate window. |
| `server.wake_recheck_s` | `20` | 1..600 | file only | no | server restart | RECHECK_S (wake/service.py) | How often a parked listener looks again for a wake nobody announced. |
| `server.wake_antiloop_streak` | `3` | 1..100 | file only | no | server restart | ANTI_LOOP_STREAK (wake/rules.py) | Consecutive wakes for the same pending set before the anti-loop hold. |
| `server.wake_antiloop_hold_h` | `1` | 0.1..168 | file only | no | server restart | ANTI_LOOP_HOLD (wake/rules.py) | Hours the anti-loop hold lasts. |
| `server.wake_announce_repeat_s` | `600` | 10..86400 | file only | no | server restart | ANNOUNCE_REPEAT (wake/rules.py) | Seconds before an unchanged pending count is announced again. |
| `server.wake_confirm_window_s` | `120` | 10..3600 | file only | no | server restart | CONFIRM_WINDOW (wake/service.py) | Seconds a wake may go unconfirmed before it counts as lost. |
| `server.wake_shutdown_retry_after_s` | `5` | 1..600 | file only | no | server restart | SHUTDOWN_RETRY_AFTER_S (wake/outcomes.py) | Retry-After for a listener answered during shutdown. |
| `server.stale_dump_after_h` | `36` | 1..8760 | file only | no | server restart | STALE_AFTER_H (backup_status.py) | A dump older than this many hours is flagged stale. |
| `server.retention_interval_s` | `3600` | 60..86400 | file only | no | server restart | DEFAULT_INTERVAL_S (store/retention.py) | Reserved for the retention job (the server does not start it yet): it has no effect yet. How often the retention sweep runs. |
| `server.retention_batch` | `500` | 10..100000 | file only | no | server restart | DEFAULT_BATCH (store/retention.py) | Reserved for the retention job (the server does not start it yet): it has no effect yet. Rows one retention sweep step deletes. |
| `server.remote_rejected_retain_h` | `24` | 1..8760 | file only | no | server restart | REMOTE_REJECTED_AFTER (store/retention.py) | Hours a rejected remote task is kept. |
| `server.max_mcp_sessions` | `4096` | 16..1000000 | file only | no | server restart | MAX_MCP_SESSIONS (mcp/sessions.py) | Most MCP sessions kept in memory. |
| `server.max_mcp_sessions_per_key` | `256` | 1..100000 | file only | yes | server restart | MAX_MCP_SESSIONS_PER_KEY (mcp/sessions.py) | Most MCP sessions per API key. |
| `server.active_window_min` | `15` | 1..1440 | file only | no | server restart | ACTIVE_WINDOW (service/directory.py) | Minutes after its last call that a session still counts as active. |
| `server.auth_failure_window_s` | `60` | 1..3600 | file only | no | server restart | DEFAULT_AUTH_FAILURE_WINDOW_S (audit/log.py) | Length of the auth-failure sampling window. |
| `server.admin_read_timeout_s` | `30` | 1..600 | file only | no | server restart | READ_TIMEOUT_S (admin/server.py) | How long the admin socket waits for a request line. |
| `server.push_timeout_s` | `5` | 1..60 | file only | no | server restart | TIMEOUT_S (a2a/push.py) | Connect and read timeout of a push delivery. |
| `server.push_max_configs_per_task` | `3` | 1..32 | file only | no | server restart | MAX_CONFIGS_PER_TASK (a2a/push.py) | Most push configurations per task. |
| `server.db_pool_size` | `5` | 1..200 | file only | no | server restart | POOL_SIZE (store/engine.py) | Database connection pool size. |
| `server.db_max_overflow` | `10` | 0..200 | file only | no | server restart | MAX_OVERFLOW (store/engine.py) | Extra connections the pool may open under load. |
| `server.db_pool_timeout_s` | `30` | 1..600 | file only | no | server restart | POOL_TIMEOUT_S (store/engine.py) | Seconds to wait for a pool connection. |
| `server.db_connect_timeout_s` | `10` | 1..600 | file only | no | server restart | CONNECT_TIMEOUT_S (store/engine.py) | Seconds the database driver waits to open one connection. |
| `server.sweep_interval_s` | `60` | 1..86400 | file only | no | server restart | interval_s=60.0 (service/service.py run_forever) | Seconds between passes of the TTL sweep (expired tasks, idle sessions, expired holds). |
| `server.key_rotate_grace_h` | `24` | 1..720 | file only | yes | server restart | DEFAULT_GRACE (admin/keyadmin.py) | Default hours an old key keeps working after a rotation. |
| `server.key_min_expires_h` | `1` | 1..720 | file only | yes | server restart | MIN_EXPIRES (admin/keyadmin.py) | Shortest lifetime a key may be created with. |
| `server.approval_ttl_h` | `24` | 1..72 | file only | yes | server restart | new in Z36 (addressing-and-peer-trust.md 10: approval.ttl_h) | Reserved for WS1-WS5: it has no effect yet. Hours an approval of a held task stays valid (the approval cap). |
| `server.approval_max_active_per_session` | `10` | 1..100 | file only | yes | server restart | new in Z36 (approval.max_active_per_session) | Reserved for WS1-WS5: it has no effect yet. Most approvals one session can have active at once (quota of approve and release-act). |
| `server.approval_view_ttl_s` | `900` | 60..3600 | file only | yes | server restart | new in Z36 (approval.view_ttl_s) | Reserved for WS1-WS5: it has no effect yet. Seconds a recorded page view and its view-bound nonce stay valid. |
| `server.approval_max_followups` | `5` | 0..50 | file only | yes | server restart | new in Z36 (approval.max_followups; proposed, awaiting the user's ruling) | Reserved for WS1-WS5: it has no effect yet. Originator follow-ups one task-wide approval covers; 0 means no carry-over. |
| `server.alias_stale_after_s` | `900` | 60..86400 | file only | yes | server restart | new in Z36 (alias.stale_after_s); equals the active window today | Seconds of silence after which an alias holder counts as stale. |
| `server.alias_max_per_card` | `32` | 1..256 | file only | no | server restart | new in Z36 (alias.max_per_card) | Aliases one card may register. |
| `server.state_write_limit_per_min` | `30` | 1..600 | file only | no | server restart | new in Z36 (state.write_limit_per_min) | Session state writes per minute (POST /sessions/state limit). |
| `server.state_working_max_s` | `3600` | 60..86400 | file only | no | server restart | new in Z36 (state.working_max_s) | Seconds after which a hook-reported working state is derived as unknown on read. |
| `client.server_url` | `"http://127.0.0.1:8120"` | url | file only | yes | next hook run | A2A_SERVER_URL | Server URL the hooks, the doctor and the CLI talk to. Plain http only to loopback (the bearer key is never sent in cleartext elsewhere). |
| `client.listen_round_s` | `900` | 1..900 | file only | no | next hook run | A2A_ROUND_S | Length of one listener round. |
| `client.listen_poll_s` | `1` | 1..60 | file only | no | next hook run | A2A_POLL_S | Owner-watch tick of a listener. |
| `client.listen_backoff_max_s` | `60` | 1..3600 | file only | no | next hook run | A2A_BACKOFF_MAX_S | Longest listener backoff after a failed call. |
| `client.listen_backoff_reset_s` | `10` | 1..3600 | file only | no | next hook run | A2A_BACKOFF_RESET_S | A call that lasted at least this long resets the backoff. |
| `client.listen_retry_410_s` | `15` | 0..3600 | file only | no | next hook run | A2A_410_RETRY_S | Window after start in which a 410 is retried. |
| `client.listen_connect_timeout_s` | `10` | 1..120 | file only | no | next hook run | literal 10 in a2a-listen and a2a-agy-listen | Connect timeout of the wake long-poll. |
| `client.listen_round_grace_s` | `30` | 1..300 | file only | no | next hook run | literal 30 in a2a-listen and a2a-agy-listen | Seconds added to the round length for the curl --max-time of one round. |
| `client.pending_connect_timeout_s` | `1` | 0.1..4 | file only | no | next hook run | literal 1 in a2a-pending | Connect timeout of the pending-count hook. |
| `client.pending_max_time_s` | `2` | 0.1..4 | file only | no | next hook run | literal 2 in a2a-pending | Total time limit of the pending-count hook call. |
| `client.register_connect_timeout_s` | `2` | 0.1..8 | file only | no | next hook run | literal 2 in a2a-register | Connect timeout of the session registration call. |
| `client.register_max_time_s` | `5` | 0.1..9 | file only | no | next hook run | literal 5 in a2a-register | Total time limit of the session registration call. |
| `client.end_connect_timeout_s` | `1` | 0.1..1.5 | file only | no | next hook run | literal 1 in a2a-register and a2a-listen | Connect timeout of the end-of-session and touch calls. |
| `client.end_max_time_s` | `1` | 0.1..1.5 | file only | no | next hook run | literal 1 in a2a-register and a2a-listen | Total time limit of the end-of-session and touch calls. |
| `client.cli_connect_timeout_s` | `5` | 0.5..120 | file only | no | none | CONNECT_TIMEOUT_S (cli/client.py) | Connect timeout of the a2a-coord admin socket client. |
| `client.cli_reply_timeout_s` | `60` | 1..600 | file only | no | none | REPLY_TIMEOUT_S (cli/client.py) | Reply timeout of the a2a-coord admin socket client. |
| `client.a2a_route` | `"shortest"` | shortest\|a2a-first | env override `A2A_ROUTE` | no | next hook run | new in Z36 (a2a.route) | Reserved for WS1-WS5: it has no effect yet. How the /a2a:to skill chooses a route: shortest, or a2a-first. |
| `client.picker_max_candidates` | `40` | 4..200 | file only | no | next hook run | new in Z36 (picker.max_candidates) | Reserved for WS1-WS5: it has no effect yet. Length of the pick list of the /a2a:to skill. |
| `client.picker_preview_chars` | `400` | 80..2000 | file only | no | next hook run | new in Z36 (picker.preview_chars) | Reserved for WS1-WS5: it has no effect yet. Characters of the message preview in the /a2a:to dialog. |
| `client.hook_connect_timeout_s` | `1` | 1..5 | file only | no | next hook run | new in Z36 (hook.connect_timeout_s) | Reserved for WS1-WS5: it has no effect yet. Connect limit of the a2a-state hook call. |
| `client.hook_max_time_s` | `2` | 1..10 | file only | no | next hook run | new in Z36 (hook.max_time_s) | Reserved for WS1-WS5: it has no effect yet. Total time limit of the a2a-state hook call. |
| `harnesses.<h>.card (claude-code, antigravity)` | `null` | card | file only | no | next hook run | A2A_CARD (claude-code), A2A_AGY_CARD (antigravity) | This machine's card for the harness. null: <harness>@<short host name>. |
| `harnesses.<h>.key_file (claude-code, antigravity)` | `null` | text | file only | yes | next hook run | A2A_KEY_FILE (claude-code), A2A_AGY_KEY_FILE (antigravity) | Path of the harness key file (a path only, never a key). null: ~/.config/a2a-coord/keys/<harness>.key. |
| `harnesses.<h>.listen_max_s (antigravity)` | `0` | 0..604800 | file only | yes | next hook run | A2A_LISTEN_MAX_S (the Z36 spec name is listener.agy_max_s) | agy listener lifetime in seconds with the loud expiry line, 0 or 1 up to harness.listen_safety_cap_s; 0 means none was asked for (the silent safety cap ends it). A positive value lifts the owner-is-pid-1 refusal, so the key is a security key and has no environment form. |
| `harnesses.<h>.listen_safety_cap_s (antigravity)` | `604800` | 60..604800 | file only | yes | next hook run | A2A_LISTEN_SAFETY_CAP_S (the Z36 spec name is listener.agy_safety_cap_s) | The silent safety cap of the agy listener, 7 days by default and 7 days at most (0.2.13 never lengthened it; a longer cap depends on how long agy lets a command run, which is unverified, so raising the maximum needs a live check or the user's explicit approval). The owner-is-pid-1 refusal without a positive harness.listen_max_s stays. |
| `harnesses.<h>.session_connect_timeout_s (antigravity)` | `1` | 0.05..8 | file only | no | next hook run | A2A_AGY_CONNECT_TIMEOUT (a2a-agy-session) | Connect timeout of the agy SessionStart registration. |
| `harnesses.<h>.pending_connect_timeout_s (antigravity)` | `0.2` | 0.05..4 | file only | no | next hook run | A2A_AGY_CONNECT_TIMEOUT (a2a-agy-pending) | Connect timeout of the agy PreInvocation pending call. |
| `harnesses.<h>.max_time_s (antigravity)` | `2` | 0.2..4 | file only | no | next hook run | A2A_AGY_MAX_TIME | Total time limit of the agy hook calls. |
<!-- config:end keys -->

### 8.2 Environment variables that remain

<!-- config:begin bootstrap -->
| variable | class | default | purpose |
| --- | --- | --- | --- |
| `A2A_CONFIG_FILE` | bootstrap | `<config dir>/config.json` | Path of config.json. Host: ~/.config/a2a-coord/config/config.json (XDG_CONFIG_HOME respected). Container: /config/config.json. |
| `A2A_CONFIG_DIR` | bootstrap | `./config` | Compose: host directory mounted read-only at /config (cards.yaml, config.json). Never the parent of keys/ or secrets/. |
| `A2A_UID` | bootstrap | `10001` | Compose: user id of the server container. |
| `A2A_GID` | bootstrap | `10001` | Compose: group id of the server container. |
| `A2A_PORT` | bootstrap | `8120` | Compose: host loopback port of the server. |
| `A2A_PUBLIC_PORT` | bootstrap | `8121` | Compose: host port of the public listener (s2 and later). |
| `A2A_LISTEN` | bootstrap | `0.0.0.0:8120` | Address the server binds inside the container. |
| `A2A_DB_URL` | bootstrap | `postgresql+asyncpg://coordination@postgres:5432/coordination` | Database URL, no password in it. |
| `A2A_DB_PASSWORD_FILE` | bootstrap | `/run/secrets/a2a_db_password` | Secret path of the database password. |
| `A2A_KEY_PEPPER_FILE` | bootstrap | `/run/secrets/a2a_key_pepper` | Secret path of the key pepper. |
| `A2A_KEY_PEPPER_SECRET_FILE` | bootstrap | `/dev/null` | Compose: host file mounted as the pepper secret. |
| `A2A_KEY_PEPPER` | bootstrap | `` | Secret (deprecated plain pepper); a secret never goes into config.json. |
| `A2A_PUSH_ENC_KEY` | bootstrap | `` | Secret for push configuration encryption; never in config.json. |
| `A2A_SECRETS_DIR` | bootstrap | `~/.config/a2a-coord/secrets` | Host directory of the secret files. |
| `A2A_DUMP_LAST_OK_FILE` | bootstrap | `/var/lib/a2a-backup/last_ok` | Path of the dump sidecar's last_ok file inside the container. |
| `A2A_DUMP_DIR` | bootstrap | `~/.local/share/a2a-coord/dumps` | Compose: host directory of the dump files. |
| `A2A_BACKUP_AT` | bootstrap | `02:00` | Compose: nightly time of the dump sidecar. |
| `A2A_TZ` | bootstrap | `UTC` | Compose: time zone of the dump sidecar. |
| `A2A_ADMIN_SOCKET` | bootstrap | `/run/a2a/admin.sock` | Admin socket path inside the container. |
| `A2A_COMPOSE_FILE` | bootstrap | `<plugin>/docker-compose.yml` | Compose file the host commands use. |
| `A2A_COMPOSE_PROJECT` | bootstrap | `coordination` | Compose project name the host commands use. |
| `A2A_STATE_DIR` | bootstrap | `${XDG_STATE_HOME:-~/.local/state}/a2a-coord` | Hooks: where markers and the logs live. |
| `A2A_PROC_DIR` | bootstrap | `/proc` | Hooks: where the owner's /proc/<pid>/status is read (a test seam). |
| `A2A_OWNER_PID` | per job | unset | Pid whose death ends a listener; default CLAUDE_PID, else the parent pid. |
| `A2A_LOG_LEVEL` | env override | key `server.log_level` | Wins over the file for one run. |
| `A2A_ROUTE` | env override | key `client.a2a_route` | Wins over the file for one run. |
| `A2A_TEST_*` | tests | unset | Test seams; never read by a running install. |
| `A2A_TCK_*` | tests | unset | Test seams; never read by a running install. |
<!-- config:end bootstrap -->

### 8.3 Constants triage

Every number or string that is not a key of the table above stays in code on purpose. The rule: something an operator could reasonably change (a limit, a duration, a budget, a threshold, a cap, an interval) is a key; protocol versions, key and hash lengths, regular expressions, file modes, the typed-phrase length and wire formats stay.

<!-- config:begin constants -->
| constant | where | value | why it stays in code |
| --- | --- | --- | --- |
| `SUPPORTED_VERSIONS` | mcp/server.py | 2025-11-25, 2025-06-18, 2025-03-26 | MCP protocol versions. |
| `A2A_DOMAIN, A2A_JSON` | a2a/errors.py, a2a/rest.py | a2a-protocol.org, application/a2a+json | Wire format. |
| `KEY_ID_LEN, SECRET_LEN` | auth/keys.py | 8, 43 | Key format: the length of an id and of a secret is part of the key format and of its hash. |
| `PHRASE_CHARS` | admin/protocol.py | 6 | Length of the typed confirmation: a security rule, not an operator knob. |
| `SOCKET_MODE` | admin/server.py | 0o600 | File mode of the admin socket (security). |
| `MAX_LINE` | admin/protocol.py | 256 KiB | Wire bound of the admin protocol. |
| `CEILING_DAYS` | admin/keyadmin.py | 365 (s1), 90 (s2, s3) | Key lifetime ceiling by stage, decision Z14: a security policy fixed by the spec. |
| `MAX_CURSOR_CHARS` | mcp/cursor.py | 16384 | Wire bound of a signed cursor; the cursor key and MAC format stay with the code. |
| `MAX_HEADER_BYTES` | auth/middleware.py | 16 KiB | Wire bound on request headers (security). |
| `MAX_SECRET_FILE_BYTES` | config.py | 65536 | A mistake guard on secret files. |
| `MAX_NAME, MAX_MESSAGE_ID, MAX_CONTEXT_ID, MAX_HARNESS_VERSION, MAX_STR_LEN` | identity/handles.py, service, identity/routes.py, audit/events.py | 39, 128, 36, 64, 256 | Identifier lengths: part of the handle and id formats (spec 5.1). |
| `MAX_ALIASES, MAX_LIST, DEFAULT_LIST, HELD_LIMIT, STALE_OFFER_LIST, MAX_TRACKED, MAX_COUNT` | identity/registry.py, identity/routes.py, admin/review.py, admin/status.py, wake/rules.py, wake/outcomes.py | 8, 200, 100, 200, 20, 4096, 9999 | Internal bookkeeping and display bounds no operator reaches in practice; the list says how many were returned. |
| `TOUCH_RESOLUTION, LAST_USED_RESOLUTION` | identity/registry.py, auth/store.py | 30 s, 60 s | Write throttles of last-seen timestamps: a storage trade-off, not a behaviour. |
| `BUDGET_WINDOW, WAKE_WINDOW` | wake/store.py, admin/status.py | 1 h | The unit of server.wake_budget_per_h (per hour); changing the window changes the meaning of the key. |
| `WORKERS` | app.py | 1 | One worker is a design rule (auth/startup enforces it): in-memory sessions, wake state and the cursor key are per process. |
| `WAIT_POLL_S` | mcp/tools.py, a2a/operations.py | 1.0, 0.5 | Internal poll tick of a blocking wait; trades latency for load inside the process, no operator effect. |
| `READ-only MCP/A2A notices` | mcp/frame.py, mcp/tools.py, a2a/cards.py | text | Fixed security wording (untrusted framing), not tunable. |
| `MAX_RESPONSE_BYTES (push)` | a2a/push.py | 4096 | Body read bound of a push response that is ignored anyway. |
| `CLI/hook byte bounds` | bin/* | input 1 MiB, --max-filesize 65536, log cap 262144, id lengths | Wire and safety bounds of the hook scripts, not tunable. |
| `SDK_TABLES, STATES, SCOPES, ENVS, STAGES, LOG_LEVELS, MODES` | various | enumerations | Vocabulary of the protocol. |
<!-- config:end constants -->

## 9. Verification

- Schema, loader, validation, precedence, bounds refusal, atomic write: `tests/test_configfile.py`.
- `a2a-coord config`: list, get, set, unset, validate, init; security keys refuse a non-terminal and a wrong phrase: `tests/test_cli_config.py`.
- The server refuses to start without a valid file: `tests/test_config.py` and `tests/test_auth_startup.py`.
- Hooks and doctor: missing, invalid and untrusted file, missing `jq`, an unmarked environment variable ignored, the identical constant hook line: `tests/test_doctor.py` and the hook tests.
- The schema and this document agree: `tests/test_config_docs.py`.
