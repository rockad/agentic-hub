# coordination

An A2A (Agent2Agent 1.0.1) coordination server that lets live, side-by-side coding-agent sessions exchange tasks. That means Claude Code and Google Antigravity (`agy`) on the user's workstations (<workstation>, mac), later also remote agents connecting over HTTPS. It is a portable image; production runs on `<storage-host>`, which is always on, so tasks wait there while the workstations are shut down.

## Status

- **S1 has started; planning-only is lifted for S1** (the user's go, 2026-11-11). The S0 spikes are done and the S1 entry gate is satisfied.
- **State on 2026-11-29:** the server and the plugin are both at 0.2.4, the database schema is v7, and the stack runs locally on `<workstation>` at stage s1 (Postgres, the server, the `/mcp`, `/a2a/v1`, `/wake/listen`, `/sessions` and `/status` endpoints, the admin CLI, the dump sidecar, the Claude Code and agy hooks and the doctor are all built and merged) [reported by the master tasklist; the version and schema were read with `a2a-coord status` on 2026-11-29]. What is still open is the S1 exit gate: the full S1-TEST run, the user's live checks and the sign-off ([`docs/runbooks/s1-gate-live-checklist.md`](https://github.com/rockad/agentic-hub/blob/main/plugins/coordination/docs/runbooks/s1-gate-live-checklist.md)). Stages s2 and s3 are not built.
- Work lands on `main` of the `agentic-hub` repository through pull requests; the live status is in [`docs/plans/master-tasklist.md`](https://github.com/rockad/agentic-hub/blob/main/plugins/coordination/docs/plans/master-tasklist.md).
- Decisions of 2026-11-04 and 2026-11-05 are recorded in the master plan, [`docs/plans/master-plan.md`](https://github.com/rockad/agentic-hub/blob/main/plugins/coordination/docs/plans/master-plan.md) (section 11), and in full in the archived consolidated plan. Start with the doc map, [`docs/README.md`](https://github.com/rockad/agentic-hub/blob/main/plugins/coordination/docs/README.md).
  - 13 binding decisions from the `/clarify` session.
  - 12 more on 2026-11-05 (decisions 25 to 36): spike host changes under "borrow and put back", agy hooks in the user-level `~/.gemini/config/hooks.json`, the agy inbox instruction through `SessionStart` `injectSteps` (nothing writes an `AGENTS.md`), hook scripts under `~/.local/share/a2a-coord/<version>/bin/`, card routing and discovery (a path per card plus a public front-desk card; member cards need an API key), strict `A2A-Version`, Claude key delivery from `~/.config/a2a-coord/api-key`, streaming and push deferred, and the go-live importer built during S2 and S3 under one final gate. Two of these were superseded on 2026-11-24 (decisions Z20 to Z22): the hook scripts run from the plugin's own folder instead of a copy under `~/.local/share/`, and keys live in `~/.config/a2a-coord/keys/<harness>.key` instead of `api-key` (see Install).
  - 11 more (decisions 14 to 24) on 2026-11-04: go-live after S3, admin access inside the container, one harness installer (replaced by the two plugin installs, decisions Z20 and Z21), per-machine API keys with a Tailscale identity check, per-peer remote keys, human-only quarantine release, the Cloudflare Tunnel on <storage-host> as the public front door, research clones deleted, a 60 s cap on blocking `SendMessage`, production on <storage-host> (a portable image; dev and spikes on <workstation>), and service-issued API keys that never enter chezmoi-managed files.
  - The later decisions (the Z series, up to Z30 on 2026-11-29) are in master-plan section 12.3. The open items are in the tasklist, not here.

## What it is

One server process, one Postgres database (a service of the same compose project; SQLite was the first plan and was replaced by decision D-A, 2026-11-09), several doors.

- The server speaks A2A 1.0.1 (all 11 core operations, JSON-RPC and REST) on top of `a2a-python` (>=1.3.0), using its versioned `DatabaseTaskStore`.
- Each harness and machine has one Agent Card (`claude-code@<workstation>`, `antigravity@<workstation>`). Each live session has a handle under its card (`claude-code@<workstation>/<name>~<sid8>`, round-4 X1: `~` plus the first 8 hex characters of the session id).
  - Addressing a handle reaches that session.
  - Addressing a card reaches the newest live listener, otherwise the task is queued. With two live sessions of one card, a card-addressed task therefore wakes only one of them (B24): keep one driver session per card, or address a handle.
  - `a2a_peers` lists the live handles with their liveness and a display-only `job` label: the id of the Claude Code background job a session registered from, or `null` (Z27, 0.2.4). It is a label, never an address.
  - Handles are our extension; the mapping to A2A (`contextId` and `metadata`) is documented in the specs.
- Sessions use MCP tools served by the same process at `/mcp` (streamable HTTP). Write tools are behind an opt-in flag.
- Claude Code idle sessions are woken by an `asyncRewake` hook that long-polls `/wake/listen`. agy sessions are not woken while idle by default; they see pending tasks at the next model call. An agy session whose user asks it to arm the listener (skill `a2a-wake`, decision Z23, `bin/a2a-agy-listen`) is woken while idle too, and `a2a_wake_off` switches that off ([`docs/specs/agy-hooks.md`](https://github.com/rockad/agentic-hub/blob/main/plugins/coordination/docs/specs/agy-hooks.md) section 11). A background Claude Code session is woken like an attended one since 0.3.1, with nothing to set (decision Z39, see "Background sessions" below).
- A session that **sent** a task is told at its next prompt (Claude Code `UserPromptSubmit`, agy `PreInvocation`) when tasks it sent have an answer it has not read: one constant sentence, `[a2a] M of your sent tasks have an answer. Call a2a_get.`, added to the pending line (decision Z25, plugin 0.2.2). It is a count, not a wake. `a2a_get` or `a2a_wait` on the task clears it, and `a2a_inbox` with `sent: true` lists the tasks you sent. Verified on a stub and on the real server; not yet seen in a live Claude Code or agy session.
- Inbound tasks are parked, never auto-executed. A session takes a task with a tool call.

## Install

This directory is one plugin that both harnesses install with their own command (decisions Z20 and Z21). Each installs from the remote `main` of `rockad/agentic-hub`, never from a copied or symlinked folder, and neither install command edits a shared user-level file. The server must be running (`docker compose up`, port 8120) and you need a `local-harness` API key (`a2a-coord key create`, run on a TTY inside the container; the key is shown once).

The full path from a clean machine (prerequisites, secret files, the cards file, build and start, creating the keys, then the two installs below and `a2a-doctor`) is the [setup guide](https://github.com/rockad/agentic-hub/blob/main/plugins/coordination/docs/runbooks/setup.md). Running it afterwards (backups, restore, key rotation, review, kill switches) is the [operations runbook](https://github.com/rockad/agentic-hub/blob/main/plugins/coordination/docs/runbooks/operations.md).

### Claude Code

```sh
claude plugin marketplace add rockad/agentic-hub
claude plugin install coordination@agentic-hub
```

The plugin brings the hooks (`claude/hooks.json`: `a2a-register`, `a2a-state`, `a2a-listen`, `a2a-pending`) and the MCP entry `a2a-coord` (`claude/mcp.json`; the Claude manifest names both files, as Jev's does, so agy never sees a `hooks/hooks.json` or `.mcp.json` it would warn about; `http://127.0.0.1:8120/mcp`; the credential comes from `"headersHelper": "\"${CLAUDE_PLUGIN_ROOT}/bin/a2a-mcp-headers\""`, which prints `{"Authorization":"Bearer <key>"}` from the key file below).

- Put the key in `~/.config/a2a-coord/keys/claude-code.key`: one line, the key, mode 0600, in a directory of mode 0700 (`install -d -m 700 ~/.config/a2a-coord/keys`, then `(umask 077; ${EDITOR:-vi} ~/.config/a2a-coord/keys/claude-code.key)`). The hooks and the MCP helper both read this one file, so **Claude has no second copy of its key**. There is no `A2A_API_KEY` to export and nothing reads it; a Claude Code started from a desktop launcher or an IDE works like one started from a shell.
- The helper is `bin/a2a-mcp-headers`, wired in `claude/mcp.json`, and both are on `main` (plugin 0.2.4) [verified, `tests/test_mcp_headers.py` and `tests/test_plugin_layout.py`; `a2a-doctor` checks both]. What backs the approach: on 2026-11-24, with Claude Code 2.1.331, a plugin `headersHelper` that read a key file delivered its header, and a real model call of `a2a_hello` through such a helper on the real server returned `bound: true` with no `A2A_API_KEY` in the environment [verified, an experiment, not a test in this repository]. Claude Code runs the helper at session start and on reconnect, once more after a 401 or 403, with a 10 s limit and no caching [documented, Claude Code docs fetched 2026-11-24].
- The helper fails closed: on any problem it prints nothing and exits 1 [verified, `tests/test_mcp_headers.py`: a missing, directory, unreadable, empty or malformed key file].
- Rotating: write the new key to the same file. The hooks and the helper pick it up at once, with no restart [by the documented helper behaviour; the hooks' read of the file is tested, a live rotation was not recorded].
- First use in a Claude Code session (B17): the `a2a_*` tools are deferred tools there, so their schemas are not loaded when the session starts and a direct call fails until they are. In every session, background ones included, call ToolSearch once before the first `a2a_*` call, for example `select:mcp__plugin_coordination_a2a-coord__a2a_hello,mcp__plugin_coordination_a2a-coord__a2a_inbox,mcp__plugin_coordination_a2a-coord__a2a_peers` (add `a2a_send`, `a2a_respond`, `a2a_get` and `a2a_wait` as needed), or search for `a2a`. Then call `a2a_hello` as usual: a resumed or background session must call it once (with `name=` when it has no handle line) before the other `a2a_*` tools work, because its MCP session is new and unbound (B23). This is how Claude Code treats MCP tools and the plugin cannot change it [observed by users, including background sessions; not covered by a test here]. Antigravity has no such step.
- Upgrading from the old layout: for one release the hooks still fall back to `~/.config/a2a-coord/api-key`, and `a2a-doctor` warns and shows how to migrate ([`docs/specs/harness-keys.md`](https://github.com/rockad/agentic-hub/blob/main/plugins/coordination/docs/specs/harness-keys.md), sections 3.3 and 9).

### Antigravity (agy)

```sh
agy plugin install https://github.com/rockad/agentic-hub/tree/main/plugins/coordination
```

`agy plugin validate --strict plugins/coordination` passes with 0 errors and 0 warnings (Claude files moved into `claude/`, and developer guidance moved to [`docs/DEVELOPING.md`](https://github.com/rockad/agentic-hub/blob/main/plugins/coordination/docs/DEVELOPING.md)).

The plugin brings the hooks (`hooks.json` at the plugin root: `./bin/a2a-agy-session` on `SessionStart`, `./bin/a2a-agy-pending` on `PreInvocation`). It brings **no** MCP entry and no key: agy expands only its own placeholders in a plugin's MCP config, not environment variables, so agy's entry is a user-scope server in your global `~/.gemini/config/mcp_config.json`, with the key as a literal `Authorization` header. Add this entry once (merge it into the existing `mcpServers` object by hand or with `agy mcp add`; the plugin never edits the file) and keep the file private:

```json
{
  "mcpServers": {
    "a2a-coord": {
      "type": "http",
      "url": "http://127.0.0.1:8120/mcp",
      "headers": {
        "Authorization": "Bearer a2ak_<env>_<keyid>_<secret>"
      }
    }
  }
}
```

```sh
chmod 600 ~/.gemini/config/mcp_config.json
```

Put the key in `~/.config/a2a-coord/keys/antigravity.key` (one line, mode `0600`, in `~/.config/a2a-coord/keys` mode `0700`: `install -d -m 700 ~/.config/a2a-coord/keys`, then `(umask 077; ${EDITOR:-vi} ~/.config/a2a-coord/keys/antigravity.key)`). The agy hooks read `~/.config/a2a-coord/keys/antigravity.key` (mode `0600`; override: `harnesses.antigravity.key_file` in `config.json`; for one release, a missing canonical file falls back to the first `a2ak_` token in `~/.gemini/config/mcp_config.json` with a `WARN` from `a2a-doctor`).

**Second copy (Z22):** Because agy's MCP client can take only a literal `Authorization` header in `~/.gemini/config/mcp_config.json`, the literal key in `~/.gemini/config/mcp_config.json` is a documented second copy of the key. `a2a-doctor` hash-compares that literal against `~/.config/a2a-coord/keys/antigravity.key` (without printing either) and `WARN`s when they differ; during rotation, replace both inside the grace window. Keep both `~/.config/a2a-coord/keys/antigravity.key` and `~/.gemini/config/mcp_config.json` out of any dotfiles repository and out of chezmoi (decision D24). Because the MCP entry lives outside the plugin, `agy plugin uninstall` does not remove it.

### The config file

Every setting of the server, the hooks and the tools is one JSON file, `${XDG_CONFIG_HOME:-$HOME/.config}/a2a-coord/config/config.json` (`A2A_CONFIG_FILE` names another path), mode 0600, with no secret in it. It is outside the plugin, so installing, updating or reinstalling the plugin loses nothing. The server reads the same file through the `/config` mount of the compose stack. The full contract, every key and the list of old variables each key replaces are in [`docs/specs/config.md`](docs/specs/config.md).

```json
{
  "server":   { "session_idle_ttl_h": 12 },
  "client":   { "server_url": "http://127.0.0.1:8120" },
  "harnesses": {
    "claude-code": { "card": "claude-code@mybox", "key_file": "/home/user/.config/a2a-coord/keys/claude-code.key" },
    "antigravity": { "card": "antigravity@mybox" }
  }
}
```

- Create the first file with `bin/a2a-config init` (every key at its default, mode 0600, never overwrites). Change a value with `bin/a2a-config set <key> <value>` or by editing the file, check it with `bin/a2a-config validate`, list every key with its effective value and source with `bin/a2a-config list`. Keys flagged `security` (for example `client.server_url`) need a real terminal and a typed phrase. No MCP tool and no skill writes the file.
- **Precedence**, per key: environment (only the keys the schema marks `env override`: `A2A_LOG_LEVEL`, and `A2A_ROUTE` read by `/coordination:to` via `bin/a2a-to-config`), then `harnesses.<harness>`, then the `client` or `server` section, then the default. Any other `A2A_*` variable is ignored and `a2a-doctor` names it and the key it maps to. Environment is otherwise only for bootstrap values (where the file is, ports, secret-file paths), the per-job value `A2A_OWNER_PID` and tests.
- **Missing or invalid file:** the server refuses to start with one line naming the file and the fix. A hook logs the same, prints `[a2a] config.json is missing or invalid: run bin/a2a-doctor` where it prints a line at all, and exits 0 so the harness is never wedged. `a2a-doctor` reports a `FAIL`.
- **`jq` is a hard dependency** of the hooks and the doctor: a missing `jq` is a doctor `FAIL` and a log line in the hook, never a silent default.
- **Trust rule:** a hook treats a file you do not own, or one that group or other can write, as invalid (another account could otherwise change `client.server_url` and collect the bearer key).
- `client.server_url` must be `http://` or `https://` with plain URL characters, and curl is called with `--proto =http,https`, so a value can never become a curl option. Plain `http://` is accepted only for `127.0.0.1`, `localhost` and `[::1]`; any other host must be `https://`, so the key is never sent in cleartext to another machine.
- **Upgrading from 0.2.x is a hard cut.** The old `A2A_*` tunables and `~/.config/a2a-coord/settings` stop being read in 0.3.0, with no bridge and no migration command: run `bin/a2a-config init`, then `set` what you had changed ([`docs/specs/config.md`](docs/specs/config.md) section 7).
- A key file keeps its own path and mode (`~/.config/a2a-coord/keys/<harness>.key`, 0600). `harnesses.<harness>.key_file` can name another path. Claude Code strips credential-named environment variables when it spawns `headersHelper`, which is why the path is in the file and not in the environment.
- Relevant hook timing and listener cap keys in `config.json`: `client.hook_connect_timeout_s` (`1`, `1..5`) and `client.hook_max_time_s` (`2`, `1..10`) bound `bin/a2a-state` (`POST /sessions/state`); `harnesses.antigravity.listen_max_s` (`0`, `0..604800`) and `harnesses.antigravity.listen_safety_cap_s` (`604800`, `60..604800`, with `listen_max_s <= listen_safety_cap_s`) bound `bin/a2a-agy-listen`.
- **Interactive routing (`/coordination:to`):** `skills/to/SKILL.md` provides `/coordination:to [filter] [message]` for both harnesses, fetching live targets via `a2a_peers`, presenting a 4-option paginated picker with untrusted-label quoting (`alias:<alias>` vs `name:"<session_name>"`), confirming cross-machine sends, and routing via `SendMessage` or `a2a_send` using `bin/a2a-to-config` (`client.a2a_route` / `A2A_ROUTE`, `client.picker_max_candidates`, `client.picker_preview_chars`).

### Background sessions (no opt-in since 0.3.1)

A Claude Code session started in the background (`claude --bg`) has `CLAUDE_CODE_SESSION_ATTENDED=0`; so does every other non-interactive run (`claude -p`, the SDK, cron, CI). Since 0.3.1 (decision Z39, the user, 2026-12-08, which reverses Z21 item 4 and Z24) such a session registers, runs the listener and is woken like an attended one, with nothing to set. `A2A_LISTEN_BACKGROUND` is not read any more: it is an ignored variable, and `a2a-doctor` says so when it is set.

- **A numeric `CLAUDE_PID` is required** in the background session (the pid of its `claude` process, which Claude Code sets for hooks): without it the listener does not start, because a listener with no real owner pid could outlive its job. `~/.local/state/a2a-coord/listen.log` then says `no numeric CLAUDE_PID or A2A_OWNER_PID`.
- **Cost:** a woken background session spends a model turn per wake like an attended one, and each armed listener is a small process (`sh` plus one `curl`) that is re-armed at every turn. Because `CLAUDE_CODE_SESSION_ATTENDED=0` also covers `claude -p`, SDK, cron and CI runs, those runs now register too when they carry a numeric `CLAUDE_PID`. The limits are unchanged: the owner pid, the 7-day safety cap, `server.wake_budget_per_h` (default 20) and `a2a_wake_off`; a task from a `remote-peer` key stays held and is never woken.
- **[unverified]** on 0.3.1: one real 900 s background round and the attended-to-background move have not been run (`docs/runbooks/s1-gate-live-checklist.md` L8). The wake in a background session was verified on 2026-11-28 with a hook and on 2026-11-29 and 2026-12-06 with the 0.2.x opt-in.

### Doctor

`bin/a2a-doctor` checks the install and says what to do. You run it by hand; it is not a hook and nothing calls it. Details, and what each check is tested by, are in [`docs/specs/doctor.md`](docs/specs/doctor.md).

```sh
<plugin folder>/bin/a2a-doctor              # every check
<plugin folder>/bin/a2a-doctor --no-network # skip the server section: no request at all
```

`<plugin folder>` is where the harness installed the plugin (the path is the harness's own and is not fixed here; it is the folder that holds `plugin.json` and `bin/`). The script finds `a2a-lib.sh` and the other scripts next to itself, so run it in place, not from a copy of the one file.

- It checks, in sections: install commands; the plugin files next to it and the plugin version; `config.json` (present, mode 0600, owned by you, valid against the schema, `jq` installed), the `A2A_*` variables that are ignored and the key each maps to, a leftover `~/.config/a2a-coord/settings` file, and a warning when the retired `A2A_LISTEN_BACKGROUND` is set; a table-driven section per harness (`== Harness: claude-code ==` and `== Harness: antigravity ==`, driven from `a2a-lib.sh`) checking `~/.config/a2a-coord/keys` mode (0700), each canonical key file (exists, mode 0600, strict single-line `a2ak_` check; or one-release fallback with `WARN` and migration commands), `claude/mcp.json` `headersHelper` + executable `bin/a2a-mcp-headers` , and the agy file (`~/.gemini/config/mcp_config.json` mode, JSON, `a2a-coord` entry, `url`, `Authorization` header, key, hash comparison against `keys/antigravity.key`, and orphans: the old pre-Z20 `~/.gemini/config/plugins/coordination/mcp_config.json` and any other `a2a-` server in the global file); and the server (`GET /healthz`, then a probe session registered, `POST /sessions/state` checked for `claude-code`, and ended again for each key it can use). `A2A_API_KEY` is never read or checked.
- It prints the two Claude install commands, the agy one and the agy MCP snippet, so the fix for each finding is on the screen.
- It edits **nothing**: no harness config, no `config.json`, no key file, no file at all. It never prints a key or any part of one, never puts a key in a command line or a child's environment (curl reads it on stdin), and never starts `claude` or `agy`. Every request has a 2 s connect and 5 s total limit.
- Output is plain ASCII, one line per check, prefixed `OK`, `WARN`, `FAIL` or `INFO`, and ends with `a2a-doctor: N FAIL, M WARN`. Exit status: 0 when there is no `FAIL`, 1 when there is at least one, 2 for a usage error.

```text
== Harness: claude-code ==
OK    claude-code keys directory /home/user/.config/a2a-coord/keys mode 700
OK    claude-code key file /home/user/.config/a2a-coord/keys/claude-code.key mode 600
OK    claude-code key file first line looks like an a2a key
OK    claude/mcp.json declares headersHelper pointing to bin/a2a-mcp-headers
OK    bin/a2a-mcp-headers present and executable (mode 755)

== Harness: antigravity ==
OK    antigravity keys directory /home/user/.config/a2a-coord/keys mode 700
OK    antigravity key file /home/user/.config/a2a-coord/keys/antigravity.key mode 600
OK    antigravity key file first line looks like an a2a key
OK    agy file /home/user/.gemini/config/mcp_config.json mode 600
OK    agy file has an a2a-coord server entry
OK    agy file holds an a2ak_ key
OK    agy entry url is http://127.0.0.1:8120/mcp
OK    agy entry has an Authorization header
OK    antigravity key file and mcp_config.json literal match

== Server ==
INFO  effective server URL http://127.0.0.1:8120
OK    GET http://127.0.0.1:8120/healthz answered 200
INFO  claude-code card claude-code@box
OK    claude-code key accepted: registered as claude-code@box/doctor-4242~3f2a9c1d
INFO  claude-code probe session ended
INFO  antigravity card antigravity@box
OK    antigravity key accepted: registered as antigravity@box/doctor-4242~7b1e4a02
INFO  antigravity probe session ended

a2a-doctor: 0 FAIL, 0 WARN
```

## Architecture

```
            host: <workstation> for S1 dev (127.0.0.1 only); <storage-host> in production (S2, S3)

  +-----------------------+                         +-----------------------------+
  | Claude Code session   |   MCP /mcp  ----------> |                             |
  |  claude-code@<workstation>/x   |   hooks: POST /sessions |   container  a2a-coord      |
  |  a2a-listen (hook)  --+-- POST /wake/listen --> |   127.0.0.1:8120            |
  +-----------------------+                         |                             |
                                                    |   /mcp                      |
  +-----------------------+                         |   /a2a/v1  (JSON-RPC + REST)|
  | agy session           |   MCP /mcp  ----------> |   /wake/listen              |
  |  antigravity@<workstation>/y   |   SessionStart,         |   /sessions                 |
  |  (idle wake opt-in)   |   PreInvocation hooks   |   /status                   |
  +-----------------------+   -> /sessions, count   |   /.well-known/agent-card   |
                                                    |        .json                |
  +-----------------------+                         |                             |
  | cognitive-engine      |   POST /status -------> |   one process owns the DB   |
  | (optional, one-way,   |   (status-client scope) |   (Postgres, own service)   |
  |  off by default)      |                         |   a2a-data -> /data (import)|
  +-----------------------+                         +--------------+--------------+
                                                                   |
        S2: workstations <workstation>, mac over the tailnet                |  /a2a/v1 only
            (tailscale serve on <storage-host>)                              |  for remote peers
        S3: public HTTPS, cloudflared on <storage-host> -> localhost:8121 ---+  (remote-peer scope)
                                                                      (remote-peer scope)
  cognitive-engine model sessions (sbx) must never reach :8120.
```

Notes on the diagram:

- Everyone except the server uses HTTP. Only the server touches the database (Postgres, in the same compose project; the dump sidecar reads it as a separate read-only role).
- Every request carries a scoped bearer API key, loopback included.
  - `local-harness`: `/mcp`, `/wake/listen`, `/sessions`, `/a2a/v1`.
  - `remote-peer`: `/a2a/v1` only.
  - `status-client`: `POST /status` only.
- Remote peers never reach `/mcp`, `/wake/listen` or `/sessions`.
- Admin commands (`key create|list|rotate|revoke`, `review`) run inside the container, on whichever host runs it (<storage-host> in production: `ssh <storage-host>`, then `docker compose exec -it coordination a2a-coord ...`), over an in-container Unix socket that is not published on any port. There is no admin HTTP endpoint and no admin API-key scope. `review` needs a TTY, and only a human releases a quarantined task, one typed decision per task.
- Credentials are service-issued API keys (`a2ak_<env>_<keyid>_<secret>`, shown once, stored hashed), kept in per-harness single-line files under `~/.config/a2a-coord/keys/<harness>.key` (mode 0600, in a mode-0700 directory). For `claude-code`, both the hooks and the plugin's `claude/mcp.json` `headersHelper` (`bin/a2a-mcp-headers`) read `keys/claude-code.key`, so Claude has no second copy and reads no `A2A_API_KEY` variable. For `antigravity`, the agy hooks read `keys/antigravity.key`, while agy's MCP client takes a literal `Authorization` header in the user-scope `a2a-coord` entry of `~/.gemini/config/mcp_config.json` (mode 0600, outside the plugin, Z20 and Z21) — a documented second copy that `a2a-doctor` hash-compares against `keys/antigravity.key`. See [Install](#install) and [`docs/specs/harness-keys.md`](https://github.com/rockad/agentic-hub/blob/main/plugins/coordination/docs/specs/harness-keys.md). Chezmoi-managed files never hold keys.
- Harness setup is the harness's own plugin install (decisions Z20 and Z21): `claude plugin install coordination@agentic-hub` and `agy plugin install https://github.com/rockad/agentic-hub/tree/main/plugins/coordination`, from the remote `main`. One shared `bin/` serves both: Claude's hooks call `"${CLAUDE_PLUGIN_ROOT}/bin/..."`, agy's call `./bin/...` (agy runs a plugin hook with the plugin folder as its working directory). The agy inbox instruction comes from `SessionStart` `injectSteps`: nothing writes any `AGENTS.md`, and nothing launches, drives or wraps agy.
- Agent Cards: one path per card, `/agents/<card>/.well-known/agent-card.json`, plus a public, generic "front desk" card at the root. Member cards need a valid API key. `A2A-Version` is strict. Streaming and push are off until a peer needs them.

### Exposure stages

- **S1, dev on <workstation>.** `127.0.0.1:8120` only. Gate: the S1 entry gate (SP1, SP2, SP3, SP4 recorded, SP5b; `docs/specs/spikes.md` section 11). Status 2026-11-10: S1 storage gate satisfied by SP5b (Postgres); the overall S1 entry gate was then satisfied on 2026-11-11 (SP3 passed, SP4 recorded) and the S1 kickoff approved.
- **S2, production on core.** `tailscale serve` on <storage-host>; every workstation (<workstation>, mac) reaches <storage-host> over the tailnet from day one, with one `local-harness` API key per harness per machine. The server checks the Tailscale identity matches the machine the key was issued for, for all harness keys including <workstation>'s. Hooks on <workstation> and mac long-poll <storage-host> over the tailnet (wake latency and tailnet dependency are risks). Gate: API keys and scopes live, cross-host wake works.
- **S3, public HTTPS.** The user's existing Cloudflare Tunnel (`cloudflared`) on <storage-host>; the chosen hostname is `<a2a-host>`, but no route exists now (one was created and deleted on 2026-11-04; the hostname no longer resolves). The route is created only at S3, after the gate passes and on the user's explicit go. Only `/a2a/v1` and the card are to be routed. Decided 2026-11-09: the tunnel targets a dedicated loopback port (`localhost:8121`) that the server treats as the public listener, while 8120 stays tailnet-only. The server starts that listener from stage s2, on host loopback only, so its rules are tested before S3; the tunnel route is the exposure gate. Cloudflare sees decrypted traffic; the client IP comes only from `CF-Connecting-IP`, believed only for tunnel traffic; Cloudflare's request timeout of about 100 s is reported (unverified), so blocking `SendMessage` is capped at 60 s. Each remote peer holds its own API key, delivered out of band. Gate: quarantine live, rate limits, fuzz pass (header smuggling, request splitting, SSRF), honest Agent Card, explicit user go.
- **S3 procedure** (decided 2026-11-09, R13): the flip to `A2A_EXPOSURE_STAGE=s3` is a deliberate human step, in this order. (1) The user runs the read-only `a2a-coord expose check`, which prints the S3 gate list and exits 0 when all conditions are met, 1 when at least one is unmet and 2 when it could not evaluate (decided 2026-11-10, X5: the server checks quarantine, per-key rate limits with the guess counter, `dump_age_h` below 36 h and port 8121 on host loopback only; fuzz report, honest card and extension URI are manual items until S3). (2) The user sets `server.exposure_stage` to `s3` and adds the public host to `server.allowed_hosts` in `config.json` and restarts the stack. (3) The server's `s3` start-up checks refuse to start if a condition fails. (4) The user then creates the Cloudflare Tunnel route to `127.0.0.1:8121`. There is no runtime admin command for the flip, and the stage is not derived from other configuration.
- **Rule:** never create the public route before the S3 gate and the user's explicit go. The 8121 listener itself runs from stage s2 on host loopback only, so nothing reaches it from outside until the route exists. If a route is created early for testing, it must sit behind a Cloudflare Access deny-all or service-token-only policy. S2 workstation traffic goes over the tailnet, not through the public hostname.
- **Go-live migration** (import and deletion of the old file channel) comes after S3.

`tailscale`, `cloudflared` and `caddy` are not installed on <workstation> today. The user's Cloudflare Tunnel runs on <storage-host> (reported by the user).

## Layout

One plugin directory for both harnesses (decisions Z20 and Z21). The server tree is `servers/coordination/` (package `coordination`).

```
plugins/coordination/
├── plugin.json                   # agy manifest (name, version, description)
├── .claude-plugin/plugin.json    # Claude Code manifest; same name, version and description; `hooks` and `mcpServers` point into claude/
├── hooks.json                    # agy hooks: group a2a-coord, SessionStart and PreInvocation, commands ./bin/a2a-agy-*
├── claude/hooks.json             # Claude hooks (named by the Claude manifest): "${CLAUDE_PLUGIN_ROOT}/bin/..." commands
├── claude/mcp.json               # Claude MCP entry a2a-coord (agy never sees it; there is no mcp_config.json here)
├── skills/a2a-wake/SKILL.md      # arm or disarm the opt-in agy idle wake (the listener only, no timer)
├── skills/to/SKILL.md            # `/coordination:to [filter] [message]` interactive target picker and cross-harness router
├── bin/
│   ├── a2a-lib.sh                # sourced config.json reader (jq) & per-harness key resolver
│   ├── a2a-mcp-headers           # Claude MCP headersHelper: reads keys/claude-code.key
│   ├── a2a-to-config             # config.json + A2A_ROUTE resolver for `/coordination:to`
│   ├── a2a-register, a2a-state, a2a-listen, a2a-pending # Claude hooks
│   ├── a2a-agy-session, a2a-agy-pending                 # agy hooks (agy only)
│   ├── a2a-agy-listen            # opt-in idle-wake listener for agy, started by the session itself (skill a2a-wake), never a hook
│   ├── a2a-doctor                # run by hand: checks the install, edits nothing (no hook)
│   └── a2a-config                # host wrapper for `a2a-coord config list|get|set|unset|validate|init|docs` (config.json), never over the admin socket
├── docker-compose.yml            # the server stack (port 8120)
├── servers/coordination/         # the server: uv project, Dockerfile, src, tests
├── config/cards.yaml
├── README.md
└── docs/                         # plans, specs, research, DEVELOPING.md
```

The version in `plugin.json`, `.claude-plugin/plugin.json` and the plugin's entries in `.claude-plugin/marketplace.json` and the root `marketplace.json` must be equal, and equal to the server version in `servers/coordination/pyproject.toml` and in the `coordination` entry of `servers/coordination/uv.lock` (six places): `bun scripts/validate-manifests.ts` and `tests/test_plugin_layout.py` check the manifests, and `tests/test_version_agreement.py` checks all six against the installed server version.

**Order for 0.2.4 (rebuild the server image first, then update the plugin).** The plugin sends the new field `job_id` from a background job, and migration 7 adds its column, so the image must be rebuilt first. A plugin that is updated before the image is rebuilt still works: an older server refuses the unknown field with `400`, `a2a-register` retries once without it (claude-hooks.md section 3), and the session registers and listens as before, it just shows no `job`. Without that retry the hook would exit 0 on the `400` and an opted-in background job (`A2A_LISTEN_BACKGROUND=1`) would never register, silently. Plugins older than 0.2.4 against the new server are unaffected.

**Bump the version with every functional change.** `claude plugin update` compares the manifest version, not the content: an installed copy at the same version answers "already at the latest" and never picks up a fix (B21; the plugin stayed at 0.1.0 through many changes and was bumped to 0.2.0, to 0.2.1 for the background listener, to 0.2.2 for the sender update counter, to 0.2.3 for the B6 wording of `a2a_peers`, the B17 ToolSearch note and the `a2a_inbox(sent)` default, to 0.2.4 for the one server version, B22, and the job id in `a2a_peers`, Z27, and to 0.3.1 for dropping the attended-session guard of the Claude Code listener, Z39). Release the server image and the plugin together: the new server sends a text with two sentences that a plugin older than 0.2.2 does not recognise, so with the old plugin the pending line is lost for ten minutes whenever both sentences apply (rebuild the image, then update the plugin; wake.md section 14). Change all six places in one commit, and after a release run `claude plugin marketplace update agentic-hub` and `claude plugin update coordination@agentic-hub` on each machine. The server package version is the same number, written once in `servers/coordination/pyproject.toml` (`coordination.__version__` reads it from the installed package metadata; B22, 0.2.4): `a2a_hello` (`server_version`), the MCP server info, the front-desk card and `a2a-coord status` print it, so a rebuilt server can be told from an old one. Change it with the four manifest places, and run `uv lock` in `servers/coordination` so `uv.lock` agrees; `tests/test_version_agreement.py` fails when any of the six differ (the server version, `pyproject.toml`, `uv.lock` and the four manifests). Rebuild the image to move the running server.

The `memory` plugin (`plugin.json`, `docker-compose.yml`, `servers/lookup`) is the structural reference only. This plugin does not depend on it.

## Documentation index

Links to files in this repository are absolute `https://github.com/rockad/agentic-hub/blob/main/...` URLs in this README, and relative links inside `docs/`. There are no `file://` links: this repository is public and a `file://` link would carry a local path.

### Set up and run it

- [`docs/runbooks/setup.md`](https://github.com/rockad/agentic-hub/blob/main/plugins/coordination/docs/runbooks/setup.md): the setup guide, from a clean machine to a working stage s1.
- [`docs/runbooks/operations.md`](https://github.com/rockad/agentic-hub/blob/main/plugins/coordination/docs/runbooks/operations.md): the operations runbook.
- [`docs/runbooks/backup.md`](https://github.com/rockad/agentic-hub/blob/main/plugins/coordination/docs/runbooks/backup.md): the dump sidecar, restore and the second restic job.

### Start here

- [`docs/README.md`](https://github.com/rockad/agentic-hub/blob/main/plugins/coordination/docs/README.md): the doc map. Two live planning documents, everything else is reference or archive.
- [`docs/plans/master-tasklist.md`](https://github.com/rockad/agentic-hub/blob/main/plugins/coordination/docs/plans/master-tasklist.md): for a new session (Antigravity or another Claude Code session) taking over: how to pick up, status, milestones, todo, open items.
- [`docs/plans/master-plan.md`](https://github.com/rockad/agentic-hub/blob/main/plugins/coordination/docs/plans/master-plan.md): the whole plan: workstreams and acceptance, decision records DDR-001 to DDR-004, the decision rounds, waves and the workflow process.
- [`docs/research/a2a-mcp-wake-audit-2026-11-04.md`](https://github.com/rockad/agentic-hub/blob/main/plugins/coordination/docs/research/a2a-mcp-wake-audit-2026-11-04.md): synthesis of the third-party audit, wake mechanisms and cognitive-engine fit.

### Plans

- [`docs/plans/master-plan.md`](https://github.com/rockad/agentic-hub/blob/main/plugins/coordination/docs/plans/master-plan.md): the plan; section 9 is the go-live migration (one-time import of the frozen channel files into the store, then deletion) and section 10 the git history rewrite.
- [`docs/plans/master-tasklist.md`](https://github.com/rockad/agentic-hub/blob/main/plugins/coordination/docs/plans/master-tasklist.md): status and todo.
- Archive: [`docs/archive/consolidated-bridge-v2-plan.md`](https://github.com/rockad/agentic-hub/blob/main/plugins/coordination/docs/archive/consolidated-bridge-v2-plan.md) (the old canonical plan; the full text of decisions D1 to D40 and the risks), [`docs/archive/master-tasklist-through-2026-11-14.md`](https://github.com/rockad/agentic-hub/blob/main/plugins/coordination/docs/archive/master-tasklist-through-2026-11-14.md) (the old tasklist).
- [`docs/archive/claude-a2a-server-tasklist.md`](https://github.com/rockad/agentic-hub/blob/main/plugins/coordination/docs/archive/claude-a2a-server-tasklist.md)
- [`docs/archive/2026-11-03-multi-agent-coordination-alignment.md`](https://github.com/rockad/agentic-hub/blob/main/plugins/coordination/docs/archive/2026-11-03-multi-agent-coordination-alignment.md)

### Specs

- [`docs/specs/server-api.md`](https://github.com/rockad/agentic-hub/blob/main/plugins/coordination/docs/specs/server-api.md): endpoints, handles, trust states, wake, auth.
- [`docs/specs/config.md`](https://github.com/rockad/agentic-hub/blob/main/plugins/coordination/docs/specs/config.md): `config.json`, the one settings file: format, precedence, the `a2a-coord config` commands, the inventory of every key and constant.
- [`docs/specs/harness-keys.md`](https://github.com/rockad/agentic-hub/blob/main/plugins/coordination/docs/specs/harness-keys.md): per-harness API key contract, second-copy disclosure, rotation, and one-release fallback.
- [`docs/specs/doctor.md`](https://github.com/rockad/agentic-hub/blob/main/plugins/coordination/docs/specs/doctor.md): `bin/a2a-doctor`, the install check: checks, output, exit codes, what is verified.
- [`docs/specs/status-client.md`](https://github.com/rockad/agentic-hub/blob/main/plugins/coordination/docs/specs/status-client.md): cognitive-engine status contract.
- [`docs/specs/spikes.md`](https://github.com/rockad/agentic-hub/blob/main/plugins/coordination/docs/specs/spikes.md): S0 spikes and the S1 gate.
- [`docs/specs/buildslot-spec.md`](https://github.com/rockad/agentic-hub/blob/main/plugins/coordination/docs/specs/buildslot-spec.md): Docker and GPU contention (cognitive-engine PR #13). Still in force.
- [`docs/specs/heartbeat-spec.md`](https://github.com/rockad/agentic-hub/blob/main/plugins/coordination/docs/specs/heartbeat-spec.md): historical. Liveness is now a parked listener or a session registration.
- [`docs/archive/paf-trial-protocol-obsolete.md`](https://github.com/rockad/agentic-hub/blob/main/plugins/coordination/docs/archive/paf-trial-protocol-obsolete.md): obsolete.

### Research

Audit of 2026-11-04:

- [`docs/research/a2a-mcp-wake-audit-2026-11-04.md`](https://github.com/rockad/agentic-hub/blob/main/plugins/coordination/docs/research/a2a-mcp-wake-audit-2026-11-04.md): synthesis.
- [`t1a-a2a-mcp-bridges.md`](https://github.com/rockad/agentic-hub/blob/main/plugins/coordination/docs/research/a2a-audit-2026-11-04/t1a-a2a-mcp-bridges.md): A2A bridges with an MCP facade, patterns to borrow.
- [`t1b-wake-mechanisms.md`](https://github.com/rockad/agentic-hub/blob/main/plugins/coordination/docs/research/a2a-audit-2026-11-04/t1b-wake-mechanisms.md): idle-session wake designs; Claude Code and agy hook documentation.
- [`t1c-bridges-and-sdks.md`](https://github.com/rockad/agentic-hub/blob/main/plugins/coordination/docs/research/a2a-audit-2026-11-04/t1c-bridges-and-sdks.md): remaining bridges and the official A2A SDKs (`a2a-python` details and gaps).
- [`t2-cognitive-engine-integration.md`](https://github.com/rockad/agentic-hub/blob/main/plugins/coordination/docs/research/a2a-audit-2026-11-04/t2-cognitive-engine-integration.md): cognitive-engine constraints.

Earlier research:

- [`docs/research/a2a-deep-dive-side-by-side-coordination.md`](https://github.com/rockad/agentic-hub/blob/main/plugins/coordination/docs/research/a2a-deep-dive-side-by-side-coordination.md)
- [`docs/research/a2a-deep-dive-verification-by-claude-2026-11-03.md`](https://github.com/rockad/agentic-hub/blob/main/plugins/coordination/docs/research/a2a-deep-dive-verification-by-claude-2026-11-03.md)
- [`docs/research/claude-acp-a2a-findings-2026-11-03.md`](https://github.com/rockad/agentic-hub/blob/main/plugins/coordination/docs/research/claude-acp-a2a-findings-2026-11-03.md)
- [`docs/research/r1-antigravity-terms-and-acp-gate-2026-11-03.md`](https://github.com/rockad/agentic-hub/blob/main/plugins/coordination/docs/research/r1-antigravity-terms-and-acp-gate-2026-11-03.md)
- [`docs/research/r2-beads-concurrency-and-footprint-2026-11-03.md`](https://github.com/rockad/agentic-hub/blob/main/plugins/coordination/docs/research/r2-beads-concurrency-and-footprint-2026-11-03.md)
- [`docs/research/r4-claude-code-hooks-and-wake-for-heartbeat-2026-11-03.md`](https://github.com/rockad/agentic-hub/blob/main/plugins/coordination/docs/research/r4-claude-code-hooks-and-wake-for-heartbeat-2026-11-03.md)
- [`docs/research/bridge-v2-ecosystem-analysis.md`](https://github.com/rockad/agentic-hub/blob/main/plugins/coordination/docs/research/bridge-v2-ecosystem-analysis.md)
- [`docs/research/bridge-v2-nonfile-p2p-update.md`](https://github.com/rockad/agentic-hub/blob/main/plugins/coordination/docs/research/bridge-v2-nonfile-p2p-update.md)
- [`docs/research/AGENTS-EXCHANGE-RULES.md`](https://github.com/rockad/agentic-hub/blob/main/plugins/coordination/docs/research/AGENTS-EXCHANGE-RULES.md): rules for the retired file channel. Historical.

### Historical (from `agents-bridge`)

- [`docs/archive/agents-bridge-README.md`](https://github.com/rockad/agentic-hub/blob/main/plugins/coordination/docs/archive/agents-bridge-README.md): the old repository README. It still describes ACP and a zero-daemon core, both superseded.
- [`docs/archive/agents-bridge-AGENTS.md`](https://github.com/rockad/agentic-hub/blob/main/plugins/coordination/docs/archive/agents-bridge-AGENTS.md): the old repository rules, carried over and updated into [`docs/DEVELOPING.md`](https://github.com/rockad/agentic-hub/blob/main/plugins/coordination/docs/DEVELOPING.md).

## History

This plugin replaces `~/projects/agents-bridge`, which is being retired. Its `docs/` tree was copied here unchanged, so nothing in the old repository is lost.

What changed on 2026-11-04:

- DDR-004 was accepted, which lifts the daemon and container restrictions.
- ACP was removed from the plan entirely.
- The file channel (`~/.agents/custom/bridge-v2-coordination-channel.md` and the other `~/.agents/custom` channel files) is frozen, with one exception: Antigravity may still use it for research on this work. Go-live is after S3; then a one-time migration imports those files into this plugin's store, a tar backup is taken, and the channel is deleted.
- The six research clones in `~/projects` were deleted on 2026-11-04; spec references use pinned GitHub URLs (plan section 8).
- The old Phase 2 ledger forks, Phase 3 swarmail and Phase 4 ACP are superseded.

Still in force: the DDR-001 exclusions (`mcp_agent_mail_rust`), DDR-003 (never wrap agy), BuildSlot for Docker and GPU contention, and symmetric agency.

## Working in this plugin

Read [`docs/DEVELOPING.md`](https://github.com/rockad/agentic-hub/blob/main/plugins/coordination/docs/DEVELOPING.md) before touching anything.
