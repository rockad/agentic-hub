# Setup guide: from a clean machine to a working stage s1

Stream S1-DOC of the master plan ([`../plans/master-plan.md`](../plans/master-plan.md), section "S1-DOC"). The goal is that someone other than the author can install and run the coordination service on one workstation, connect Claude Code and Antigravity (`agy`) to it, and check the result. Day-two work (backups, keys, upgrades, stopping it) is in [`operations.md`](operations.md). The backup details are in [`backup.md`](backup.md).

Labels used in this guide:

- **[verified 2026-11-24]** means the step was run in the dry walk-through of that date ([`../research/s1-doc-dry-walkthrough-2026-11-24.md`](../research/s1-doc-dry-walkthrough-2026-11-24.md)) on a throwaway stack and a temporary `HOME`, and the output was read.
- **[verified, `tests/<file>`]** means a test in the repository pins the point (named in the label or in the spec it comes from). That stream of the plan ran it; this documentation stream did not run that test again unless the text says 2026-11-24.
- **[unverified]** means it was not run, either because it needs a live harness, a real host or something not yet built, or because it was read from the code and the specs only.
- Values in angle brackets are placeholders: `<machine>` is the short host name of the workstation, `<key id>` is the 8-hex-character id that `key list` prints.

## 1. What you are installing

- One Docker Compose project with two services and, optionally, a third:
  - `postgres`: the database. No published port, password from a secret file.
  - `coordination`: the server. One Python process, port 8120 on host loopback (`127.0.0.1`) only.
  - `dump`: the backup sidecar, in the compose profile `backup`. Off unless you ask for it. It can run a nightly loop (an always-on host) or take one dump on demand with `once` (this workstation has no nightly loop, decision Z29; [`operations.md`](operations.md) section 5).
- Two plugin installs, one per harness, from the remote `main` of `rockad/agentic-hub`. The plugin brings the hook scripts, the Claude MCP entry and its key helper (`bin/a2a-mcp-headers`); it does not carry a key. There is no installer command any more: the plugin installs replaced `a2a-coord install` (decisions Z20 to Z22), and `bin/a2a-doctor` checks the result.
- Small files of your own outside the repo: a key file per harness (`~/.config/a2a-coord/keys/<harness>.key`) and the settings file `~/.config/a2a-coord/config/config.json` (no secret in it; [`../specs/config.md`](../specs/config.md)).

Nothing here starts, drives or wraps `claude` or `agy`. Sessions talk to the server over HTTP; the server never launches a harness.

## 2. Stages: what `s1` means

The server has an exposure stage, the `server.exposure_stage` key of `config.json`. The default, and the only stage this guide sets up, is `s1`.

- **`s1`**: development on one workstation. The server is reachable on `127.0.0.1:8120` only. Every request still needs a scoped API key, loopback included. No public listener, no Tailscale identity check, `server.public_url` may be `http://`.
- **`s2`** and **`s3`**: production on the always-on host (tailnet, later a public HTTPS route). They add start-up checks (an `https://` public URL, trusted proxies, the public listener on 8121, the Tailscale identity check) and are **not usable with the shipped compose file and server today**; see [`operations.md`](operations.md) section 13. Do not set them to "try them out": the server refuses to start with an `s2` or `s3` configuration that fails its checks [verified, `tests/test_auth_startup.py`].

The compose file publishes the server on host loopback at every stage (`127.0.0.1:${A2A_PORT:-8120}:8120`). Nothing in this guide opens the service to the network.

## 3. Prerequisites

On the machine that runs the stack:

- Docker Engine with Compose v2 (`docker compose version`). The dry walk-through used Docker 29.10.0 (rootless) with Compose v5.8.0 [verified 2026-11-24]. Network access to pull `python:3.14-slim`, the pinned `postgres:17.11-alpine` image and the `uv` image at build time.
- `uv`, to run the host command `a2a-coord db init-dump-role` from the checkout (it needs Python 3.14 or newer; `uv` finds or fetches one). [verified 2026-11-24]
- `openssl` and `curl`. `jq` is optional and makes `a2a-doctor` more precise.
- A checkout of the repository: `git clone https://github.com/rockad/agentic-hub` (the stack is built from `plugins/coordination/` in that checkout).

On each machine that runs a harness:

- Claude Code 2.1.290 or later [reported, from the Claude Code changelog; see [`../specs/server-api.md`](../specs/server-api.md) 7.6] and/or `agy`.
- `curl` and a POSIX `sh` (the hooks use nothing else). The stack and the harnesses may be on one machine, which is what stage s1 assumes.

Find out which Docker you have, because it changes one variable in section 5:

```sh
docker info --format '{{.SecurityOptions}}'    # a list containing name=rootless means rootless Docker
id -u; id -g
```

## 4. Names: machine, cards, keys

A **card** is the name a harness registers under: `<harness>@<machine>`. The hooks compute it from the host name, so the cards file (section 6), the key (section 8) and the hook must all agree.

- Claude Code card: `claude-code@<machine>`.
- agy card: `antigravity@<machine>`.
- `<machine>` is the host name up to the first dot, lower case, any character outside `a-z0-9-` replaced by `-`, at most 32 characters. Compute it the way the hooks do:

```sh
uname -n | cut -d. -f1 | tr 'A-Z' 'a-z' | tr -c 'a-z0-9\n-' '-' | cut -c1-32
```

If that is not the name you want (a Mac with a changing host name, WSL), pick the name yourself and tell the hooks with `harnesses.claude-code.card` and `harnesses.antigravity.card` in `config.json` (section 6). A card id must match `^[a-z0-9][a-z0-9-]{0,31}@[a-z0-9][a-z0-9-]{0,31}$`.

You need two keys per machine, one per harness, because a key is bound to one card.

## 5. The host directories and secret files

Everything below lives **outside the repository**. The stack reads secret files from one directory, default `~/.config/a2a-coord/secrets` (override with `A2A_SECRETS_DIR`). The directory is mode 0700, each file mode 0600, and the two values differ.

Create the two secret files yourself. The commands generate a random value and write it straight into the file; nothing prints it and nothing else stores it:

```sh
install -d -m 700 ~/.config/a2a-coord/secrets
(umask 077; openssl rand -hex 32 | tr -d '\n' > ~/.config/a2a-coord/secrets/a2a_db_password)
(umask 077; openssl rand -hex 32 | tr -d '\n' > ~/.config/a2a-coord/secrets/pg_dump_password)
```

- `a2a_db_password`: the password of the `coordination` database role. Postgres and the server read it. Changing the file after the database volume exists does not change the role; see [`operations.md`](operations.md) section 8.
- `pg_dump_password`: the password of the read-only `dump_ro` role, used by the backup sidecar only. A plain `docker compose up` does not need the file, but the compose file declares it, so create it now to avoid a start-up error at the time you turn backups on.

Never paste either value into a chat, a ticket or a shell history, and never commit them. [verified 2026-11-24: both files were created with these commands in a throwaway directory.]

- **Optional API key pepper, as a secret file (`A2A_KEY_PEPPER_FILE`, 0.2.8):** by default, API key secrets are stored as SHA-256 hashes (`sha256:<hex>`). To enable server-side HMAC-SHA-256 peppering (`hmac-sha256:<hex>`), create a mode-0600 pepper file in the secrets directory and point compose at it. The server reads it through `A2A_KEY_PEPPER_FILE` (already set by the compose file) once at start, so the pepper is not in `docker inspect` or `/proc/1/environ`:

  ```sh
  (umask 077; openssl rand -hex 32 | tr -d '\n' > ~/.config/a2a-coord/secrets/a2a_key_pepper)
  export A2A_KEY_PEPPER_SECRET_FILE=~/.config/a2a-coord/secrets/a2a_key_pepper   # a path, not the value
  ```

  With no `A2A_KEY_PEPPER_SECRET_FILE` the secret is an empty `/dev/null` and the stack runs without a pepper. Setting both the file and `A2A_KEY_PEPPER` with a value stops the server at start. `a2a-coord expose check` shows where the pepper came from. [design 2026-11-30: not run against the live stack; the config reader and the compose file are tested]

- **Deprecated, removed in the next release: the plain `A2A_KEY_PEPPER` variable.** It still works this release and logs a deprecation warning. To enable server-side HMAC-SHA-256 peppering with it, export it from the shell that starts or recreates `coordination`:

  ```sh
  (umask 077; openssl rand -hex 32 | tr -d '\n' > ~/.config/a2a-coord/secrets/a2a_key_pepper)
  export A2A_KEY_PEPPER="$(cat ~/.config/a2a-coord/secrets/a2a_key_pepper)"
  ```

  When `A2A_KEY_PEPPER` is unset or empty, the stack starts normally without peppering. Never put `A2A_KEY_PEPPER` in `.env`, never commit it, and do not paste `docker compose config` output while it is exported (server logs automatically scrub `key_pepper`). Keys created before enabling `A2A_KEY_PEPPER` keep verifying under `sha256:`, whereas keys created with a pepper (`hmac-sha256:`) stop verifying if the pepper is removed or changed.

The dump directory (for backups; create it now, owned by you, before the first start, otherwise a rootful Docker creates it as root):

```sh
install -d -m 700 ~/.local/share/a2a-coord/dumps
```

## 6. The cards file, `config.json` and `A2A_CONFIG_DIR`

The server reads its Agent Card definitions from `/config/cards.yaml`, which compose mounts read-only from the host directory `A2A_CONFIG_DIR`. The repository's `config/cards.yaml` is an empty placeholder (`cards: []`): with it the server starts, but no key can be issued for a card that does not exist. The repository's `config/config.json` is a valid defaults file, so a plain checkout starts too, but run `chmod 600 config/config.json` first if your umask left it group-writable (umask 002 gives 0664, and the server refuses a file that group or others can write; under umask 022 it is 0644 and the server accepts it; [`../specs/config.md`](../specs/config.md) section 5).

Create your own cards directory, outside the repo:

```sh
install -d ~/.config/a2a-coord/config
```

Put this in `~/.config/a2a-coord/config/cards.yaml`, with your own `<machine>`:

```yaml
cards:
  - name: claude-code@<machine>
  - name: antigravity@<machine>
```

- `description`, `version` and `skills` are optional per card ([`../specs/server-api.md`](../specs/server-api.md) 1.5 and `a2a/cards.py`). A card with only `name` is valid [verified 2026-11-24].
- Cards are read when the server starts and written to the database then. After you edit the file, restart the server (`docker compose restart coordination`). `a2a-coord card check` says when a card in the file is missing from the table.
- **`config.json` lives in this same directory.** It is the one settings file of the server, the hooks and the tools ([`../specs/config.md`](../specs/config.md)). Compose mounts the directory read-only at `/config`, so the server reads `/config/config.json` through the mount it already has. `A2A_CONFIG_DIR` points at `~/.config/a2a-coord/config` and **never at its parent**: the parent also holds `keys/` and `secrets/`, which must not be visible in the container.
- **Write the first file before anything else starts.** There is no default that stands in for a missing file: the server, the hooks and the doctor all refuse without it.

  ```sh
  bin/a2a-config init        # from plugins/coordination (section 7 has the cd); writes ~/.config/a2a-coord/config/config.json, mode 0600, every key at its default
  bin/a2a-config list        # every key, its effective value, source and bounds
  bin/a2a-config validate
  ```

  `bin/a2a-config` runs on the host through `uv` (never inside the container, where the mount is read-only). Change a value with `bin/a2a-config set <key> <value>` or by editing the file. A key flagged `security` (for example `server.exposure_stage`, `server.allow_writes`, `client.server_url`) needs a terminal and a typed phrase (friction against accidents and scripted calls: any process running as you can still edit the file by hand). The server, like the hooks, refuses a `config.json` that group or others can write or that another account owns; because compose runs the server as `${A2A_UID}:${A2A_GID}` (step below), the mounted file's owner matches the container user in both the rootful and the rootless case, and a root container reading your file is refused. `config init` writes every key, so an initialised file pins every default (the `A2A_PORT`-based `allowed_hosts` and `public_url` derivation then never applies, and later default changes do not reach it; `bin/a2a-config unset <key>` returns a key to the default). The server reads the file only when it starts, so after changing a `server.*` key run `docker compose restart coordination`; the hooks read it at each run. The old `~/.config/a2a-coord/settings` file and the `A2A_*` tunables are no longer read (upgrading from 0.2.x: [`../specs/config.md`](../specs/config.md) section 7).

## 7. Build and start

From the root of your checkout. After this block your working directory is `plugins/coordination`, and every later command in this guide and in [`operations.md`](operations.md) assumes it:

```sh
cd plugins/coordination
export A2A_CONFIG_DIR="$HOME/.config/a2a-coord/config"
bin/a2a-config init                                # the first config.json (section 6); skip it if the file exists
export A2A_UID=$(id -u) A2A_GID=$(id -g)          # rootful Docker
# export A2A_UID=0 A2A_GID=0                       # rootless Docker instead (the host user is container root)
docker compose up -d --build
```

- Why `A2A_UID` and `A2A_GID`: compose bind-mounts a file secret as it is on the host and ignores the owner and mode set for it, so the server must run as the user that owns the 0600 file. The default `10001` is the image's own user and works only when the secret files are owned by that uid. A failure to read a secret names the path and the OS error, never the contents.
- You can put `A2A_CONFIG_DIR`, `A2A_UID`, `A2A_GID` and other non-secret variables in an uncommitted `plugins/coordination/.env` file instead of exporting them (`.env` is git-ignored; compose reads it by itself) [unverified: Compose's own behaviour, not run here]. Secrets never go there.
- The first build takes minutes: the image runs the whole test suite in its build stage, and a failing test fails the build [verified 2026-11-24]. The compose project name is `coordination`; the server image is tagged `coordination:local`. The sidecar image `coordination-backup:local` is built only when the `backup` profile is in play (for example `docker compose --profile backup build dump`); a plain `docker compose up -d --build` does not build it.
- By default `A2A_PORT` is `8120`, which the plugin's hooks and MCP entries default to. If you set a custom `A2A_PORT` (for example `A2A_PORT=8129` for a second stack with `-p`), the server derives `server.allowed_hosts` (`127.0.0.1:<port>`, `localhost:<port>`) and `server.public_url` (`http://127.0.0.1:<port>`) from it when those keys are absent from `config.json`, so requests to that port do not fail with status 421; point `client.server_url` (and the second stack's image tags if needed) at the custom port.

Check that it is up:

```sh
docker compose ps                        # postgres and coordination both "healthy"
curl -fsS http://127.0.0.1:8120/healthz  # {"ok":true}
docker compose exec -T coordination a2a-coord status
```

`status` on a fresh stack shows `stage s1, env dev`, zero sessions, a `schema: coordination v<N>` line (the number grows with migrations; v4 in the walk-through of 2026-11-24, v7 on the 0.2.4 stack read on 2026-11-29) and `backup: last good dump null h ago` [verified 2026-11-24]. Since server 0.2.4 the first line is `version: coordination <version>` (B22), which tells a rebuilt server from an old one [verified 2026-11-29, read-only on the running stack: `version: coordination 0.2.4`, `schema: coordination v7`]. `null` is "unknown", expected before the first dump.

If the server container does not become healthy, read its log: `docker compose logs coordination`. A start-up check that fails prints one line starting `coordination:` that names the variable and never a secret [verified, `tests/test_auth_startup.py`].

## 8. Create the `dump_ro` role

Needed once if you will run backups (sections 5 and 8 of [`operations.md`](operations.md) are the routine; do this now so the first dump works). The role is created by a host command, with the stack up and your working directory `plugins/coordination` (the subshell in the command moves into the Python project and back):

```sh
(cd servers/coordination && uv run a2a-coord db init-dump-role -p coordination)
```

- It reads `pg_dump_password` on the host and feeds `psql` in the Postgres container over stdin, so the value is in no argument, log or environment. It is idempotent: run it again after a rotation [verified 2026-11-24, run twice, both "role ready"].
- Pass `-p <project>` (or set `A2A_COMPOSE_PROJECT`): the default project name is `coordination`, and the command acts on that project. `--secrets-dir` and `--compose-file` override the secrets directory and compose file.
- It prints `dump_ro: role ready, password set from pg_dump_password, pg_read_all_data granted` and exits 0. A non-zero exit says whether Postgres is up and healthy in that project.

## 9. Create the API keys (on a TTY)

Run this on your own terminal, from `plugins/coordination`. The key is printed **once, on that terminal**, and cannot be shown again. Create one key per harness card:

```sh
docker compose exec -it coordination a2a-coord key create --scope local-harness --agent claude-code@<machine> --expires 90d
docker compose exec -it coordination a2a-coord key create --scope local-harness --agent antigravity@<machine> --expires 90d
```

- `-it` is required. Without a terminal on both stdin and stdout the command refuses and creates nothing (`-T` refuses: verified 2026-11-24). It also refuses while an environment variable starting `CLAUDE`, `ANTIGRAVITY` or `AGY_`, or named `CI`, is set in the container; `docker compose exec` does not forward your host variables, so this matters only if you add `-e`.
- `--agent` must be a card from your cards file; otherwise the command is refused.
- `--expires` is required: `<n>d` or `<n>h`, at least 1 hour, at most 365 days at stage s1. Put a reminder in your calendar: an expired key stops working, and `key list` shows the expiry ([`operations.md`](operations.md) section 11).
- The output shows `key id`, `scope`, `owner`, `expires` and, last, the secret, `a2ak_dev_<keyid>_<secret>`. Copy it from the terminal into a mode-0600 file at once (section 10 and 11). It is in your terminal's scrollback until you clear it. [verified 2026-11-24: the command was run on a pseudo-terminal in the walk-through.]
- `key list` (no `-it` needed) shows the key id, status, scope, owner, expiry and last use, never a secret.

## 10. Install the plugin in Claude Code

```sh
claude plugin marketplace add rockad/agentic-hub
claude plugin install coordination@agentic-hub
```

[unverified: `claude` was not run in this stream. The commands are the ones in the plugin README and printed by `a2a-doctor`.] The plugin installs from the remote `main`, never from a copied or symlinked folder.

Then the key, which both the hooks and the MCP entry read from one file (decision Z22, [`../specs/harness-keys.md`](../specs/harness-keys.md)):

```sh
install -d -m 700 ~/.config/a2a-coord/keys
(umask 077; : > ~/.config/a2a-coord/keys/claude-code.key)
${EDITOR:-vi} ~/.config/a2a-coord/keys/claude-code.key       # one line: the claude-code@<machine> key, nothing else
```

- The file is `~/.config/a2a-coord/keys/claude-code.key`, one line (the key), mode 0600, in a directory of mode 0700. Override the path with `harnesses.claude-code.key_file` in `config.json` (section 11), not with an environment variable: nothing reads one, and Claude Code strips credential-named variables when it runs the helper anyway.
- The plugin's MCP entry (`claude/mcp.json`) takes its header from a `headersHelper`, `bin/a2a-mcp-headers`, which prints `{"Authorization":"Bearer <key>"}` from that same file. Claude has no second copy of its key. **There is no `A2A_API_KEY` to export, nothing reads it, and nothing needs a shell profile line.** A Claude Code started from a desktop launcher or an IDE needs nothing from your shell [reported: a `headersHelper` that read a key file delivered its header and a real `a2a_hello` bound with no `A2A_API_KEY` in the environment, Claude Code 2.1.331, 2026-11-24; a GUI launch is not recorded, [`s1-gate-live-checklist.md`](s1-gate-live-checklist.md) G5b].
- Rotating: write the new key to the same file. The hooks read it on their next call and the helper runs again at connect and after a 401, with no restart [by the harness-keys spec; the helper's behaviour is pinned by `tests/test_mcp_headers.py`].
- The old file `~/.config/a2a-coord/api-key` is still read for one release when `keys/claude-code.key` is missing, and `a2a-doctor` warns and prints the migration commands. New installs do not create it.
- First use in each Claude Code session (B17): the `a2a_*` tools are deferred tools there, so call ToolSearch once (for example `select:mcp__plugin_coordination_a2a-coord__a2a_hello,mcp__plugin_coordination_a2a-coord__a2a_inbox,mcp__plugin_coordination_a2a-coord__a2a_peers`, or search for `a2a`) before the first `a2a_` call; a direct call fails until the schemas are loaded [reported, field test 2026-11-28 and 2026-11-29; the plugin cannot change it].
- A resumed or background session must call `a2a_hello` (with `name=` when it has no handle line) once before the other `a2a_` tools work, because its MCP session is new and unbound (B23) [reported, field test; the "Not bound. Call a2a_hello." answer is pinned by `tests/test_mcp_transport.py`, see [`../specs/mcp.md`](../specs/mcp.md) section 3].

## 11. Install the plugin in agy, and the per-machine settings

```sh
agy plugin install https://github.com/rockad/agentic-hub/tree/main/plugins/coordination
```

[`agy` was not run in this stream. The user installed the plugin in agy from `main` on 2026-11-29 (installed 0.2.3, the `a2a-wake` skill present, the copy's doctor 0 FAIL) [reported by the PM, verified from disk]; `agy plugin validate --strict` on current `main` is still open. See the plugin README.]

agy's plugin brings the hooks and the skill `a2a-wake`, but **no MCP entry and no key**: agy does not expand environment variables in a plugin's MCP config. You do two things by hand. First the key file for the hooks, same shape as Claude's:

```sh
install -d -m 700 ~/.config/a2a-coord/keys
(umask 077; : > ~/.config/a2a-coord/keys/antigravity.key)
${EDITOR:-vi} ~/.config/a2a-coord/keys/antigravity.key       # one line: the antigravity@<machine> key, nothing else
```

Then one entry in your global agy MCP file, `~/.gemini/config/mcp_config.json`, with the same key as a literal header. Merge this into the existing `mcpServers` object (do not replace the file):

```json
{
  "mcpServers": {
    "a2a-coord": {
      "type": "http",
      "url": "http://127.0.0.1:8120/mcp",
      "headers": {
        "Authorization": "Bearer <the antigravity@<machine> key>"
      }
    }
  }
}
```

```sh
chmod 600 ~/.gemini/config/mcp_config.json
```

- The agy hooks and the doctor read `~/.config/a2a-coord/keys/antigravity.key`. The literal in `mcp_config.json` is a **documented second copy** of the same key, because agy's MCP client takes only a literal header: `a2a-doctor` hash-compares the two without printing either, and warns when they differ. When you rotate the key, replace both inside the grace window ([`operations.md`](operations.md) section 11). For one release, a missing key file falls back to the first `a2ak_` token in `mcp_config.json`, with a doctor warning.
- Keep both files out of any dotfiles repository and out of chezmoi.
- The entry is outside the plugin, so `agy plugin uninstall` does not remove it.
- `"type": "http"` in a global `mcp_config.json` was not verified against agy (the spikes verified `url` and `headers`). [unverified]

The per-machine settings of the hooks live in `config.json` (section 6; no secret in it). The `client` section and `harnesses.<harness>` are the ones the hooks read; each is optional and `bin/a2a-config init` writes them all at their defaults:

```sh
bin/a2a-config set client.server_url http://127.0.0.1:8120        # a security key: needs a terminal and a typed phrase
bin/a2a-config set harnesses.claude-code.card claude-code@<machine>
bin/a2a-config set harnesses.antigravity.card antigravity@<machine>
bin/a2a-config set harnesses.claude-code.key_file /home/user/.config/a2a-coord/keys/claude-code.key   # security key
bin/a2a-config set harnesses.antigravity.key_file /home/user/.config/a2a-coord/keys/antigravity.key   # security key
```

- Set a card only when your card names differ from the host-name default of section 4. Set `key_file` only to move a key file away from the canonical path shown. A card or key path is a value in the file, not an environment variable: the old `A2A_CARD`, `A2A_AGY_CARD`, `A2A_KEY_FILE` and `A2A_AGY_KEY_FILE` are ignored, and `bin/a2a-doctor` lists any of them it finds with the key that replaces it.
- **The old settings file is gone.** `~/.config/a2a-coord/settings` is no longer read (0.3.0, hard cut, no migration command). The doctor names a leftover one and the config key each of its lines maps to; delete it once `config.json` holds what you need.
- `A2A_LISTEN_BACKGROUND=1` is a per-job environment variable only (exact value `1`), no longer a settings-file line, so it never reaches the `claude -p`, SDK, cron or CI runs of your user by accident ([`../specs/claude-hooks.md`](../specs/claude-hooks.md) section 4, "Background listener").

Two opt-in wakes, both off by default and not needed for the first exchange:

- **agy idle wake (Z23).** An agy session is woken while idle only when you ask it to arm the listener (skill `a2a-wake`, which runs `bin/a2a-agy-listen` as a background command of that session). `a2a_wake_off` switches it off ([`../specs/agy-hooks.md`](../specs/agy-hooks.md) section 11). Without it agy sees a pending task at its next model call, at session start and on `a2a_wait`.
- **Background Claude sessions (Z24).** With `A2A_LISTEN_BACKGROUND=1` in the environment of that one `claude --bg` job, such a session registers and is woken like an attended one. The live check of the real listener in a background job is still open ([`s1-gate-live-checklist.md`](s1-gate-live-checklist.md) L8).

## 12. Verify with `a2a-doctor`

`a2a-doctor` is a script you run by hand. It checks the install, prints what to do about each finding, edits nothing, and never prints a key. Run it in place, from the folder that holds `plugin.json` and `bin/` (a checkout: `bin/a2a-doctor` from `plugins/coordination`; an installed copy is at the harness's own path, which this guide does not fix [unverified]):

```sh
bin/a2a-doctor              # every check
bin/a2a-doctor --no-network # skip the server section
```

It ends with `a2a-doctor: N FAIL, M WARN`. Exit status 0 when there is no FAIL, 1 when there is at least one, 2 for a usage error. A healthy install ends `0 FAIL, 0 WARN` [verified 2026-11-24 with the layout of that date: a temporary `HOME` holding the key file, the settings file and an agy file, against the throwaway stack. Since Z22 the layout is the one of sections 10 and 11 and `A2A_API_KEY` is neither needed nor checked; the install-commands, plugin-files, settings and harness sections were read again on 2026-11-29 with a temporary `HOME` and `--no-network`].

The server section registers a probe session per key (`doctor-<pid>`) and ends it again; the server records both in its audit trail. A fresh stack with a probe shows `ended` counts in the `sessions:` line of `a2a-coord status` afterwards [verified 2026-11-24].

### 12.1 What each line means and how to fix it

| Line | Meaning | Fix |
| --- | --- | --- |
| `FAIL a2a-lib.sh not found next to a2a-doctor` or `FAIL <script> missing / not executable` | The doctor was copied away from its folder, or the plugin is broken | Run it in place; reinstall the plugin from `main` |
| `FAIL curl` missing | The hooks need curl | Install curl |
| `WARN config directory ... mode 755 is wider than 700` | `~/.config/a2a-coord` is readable by others | `chmod 700 ~/.config/a2a-coord` [verified 2026-11-24 that this WARN appears for a mode-755 directory; the `chmod` fix itself was not run] |
| `FAIL config.json is missing at <path>: the hooks do nothing until it exists. Create it with: bin/a2a-config init` | There is no `config.json` (section 6) | `bin/a2a-config init`, then `bin/a2a-config validate` |
| `FAIL config.json is not valid JSON ...` or `FAIL config.json is invalid: <problem>` (one line per problem, then an `INFO` line with the fix) | The file does not parse, or a key is unknown, has the wrong type, is outside its bounds, or breaks a constraint; the hooks do nothing until it is valid | Fix the keys named by hand or with `bin/a2a-config set`, then `bin/a2a-config validate` |
| `FAIL config.json mode 666 lets group or other write it: the hooks refuse it (chmod 600 <path>)`, `WARN config.json mode 644 lets group or other read it`, or `FAIL config.json <path> is not owned by you` | The file is writable by others (a hook refuses it: another account could change `client.server_url` and collect the key), merely readable, or not yours | `chmod 600` it, or recreate it as yourself |
| `FAIL jq not found: the hooks need it to read config.json and do nothing without it ...` | `jq` is not installed (section 6 of [`../specs/config.md`](../specs/config.md)) | `apt install jq` or `brew install jq` |
| `WARN A2A_SERVER_URL is set in the environment: ignored; set client.server_url in config.json` (any removed variable; `... ignored; it is not a source of any setting` for an unknown one) | An old `A2A_*` tunable is still exported; since 0.3.0 it changes nothing | Unset it and put the value in `config.json` under the key the line names |
| `WARN leftover settings file <path>: the hooks no longer read it. Move its settings into config.json (...), then delete it` | The old `~/.config/a2a-coord/settings` file is still there | Move what you need into `config.json`, then delete it |
| `FAIL claude-code canonical key file ... is missing` (or `antigravity`) | No `~/.config/a2a-coord/keys/<harness>.key` and no fallback | Create it (sections 10 and 11) [verified 2026-11-29: temporary `HOME`, `--no-network`] |
| `WARN ... canonical key file ... is missing; using one-release fallback ...` | Only the old `~/.config/a2a-coord/api-key` (Claude) or the literal in `mcp_config.json` (agy) exists | Run the migration commands the doctor prints, or [`../specs/harness-keys.md`](../specs/harness-keys.md) section 9 |
| `WARN ... keys directory ... mode ... is wider than 700` | `~/.config/a2a-coord/keys` is readable by others | `chmod 700 ~/.config/a2a-coord/keys` |
| `WARN ... key file ... mode` | Mode wider than 0600 | `chmod 600` it |
| `FAIL ... first line does not look like an a2a key` or `... has more than one line` | First line is empty, has a space, quote or CR, is not `a2ak_...`, or the file holds a second line | Rewrite the file with the key only; the line is not printed |
| `FAIL claude/mcp.json does not declare headersHelper ...`, `FAIL bin/a2a-mcp-headers is missing` or `is not executable` | The plugin copy is broken | Reinstall the plugin from `main` |
| `WARN bin/<name> has mode 775: group or other can write it (fix: chmod g-w,o-w <path>)` | A group-writable script, usually the umask (002) of the checkout (mode 775 was seen on the agy install of 2026-11-29) | Harmless on a single-user machine; `chmod g-w,o-w <path>` (the path is in the line) for a clean run; a world-writable script is not harmless: reinstall the plugin [reported by the PM for the 775 case; the new line text was produced by hand on 2026-12-07, not re-run on an install] |
| `WARN agy entry not set up` | No `a2a-coord` entry in the agy file | Add the snippet of section 11 [verified 2026-11-24] |
| `FAIL ... has an a2a-coord entry but no a2ak_ key`, or the placeholder `a2ak_REPLACE_WITH_YOUR_KEY` | The snippet was pasted without a key | Put the `antigravity@<machine>` key in the header |
| `WARN agy entry url is not <server url>/mcp` | The entry points elsewhere | Fix the `url` to the server URL plus `/mcp` |
| `WARN antigravity key file and mcp_config.json literal differ` | The hooks and the MCP entry hold different keys (a half-done rotation): one works and the other answers 401 | Copy the current key to both places |
| `WARN` orphan `~/.gemini/config/plugins/coordination/mcp_config.json`, or another `a2a-` server | Leftovers from the older install layout | Delete the old file by hand; the doctor never does |
| `FAIL GET <url>/healthz: no answer` | The server is not running, or the URL is wrong | `docker compose ps`; `docker compose up -d`; check `client.server_url` in `config.json` [verified 2026-11-24 with the old `A2A_SERVER_URL`; the doctor line is now `FAIL GET <url>/healthz: no answer (is the stack up? ...)`] |
| `FAIL Claude registration failed with status 421` (or agy) | The server refused the `Host` header | Use the default port 8120, or set `server.allowed_hosts` in `config.json` and restart the server (note: before `s2` only loopback hosts are allowed; at `s2` loopback or `*.ts.net`) [verified 2026-11-24] |
| `FAIL the server rejected the Claude key (status 401)` (or agy, or 403) | The key is wrong, expired, revoked, or the card of the key does not match the hook's card | `a2a-coord key list`; compare the status and owner; set `harnesses.<harness>.card` in `config.json`, or issue a new key [verified 2026-11-24: 401 for an unknown key; after `key revoke` the agy line failed with 401] |
| `FAIL claude-code card claude-code@ is not a valid card ...` (or antigravity) | The card derived from the host name has a bad shape (a card set in `config.json` is already checked by the schema) | `bin/a2a-config set harnesses.<harness>.card <card>` |
| `INFO probe session ended` / `could not be ended` | Cleanup of the probe; a failed end is harmless | None; the session ends by itself when idle |

Other statuses are printed as `status N` only; the server's body is never shown. Read `docker compose logs coordination` for the server's side.

When the doctor passes, the `a2a_` tools are available in a new Claude Code or agy session. The first real exchange (a task sent from one live session and read in another) is the user's live check, not something this guide exercises [unverified].

## 13. Where to go next

- A first backup and a restore test: [`operations.md`](operations.md) sections 5 to 7.
- Stopping it, changing a flag, rotating a key: [`operations.md`](operations.md).
- What the service does not do: [`operations.md`](operations.md) section 16 (known limits).
- The S1 exit gate, run with live Claude Code and agy sessions: [`s1-gate-live-checklist.md`](s1-gate-live-checklist.md).

## 14. Dry walk-through

The dated record of an end-to-end run of these steps, every place the guide had to be corrected, and what was not run is in [`../research/s1-doc-dry-walkthrough-2026-11-24.md`](../research/s1-doc-dry-walkthrough-2026-11-24.md).
