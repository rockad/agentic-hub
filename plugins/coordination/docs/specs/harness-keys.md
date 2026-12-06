# Per-harness API keys: the contract

Decided with the user in a `/clarify` session on 2026-11-24. This spec is the contract for where each harness's `local-harness` API key lives, how each part of the plugin reads it, and what a rotation touches. It supersedes the key-delivery text of [`server-api.md`](server-api.md) section 8.2 (Client storage), section 11.0 and section 11.1, and the key sources named in [`claude-hooks.md`](claude-hooks.md) and [`agy-hooks.md`](agy-hooks.md) before this date. It does not change how the server issues, hashes, rotates or revokes keys.

Tags used below:

- **[verified]** names the experiment or test that backs the point.
- **[documented]** is a statement of the Claude Code documentation, fetched 2026-11-24, not re-run here.
- **[design]** is what the implementation stream built from this contract and no test or observation named here backs. The contract is built (plugin 0.2.4, 2026-11-29); points that a named test pins are labelled **[verified]** below, and the rest keep **[design]**.
- **[unverified]** was not run.

## 1. Purpose

Before this design a harness's key could sit in up to three places: a key file for the hooks, an environment variable for Claude's MCP header, and a literal in a harness config. The copies drifted, a rotation had to touch each by hand, and a GUI-launched Claude lost the environment variable. The contract fixes three rules:

- Each harness has one canonical key file, and every part of the plugin that can read a file reads that one.
- A second copy exists only where a harness's MCP client cannot read a file, and then it is stated, checked and named in the rotation steps.
- A later harness is added by filling in one table row, one section of this contract and one test block (section 8).

## 2. The table

Harness ids are `claude-code` and `antigravity`. The table in this spec is mirrored by a table in `bin/a2a-lib.sh` and in the doctor, one row per harness [verified by reading `a2a_harness_table` in `bin/a2a-lib.sh` and the table in `bin/a2a-doctor`, 2026-11-29]. A test that requires every row there to have a section in this file with a `Second copy:` line (section 8) was designed and **[unverified]**: none was found in `tests/` on 2026-11-29.

| Harness id | Card | Hook key file | MCP mechanism | Second copy | Rotation step |
| --- | --- | --- | --- | --- | --- |
| `claude-code` | `claude-code@<machine>` | `~/.config/a2a-coord/keys/claude-code.key` | `headersHelper` in the plugin's `claude/mcp.json`: `bin/a2a-mcp-headers` reads the key file | none | write the new key to the key file; nothing else |
| `antigravity` | `antigravity@<machine>` | `~/.config/a2a-coord/keys/antigravity.key` | a literal `Authorization` header in the user's `~/.gemini/config/mcp_config.json` | the literal in `~/.gemini/config/mcp_config.json` | write the new key to the key file **and** replace the literal, both inside the grace window |

One key per card: one per harness per machine, shared by every session of that harness on that machine. A session **handle** is a routing label, never a credential: two sessions of one harness use the same key and are told apart by the handle the server issues at registration.

## 3. Common rules

### 3.1 Key files

- One file per harness: `~/.config/a2a-coord/keys/<harness>.key`, containing **exactly one line** (the key and nothing else — no trailing comment lines, no CRLF, no trailing whitespace), mode 0600. Both `a2a-mcp-headers` and `a2a-doctor` strictly enforce this single-line rule.
- The directory `~/.config/a2a-coord/keys` has mode 0700 (the parent `~/.config/a2a-coord` stays 0700 as the doctor already checks).
- The hooks, the doctor and Claude's MCP helper read this file. The plugin never creates, edits or deletes it [verified: the doctor writes nothing, `tests/test_doctor.py::test_the_doctor_writes_nothing_and_changes_nothing_under_the_temporary_tree`; the helper only reads]; you create it with the commands of section 9.

### 3.2 Overrides

`config.json` (`~/.config/a2a-coord/config/config.json`, see [`config.md`](config.md)) names another key file per harness, in the key `harness.key_file`, stored as `harnesses.<harness>.key_file`:

| Harness id | Config key |
| --- | --- |
| `claude-code` | `harnesses.claude-code.key_file` |
| `antigravity` | `harnesses.antigravity.key_file` |

A set override replaces the canonical path. `key_file` is a path only, never a key, and it is a `security` key: `bin/a2a-config set` asks for a terminal and a typed phrase. **No environment variable overrides it** (it is not an `env override` key), so the old `A2A_KEY_FILE` and `A2A_AGY_KEY_FILE` are ignored and `a2a-doctor` says so. That also removes the old trap that Claude Code strips credential-named environment variables (any name containing `KEY`) when spawning `headersHelper`: the path is read from the file, which the helper can read. **`A2A_API_KEY` is not read by anything**: not by the hooks, not by the helper, not by the doctor [verified: `tests/test_mcp_headers.py::test_a2a_api_key_env_var_is_completely_ignored` and `tests/test_doctor.py::test_a2a_api_key_is_not_checked_or_warned_and_never_printed`]. A shell that still exports it does no harm and does no good.

### 3.3 Fallbacks for one release

For one release after this design shipped (plugin 0.2.4 still has them; the removal is not scheduled), a missing canonical file falls back to the old source [verified: `tests/test_mcp_headers.py::test_fallback_to_legacy_api_key_when_canonical_missing` and `tests/test_doctor.py::test_claude_fallback_api_key_warns_with_migration_commands_and_still_probes`, `test_agy_fallback_mcp_config_warns_with_migration_commands_and_still_probes`]:

| Harness id | Old source |
| --- | --- |
| `claude-code` | `~/.config/a2a-coord/api-key` |
| `antigravity` | the `a2ak_` token in the `Authorization` header of the `a2a-coord` entry of `~/.gemini/config/mcp_config.json` (S3-SEC d2; before, the first token anywhere in the file) |

The canonical file always wins when it is readable (matching `-r` in the resolver; `a2a-doctor` fails on an unreadable canonical file). The doctor `WARN`s while a fallback is in use and prints the migration commands of section 9. After the release the fallbacks are removed and a missing canonical file is a `FAIL`.

## 4. Harness sections

### 4.1 `claude-code`

- Hooks (`a2a-register`, `a2a-listen`, `a2a-pending`) read `keys/claude-code.key` and pass the key to curl on stdin. Behaviour of the hooks is in [`claude-hooks.md`](claude-hooks.md).
- The plugin's `claude/mcp.json` declares the `a2a-coord` server with `"headersHelper": "\"${CLAUDE_PLUGIN_ROOT}/bin/a2a-mcp-headers\""` and no `headers` block [verified: `tests/test_mcp_headers.py::test_claude_mcp_json_uses_headers_helper_without_headers_block`]. `bin/a2a-mcp-headers` is a POSIX script that prints exactly `{"Authorization":"Bearer <key>"}` on stdout, read from the key file [verified: `test_valid_canonical_key_prints_exact_json_and_exits_0`]. It fails closed: on a missing, unreadable or malformed file it prints nothing and exits 1 [verified: `test_missing_key_file_fails_closed_silently`, `test_unreadable_key_file_fails_closed_silently`, `test_empty_or_malformed_key_file_fails_closed_silently`].
- How Claude Code runs a helper **[documented]**:
  - at session start and on reconnect, and once more after a 401 or 403
  - with a 10 second limit
  - with no caching of its output
  - for a plugin's helper, without credential-named environment variables
  - with the plugin root as its working directory
- **[verified 2026-11-24, Claude Code 2.1.331]** a plugin `headersHelper` that read a key file delivered its header to the server, and a real model call of `a2a_hello` through such a helper on the real server returned `bound: true` with no `A2A_API_KEY` in the environment.
- Because the helper runs again after a 401 or 403 and does not cache, a rotation takes effect as soon as the key file holds the new key: no restart of `claude` **[design, from the documented behaviour above]**. A GUI-launched or IDE-launched Claude needs nothing from your shell.

Second copy: none. The MCP header is computed from `keys/claude-code.key` at connect time, so Claude has no second copy of its key.

### 4.2 `antigravity`

- Hooks (`a2a-agy-session`, `a2a-agy-pending`) read `keys/antigravity.key` and pass the key to curl on stdin. Behaviour of the hooks is in [`agy-hooks.md`](agy-hooks.md).
- agy's MCP client can take only a literal `Authorization` header, and only in the user's global `~/.gemini/config/mcp_config.json`. agy expands its own placeholders but no environment variables in a plugin's MCP config **[verified, A8c parts 4 and 5, [`spike-results-2026-11-23-a8c-part4-5-agy.md`](../research/spike-results-2026-11-23-a8c-part4-5-agy.md)]**. So the plugin brings no MCP entry for agy, and you add one entry by hand (README, Antigravity). The plugin never edits that file.
- The key therefore exists twice: in `keys/antigravity.key` for the hooks, and as the literal in `mcp_config.json` for the MCP client. The user accepted this explicitly on 2026-11-24.
- The doctor hash-compares the two copies without printing either and `WARN`s when they differ [verified: `tests/test_doctor.py::test_agy_hash_compare_matches_and_warns_when_differing_without_printing_keys`]. A difference shows up as a working hook with a 401 on the MCP tools, or the other way round.

Second copy: the literal `Authorization` header of the `a2a-coord` entry in `~/.gemini/config/mcp_config.json` (keep that file mode 0600, out of any dotfiles repository and out of chezmoi). A rotation must replace it as well as the key file.

## 5. Lifecycle

### 5.1 Create

- One key per card, issued on a TTY, shown once:

```sh
docker compose exec -it coordination a2a-coord key create --scope local-harness --agent <card> --expires 90d
```

- Copy it into `keys/<harness>.key` at once (section 9). For `antigravity` also put it in the `mcp_config.json` entry.

### 5.2 Rotate

1. Issue the replacement. The old key keeps working until the grace period ends:

```sh
docker compose exec -it coordination a2a-coord key rotate <key_id> --grace 24h
```

2. Write the new key to `keys/<harness>.key`. The hooks read the file on their next call, and for `claude-code`, `a2a-mcp-headers` runs at connect and after a `401`/`403`. During the grace window the old key stays valid and MCP switches on reconnect or after the first `401` post-grace-window, retrying without a restart **[design]**.
3. For `antigravity` only: also replace the literal in `~/.gemini/config/mcp_config.json`, inside the grace window. agy may need a new session to reread that file **[unverified]**.
4. Run `bin/a2a-doctor`. It must show no `WARN` about the key files and both probes accepted.

### 5.3 Expiry

- Nothing warns before a key expires. The first sign is a 401 from the server.
- The doctor's probe then says "expired or revoked, run key rotate" [verified by reading `bin/a2a-doctor`, 2026-11-29: `the server rejected the <harness> key (status 401): expired or revoked, run key rotate`].
- `a2a-coord key list` shows each key's expiry date. Look a month ahead, and note it in your calendar.
- Rotate before the expiry. For a key that has already expired, create a new key and revoke the old one (see [`../runbooks/operations.md`](../runbooks/operations.md) section 11); whether `key rotate` accepts an expired key is **[unverified]**.

### 5.4 Revoke

`a2a-coord key revoke <key_id>` ends a key at once. Hooks stay silent; the doctor shows the 401.

## 6. What the doctor checks

All built and covered by `tests/test_doctor.py` [verified: the cases named in sections 3, 4 and 5 and in [`doctor.md`](doctor.md)]; the checks are table-driven from the table of section 2, one block per harness. The doctor's own behaviour (output shape, never printing a key, bounded requests) is in [`doctor.md`](doctor.md).

- Per harness:
  - the key file exists (else `FAIL`; while a fallback source is in use, `WARN` with the migration commands)
  - the key file has mode 0600 and its directory 0700 (else `WARN`)
  - the file contains exactly one valid line (the 1-line rule) and looks like an `a2ak_` key (else `FAIL`; the line is not printed)
  - the key is accepted by the server through the registration probe (a 401 or 403 is a `FAIL` that says "expired or revoked, run key rotate")
- For `claude-code`: the plugin's `claude/mcp.json` names the helper and the helper is executable.
- For `antigravity`: the `a2a-coord` entry exists in `mcp_config.json`, its URL is the effective server URL plus `/mcp`, and the hash of its literal equals the hash of the key file (`WARN` when they differ; neither value is printed).
- `A2A_API_KEY` is not checked at all.

## 7. Invariants

- A key is never in a command line, in a repository, or in a chezmoi-managed file.
- A key is never printed: not by a hook, not by the helper's error path, not by the doctor. The helper prints the key only inside the header JSON it hands to Claude Code.
- The plugin never edits a harness's config. The `mcp_config.json` entry for agy is yours to add and to change.
- Hooks fail closed and silent: with no usable key they send no request, print nothing and exit 0. The helper also prints nothing, but exits 1, because Claude Code reads its exit status.
- A handle is not a credential. Nothing in the key files or the helper depends on a session.
- The key never enters a subprocess environment: it travels to curl on stdin, and to Claude Code on the helper's stdout.

## 8. Adding a harness

A new harness is exactly:

1. One row in the table of `bin/a2a-lib.sh` and the doctor (harness id, card prefix, key file, the `harness.key_file` entry in `config.json`, old source if any).
2. One section of this file, headed by the harness id, ending with a line that starts exactly `Second copy:` followed by `none` or by where the second copy lives. If a harness's MCP client can read a file or run a helper, the answer is `none`.
3. One test block that exercises the hook read, the doctor checks and, when there is a second copy, the hash comparison.

A test that requires every table row to have a section here that states its second copy was designed so that a harness cannot be added without answering the question; no such test was found in `tests/` on 2026-11-29 **[unverified]**.

## 9. Migration from the old layout

Run these in your own terminal. None of them prints a key.

```sh
mkdir -p -m 700 ~/.config/a2a-coord/keys

# Claude Code: move the old key file
mv ~/.config/a2a-coord/api-key ~/.config/a2a-coord/keys/claude-code.key

# agy: copy the literal out of the global MCP file into the canonical key file
jq -r '.mcpServers["a2a-coord"].headers.Authorization' ~/.gemini/config/mcp_config.json \
  | sed 's/^Bearer //' \
  | (umask 077; cat > ~/.config/a2a-coord/keys/antigravity.key)

bin/a2a-doctor
```

- The `mv` keeps the old file's mode 0600. Check with `ls -l ~/.config/a2a-coord/keys`.
- The agy command leaves the literal in `mcp_config.json` where it is: that is the second copy.
- If the `a2a-coord` entry is missing, `jq` writes the text `null` into the new file. The doctor's shape check then fails with `does not look like an a2a key`; remove the file and add the entry first.
- Remove the `export A2A_API_KEY=...` line from your shell profile. Nothing reads it any more. That profile and the rest of your dotfiles setup are yours to edit; this repository does not touch them.
- Until you migrate, the old sources keep working for one release and the doctor `WARN`s.

## 10. Guards

- The doctor's table-driven checks (section 6).
- `scripts/check-public-leaks.sh` fails on a key-shaped string, `a2ak_<env>_<id>_<secret>` with real-looking parts. A placeholder such as `a2ak_REPLACE_WITH_YOUR_KEY` is allowed [verified by reading `scripts/check-public-leaks.sh`, 2026-11-29: the "A2A API key (real shape)" rule and the `FAKE-` and placeholder exemption; the script passed on this documentation change].
- A general secret scanner, `gitleaks`, runs in CI (job `gitleaks` in `.github/workflows/ci.yml`, [verified 2026-11-29 by reading the workflow]); a pre-commit hook for it was designed and none was found in the repository **[unverified]**.
- The user's dotfiles or chezmoi repository is outside this repository. The user owns that setup. A scanner there is an optional follow-up; nothing here depends on it.

## 11. Decisions and why

The decisions were made with the user on 2026-11-24 and are settled.

- **One canonical file per harness, read by everything that can read a file.** Why: one place to rotate, one thing for the doctor to check.
- **Claude gets its header from a `headersHelper`, not from a stored copy.** Why: the helper reads the same file the hooks do, so there is no second copy to drift, and it works from a GUI launch.
- **agy keeps a second copy, stated everywhere.** Why: its MCP client takes only a literal header in the global file. The user accepted this; the doctor compares hashes so a drift is visible.
- **The key is per card, not per session.** Why: handles are routing labels; a per-session key would need issuing on every start.
- **Fallbacks last one release.** Why: an upgrade must not break a working install, and the doctor tells you how to migrate.

Rejected alternatives for Claude's MCP credential:

| Alternative | Why not |
| --- | --- |
| Claude Code's `userConfig` credential store | The key would sit in a store the doctor cannot read: a second copy it cannot see or compare |
| A literal in the user scope of `~/.claude.json` | That file is mode 644, so the key would be readable by every local user |
| An environment variable (`A2A_API_KEY`) | It needs a shell export, is missing under a GUI or IDE launch, and needs a restart on every rotation |
| An `env` block in Claude's `settings.json` | The key would be in the environment of every subprocess Claude starts |
