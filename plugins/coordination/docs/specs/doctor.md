# `bin/a2a-doctor`: the install check

Decision Z21 item 7 (master plan 12.3). `a2a-doctor` is the one thing left of the old S1-INST installer: a command the **user runs by hand** that checks the install of the plugin and prints what to do about each finding. It is not a hook, it is named in neither `hooks.json` nor `claude/hooks.json` [verified, `tests/test_plugin_layout.py::test_neither_hooks_file_names_the_doctor`], and unlike the hooks it may print to stdout and exit non-zero.

Tags used below: **[verified]** names the test that pins the point; **[unverified]** says what was not run.

**State after the config.json rework (work stream WS-C, 2026-12-07).** The settings file and the `A2A_*` tunables are gone: the doctor reads `config.json` (sections 3, 4.2, 4.3, 4.4 and 4.6 changed) and lists the old variables and a leftover settings file as warnings. `tests/test_doctor.py` has not been rewritten yet, so a `[verified: ...]` tag in a paragraph this rework did not touch names a test written before it and is not re-run; every changed paragraph says `[unverified]` and what was run by hand.

## 1. Invocation, output, exit status

```text
a2a-doctor [--no-network]
a2a-doctor -h | --help
```

- Plain ASCII, no colour. One line per check, prefixed `OK`, `WARN`, `FAIL` or `INFO` and padded to six columns; sections open with a `== Name ==` line; the last line is `a2a-doctor: N FAIL, M WARN`. [verified: every run of `tests/test_doctor.py` goes through `World.run`, which fails on a line of any other shape, on a non-ASCII byte or an escape character, and when the summary does not equal the number of `FAIL` and `WARN` lines.]
- Exit status: `0` when there is no `FAIL` (any number of `WARN` and `INFO`), `1` when there is at least one `FAIL`, `2` for a usage error (any argument but `--no-network`; a usage line on stderr, nothing on stdout). `-h` and `--help` print the usage and exit 0. [verified: `test_a_usage_error_exits_2_...`, `test_help_prints_the_usage_...`, `test_exit_status_is_1_exactly_when_there_is_a_fail`, `test_a_warning_alone_does_not_make_the_exit_status_1`]
- `--no-network` skips the server section: no request at all. [verified: `test_no_network_makes_no_request`]
- It never hangs: every curl has `--connect-timeout 2` and `--max-time 5`. The worst case is the health check plus two probes and two ends, about 25 s. [verified: `test_a_slow_server_is_cut_at_5_seconds_...`, `test_a_probe_that_hangs_is_cut_at_5_seconds_too`, `test_every_curl_call_is_bounded_protocol_limited_and_ignores_proxies`]
- Runs under dash and under `bash --posix` with identical output. [verified: `test_it_runs_under_bash_posix_...`] `shellcheck -s sh -S style` and `dash -n` are clean. [verified: `test_the_doctor_is_shellcheck_clean_at_style_level`, `test_the_doctor_parses_under_dash`]

## 2. What it never does

Each point has a test; `World.run` applies the last three to every run.

- It edits no harness config, config.json, settings file or key file, and writes no file at all: the whole temporary tree (HOME, TMPDIR, the working directory, with modes, mtimes, sizes and content hashes) is the same before and after, whatever the outcome. An orphan file it reports is not deleted. [verified: `test_the_doctor_writes_nothing_and_changes_nothing_under_the_temporary_tree`, `test_nothing_in_the_doctor_writes_runs_the_harnesses_or_evaluates_text`]
- It prints no key and no part of one. Text taken from a file or the environment is reduced to printable ASCII, any `a2ak_` run in it is replaced by `a2ak_<hidden>`, and it is cut at 200 characters; nothing a server sends is printed except a handle that matched the handle grammar and the card. The value of an agy entry's own `url` is never shown. [verified: every `World.run` checks stdout and stderr for the key and for its inner pieces; `test_a_key_file_that_does_not_look_like_a_key_is_a_fail_and_is_never_printed`, `test_an_orphan_name_that_holds_a_key_is_shown_with_the_key_hidden`, `test_an_entry_url_that_is_not_the_effective_server_url_is_a_warning_and_is_not_echoed`]
- No key is in a child's argument list or environment. It reaches curl on stdin (`printf 'header = "Authorization: Bearer %s"\n' | curl -K -`; `printf` is a built-in, and the key sits only in non-exported shell variables, which are unset first, all five of them (`dr_ckey`, `dr_atok`, `dr_etok`, `dr_eauth`, `pr_key`), so that an imported variable of the same name cannot make them exported; the Opus review of PR #105 found two of the five missing, and `test_no_imported_secret_holder_reaches_a_child_on_the_probe_path_either` now imports all five and runs the probe path). `A2A_API_KEY` is noted as set or not and then unset, so no child inherits it. The script starts with `set +x`, so `sh -x a2a-doctor` does not trace a key [verified: `test_a_shell_trace_does_not_print_a_key`, `test_a_trace_in_shellopts_does_not_print_a_key_under_bash`]. Known and accepted: the effective server URL is printed as it is, so a password written into the URL (`user:pass@host`, allowed by the URL guard like in the hooks) would be shown; it cannot be an API key from the key files. [verified: `test_a_key_is_never_in_any_process_argument_list_or_a_childs_environment` (the sampler of the agy hook tests, for each key), `test_a_fake_curl_sees_the_key_on_stdin_only_and_every_call_is_bounded`, `test_the_doctor_leaves_the_environment_variable_out_of_every_child`, `test_an_imported_variable_of_the_same_name_as_a_secret_holder_does_not_reach_a_child`] The sampler cannot see `A2A_API_KEY` itself: a forked subshell shows its parent's initial environment in `/proc`, so that test runs without it and the fake-curl and fake-`sed` tests cover the variable.
- It never runs `claude` or `agy`. [verified: `World.run` puts a fake `agy` and a fake `claude` first on PATH and fails when either leaves its marker; the static test finds no such command in the code.]

## 3. config.json read

Like the hooks: `LC_ALL=C`, then `. "$DIR/a2a-lib.sh"` (`$DIR` is the folder of the script). The file is `A2A_CONFIG_FILE`, else `${XDG_CONFIG_HOME:-$HOME/.config}/a2a-coord/config/config.json` (not `A2A_CONFIG_DIR`, deliberately: the hooks, the doctor and `bin/a2a-config` must agree). `jq` is a hard dependency of the hooks and of this check; there is no fallback and no default that is used silently. The settings file `~/.config/a2a-coord/settings` and `A2A_SETTINGS_FILE` are no longer read (section 4.3 says what the doctor does when it finds them).

The checks of the file are `a2a_validate_config` of the lib: one `jq` program over `config.json` and `servers/coordination/src/coordination/config_schema.json`, which makes the same checks as `coordination.configfile.validate` (type, bounds, enum, nullable, the formats url, card, cidr and text, unknown sections and keys, the harness a key belongs to, and the constraints, including the per-harness `listen_max_s <= listen_safety_cap_s`). It prints one problem per line, the same wording as the Python side, and the doctor shows each as a `FAIL`. The effective values come from the same program (`a2a_jq_config effective <harness>`): harness value over `client` section over schema default; the environment is not a source. A lib that is missing is `FAIL a2a-lib.sh not found next to a2a-doctor` and the rest still runs. It also works when started as `sh a2a-doctor` from its own folder (no slash in `$0`).

The server URL (`client.server_url`, as claude-code sees it) is checked once, as the hook scripts check it: `http://` or `https://` followed by at least one character, and only `A-Za-z0-9._~:/@%-`. A bad one is a `FAIL` with the reason (the value is not echoed) and the network checks are skipped; the snippet then shows the default `http://127.0.0.1:8120`. A trailing `/` is dropped. The hooks' own rule `a2a_url_check` decides: plain `http://` is accepted only for `127.0.0.1`, `localhost` and `[::1]` (optional port), any other host must be `https://`; an `http://` URL to another host is a `FAIL` ("is plain http to a host that is not loopback (the hooks refuse it: use https://, ...)") and the network checks are skipped, so the doctor never sends a key where a hook would not.

**[unverified]** as a test: `tests/test_doctor.py` still describes the settings file and the old variables, and is rewritten for config.json in a later step of work stream WS-C; none of this section is pinned by a test yet. **Checked by hand on 2026-12-07** (not a test): the jq validator and `coordination.configfile.validate` give the same verdict on 1,526 documents (107 hand-written valid and invalid ones and 1,419 generated per key: default, null, wrong type, bounds, enum and format cases) and the same problem text on all but one (the display of a NUL in a URL).

## 4. Sections and checks

### 4.1 Install commands (always, `INFO`)

`claude plugin marketplace add rockad/agentic-hub`, `claude plugin install coordination@agentic-hub`, `agy plugin install https://github.com/rockad/agentic-hub/tree/main/plugins/coordination`, and the rule that plugins install only from the remote `main`, never from a copied or symlinked folder. [verified: `test_the_install_commands_and_the_remote_main_rule_are_always_printed`] The agy command is itself **[unverified]** as an install from a GitHub tree URL (README, Install).

### 4.2 Plugin files

| Check | Result |
| --- | --- |
| `a2a-lib.sh` next to the doctor | `OK`, else `FAIL` |
| `a2a-register a2a-listen a2a-pending a2a-agy-session a2a-agy-pending a2a-agy-listen` exist | `OK`, else `FAIL` |
| ... and are executable | `OK`, else `FAIL` |
| `curl` on PATH | `OK`, else `FAIL` |
| `jq` on PATH (hard dependency: the hooks read config.json with it and do nothing without it) | `OK jq found (the hooks and this doctor need it to read config.json)`, else `FAIL jq not found: the hooks need it to read config.json and do nothing without it (install jq: apt install jq, or brew install jq)` |
| `awk` on PATH (S3-SEC d2: the agy hooks read the key of `mcp_config.json` with it) | `OK`, else `FAIL` |
| no script of `bin/` (`a2a-lib.sh`, `a2a-doctor`, `a2a-config`, `a2a-mcp-headers` and the six hook scripts) has a group or other write bit | `OK no script in bin/ is writable by group or other`, else one `WARN bin/<name> has mode <mode>: group or other can write it (fix: chmod g-w,o-w <path>)` per file (the usual cause is a checkout made under umask 002) |
| `../skills/a2a-wake/SKILL.md` exists (AW4, Z23: the skill that arms the opt-in agy idle wake) | `OK`, else `WARN` (a missing skill does not break the hooks) |
| version from `../plugin.json` (`jq` when present, else `sed`) | `INFO plugin version X`, else `WARN` |

[verified: `test_all_scripts_are_found_and_the_version_is_printed`, `test_a_missing_script_is_a_fail`, `test_a_script_that_is_not_executable_is_a_fail`, `test_the_version_is_read_with_and_without_jq`, `test_an_unreadable_plugin_json_is_a_warning` for the rows that did not change.] **[unverified]** the `jq` row and the `bin/` mode row are pinned by `tests/test_doctor.py::test_without_jq_the_doctor_fails_with_the_jq_text_and_prints_no_config_content` and `::test_a_group_writable_script_is_a_warning_with_its_fix_and_the_clean_tree_is_ok` (passed in the hooks half of the 2026-12-07 run).

### 4.3 Config file (`config.json`)

Effective path as in section 3. The hooks accept the file only when it is the user's own and no group or other write bit is set (a positive `find` check), so the doctor reports exactly that as a `FAIL`; a file that others can only read is a `WARN`. Outcomes and the exact line texts (`<path>` is the file's path, `<mode>` its octal mode, `<problem>` one line of the validator):

| Finding | Level and line |
| --- | --- |
| missing | `FAIL config.json is missing at <path>: the hooks do nothing until it exists. Create it with: bin/a2a-config init` |
| a directory | `FAIL config.json <path> is a directory; the hooks do nothing (it must be a file: create it with bin/a2a-config init)` |
| not a regular file | `FAIL config.json <path> is not a regular file; the hooks do nothing` |
| exists | `OK config.json <path> exists`, then the checks below |
| not owned by you (`test -O`, as in the lib) | `FAIL config.json <path> is not owned by you: the hooks refuse a file you do not own` |
| not readable | `FAIL config.json <path> is not readable: the hooks do nothing` |
| mode with a group or other write bit | `FAIL config.json mode <mode> lets group or other write it: the hooks refuse it (chmod 600 <path>)` |
| mode with a group or other read bit (no write bit) | `WARN config.json mode <mode> lets group or other read it (chmod 600 <path>)` |
| mode with only the owner execute bit, setuid, setgid or sticky on top of 0600 | `WARN config.json mode <mode> is wider than 600 (chmod 600 <path>)` |
| mode 0600 or 0400 | `OK config.json mode <mode>` |
| mode cannot be read | `INFO config.json mode could not be read` |
| not JSON | `FAIL config.json is not valid JSON: the hooks do nothing until it is fixed (fix it by hand, then run: bin/a2a-config validate)` |
| any schema problem | one `FAIL config.json is invalid: <problem>` per problem (for example `client.listen_round_s: 9999 is outside 1..900`), then `INFO the hooks do nothing until config.json is valid; fix the keys above by hand or with bin/a2a-config set, then run: bin/a2a-config validate` |
| valid | `OK config.json is valid: every key is checked against config_schema.json` |
| `jq` missing | `INFO config.json is not validated: jq is not installed` (the `FAIL` is in section 4.2) |
| `a2a-lib.sh` missing | `INFO config.json is not validated: a2a-lib.sh is missing` |
| the schema file is missing | `FAIL the config schema servers/coordination/src/coordination/config_schema.json is missing (reinstall the plugin)` |

The config directory (`${XDG_CONFIG_HOME:-$HOME/.config}/a2a-coord`) with a mode wider than 0700 is a `WARN`; a missing one is `INFO`. The mode is read with `stat -c %a` and falls back to `stat -f %Lp` (macOS). When the file is valid, each harness block lists the effective value and the source of every hook key (`INFO <harness> effective <key> = <value> (default|section|harness)`; a null card or key file shows `(not set: derived)`; the keys with no consumer yet, `reserved` in the schema, are not listed; the `client.cli_*` keys belong to the CLI and are not listed either).

**Ignored environment variables.** Every `A2A_*` variable that is set and is not a bootstrap, per-job or test variable (`A2A_TEST_*`, `A2A_TCK_*`) is ignored by the hooks and the server. The doctor lists each one it finds, by name only (the value is never printed), as a `WARN`, with the `config.json` key it maps to; the mapping is the one of `configfile.ignored_env` (the variable named in the `old` field of a schema key; a per-harness key is written `harnesses.<harness>.<name>`; when two keys share a variable the first in the schema wins). A run with none says `OK no ignored A2A_* environment variable is set`.

| Variable | Line |
| --- | --- |
| mapped, for example `A2A_SERVER_URL` | `WARN A2A_SERVER_URL is set in the environment: ignored; set client.server_url in config.json` |
| `A2A_LISTEN_MAX_S` | `WARN A2A_LISTEN_MAX_S is set in the environment: ignored; set harnesses.<harness>.listen_max_s in config.json` |
| `A2A_CARD`, `A2A_AGY_CARD` | `WARN <name> is set in the environment: ignored; set harnesses.<harness>.card in config.json` |
| `A2A_SETTINGS_FILE` | `WARN A2A_SETTINGS_FILE is set in the environment: ignored; the settings file is gone, use config.json` |
| any other, for example `A2A_FOO` | `WARN A2A_FOO is set in the environment: ignored; it is not a source of any setting` |

**Leftover settings file.** `${XDG_CONFIG_HOME:-$HOME/.config}/a2a-coord/settings` is no longer read. When it exists (a symlink included) the doctor names the key each of its lines maps to (names only, never a value) and edits nothing:

- `WARN leftover settings file <path>: the hooks no longer read it. Move its settings into config.json (A2A_SERVER_URL -> client.server_url; A2A_AGY_CARD -> harnesses.antigravity.card; ...), then delete it`
- the pairs it knows: `A2A_SERVER_URL -> client.server_url`, `A2A_CARD -> harnesses.claude-code.card`, `A2A_AGY_CARD -> harnesses.antigravity.card`, `A2A_KEY_FILE -> harnesses.claude-code.key_file`, `A2A_AGY_KEY_FILE -> harnesses.antigravity.key_file`, `A2A_LISTEN_BACKGROUND -> now an environment variable per job only`
- `WARN leftover settings file <path>: the hooks no longer read it; it holds no setting that maps to config.json. Delete it` when no line maps to anything.

**[unverified]** as tests: no test pins this section yet (the old settings-file tests of `tests/test_doctor.py` are replaced in a later step of WS-C). Run by hand on 2026-12-07 with a temporary `HOME`: each line above appeared as written for the matching case (missing, invalid, not JSON, unknown keys, mode 666, mode 644, jq hidden from PATH, ignored variables, leftover settings file with and without mapped lines). A file owned by another user (`not owned by you`) was not run (needs a second account); `test -O` is the same test the lib uses. **[unverified]** on a real macOS (BSD `stat -f %Lp` form, `-O` on another user's file).

**Background listener line** (decision Z24, always one `INFO` line at the end of this section; never `WARN` or `FAIL`, because off is the default and a choice, not a fault). `A2A_LISTEN_BACKGROUND` is a per-job environment variable: there is no file source, so the doctor reads only the environment:

| `A2A_LISTEN_BACKGROUND` (environment) | Line |
| --- | --- |
| unset or empty | `INFO A2A_LISTEN_BACKGROUND is not set: a background Claude session is not woken (the default). To let one run the listener, set A2A_LISTEN_BACKGROUND=1 in that job's environment (a per-job variable, not a config.json key), then restart it` |
| exactly `1` | `INFO A2A_LISTEN_BACKGROUND=1: a background Claude session (CLAUDE_CODE_SESSION_ATTENDED=0) runs the listener and registers like an attended one, if its environment has a numeric CLAUDE_PID; it is set per job (claude --bg --settings '{"env":{"A2A_LISTEN_BACKGROUND":"1"}}'), there is no file source` |
| anything else | `INFO A2A_LISTEN_BACKGROUND is set but is not exactly 1, so it is off: a background Claude session is not woken. Use the value 1 in the job's environment` (the value is not echoed) |

Only the exact value `1` counts, as in `a2a-listen` and `a2a-register`. **[unverified]** as a test: the old tests of this line read the settings file too and are rewritten with the rest.

### 4.4 Per-harness key blocks (Z22; claude-code and antigravity)

Since Z22 ([`harness-keys.md`](harness-keys.md)) sections 4.4 and 4.5 are driven from the harness table in `bin/a2a-lib.sh` (`a2a_harness_table`), one block per harness, each opened by a `== Harness: <id> ==` line. The first build checked one Claude key file, `~/.config/a2a-coord/api-key`, and an exported `A2A_API_KEY`; both are gone from the checks.

The key file of a harness is, in this order: the override (`harnesses.<harness>.key_file` of config.json, a leading `~/` meaning the home directory; the old `A2A_KEY_FILE` and `A2A_AGY_KEY_FILE` variables are ignored and listed in section 4.3), the canonical `~/.config/a2a-coord/keys/<harness>.key` when readable, then for one release the old source (`~/.config/a2a-coord/api-key`, or the first `a2ak_` token of `~/.gemini/config/mcp_config.json`).

| Finding | Level |
| --- | --- |
| `keys` directory exists and is not a directory | `FAIL` |
| `keys` directory mode wider than 0700 | `WARN` "chmod 700" |
| no canonical file and no fallback | `FAIL`, with how to create it: you create it, the doctor never does; `mkdir -p -m 700 ~/.config/a2a-coord/keys`, then a mode-0600 file whose first line is the API key issued by the server's admin tool |
| no canonical file, fallback in use | `WARN` naming the fallback and printing the migration commands of [`harness-keys.md`](harness-keys.md) section 9; the fallback file gets the same mode and shape checks (`FAIL` for a non-regular or unreadable file) |
| a directory, not a regular file, missing (override) or not readable | `FAIL` |
| mode with any group or other bit (S3-SEC d1) | `FAIL` "lets group or other access it" |
| mode with only the owner execute bit, setuid, setgid or sticky on top of 0600 | `WARN` |
| more than one line, or first line not `^a2ak_[A-Za-z0-9._~+/=-]+$` (empty, blank first line, CRLF, a space, a quote, a `$`...) | `FAIL` "has more than one line" or "does not look like an a2a key"; the line is not printed and the probe of that harness is skipped |
| otherwise | `OK` mode, `OK` "first line looks like an a2a key" |

The pattern is the brief's `^a2ak_[A-Za-z0-9._~+/=-]*$` with at least one character after the prefix (`a2ak_` alone is not a key). The character set is the one `a2a-register` lets through to the curl config line. `A2A_API_KEY` is **not checked at all** (no `INFO`, no `WARN`; it is unset so no child inherits it). [verified: `test_the_keys_directory_mode_is_checked_against_0700`, `test_multiline_claude_key_file_is_a_fail_matching_mcp_headers`, `test_multiline_fallback_agy_and_override_key_files_all_fail`, `test_a2a_api_key_is_not_checked_or_warned_and_never_printed`, `test_claude_fallback_api_key_warns_with_migration_commands_and_still_probes`, `test_claude_canonical_wins_over_legacy_api_key_without_warning`]. The `FAIL ... is missing` wording and the agy `WARN` were also read on 2026-11-29 from a run with a temporary `HOME`.

**Claude-only lines** (after the key checks) [verified before the config.json rework by `test_claude_headers_helper_and_mcp_json_checks`; not re-run since]:

| Finding | Level |
| --- | --- |
| `claude/mcp.json` missing or unreadable, or not valid JSON | `FAIL` |
| `claude/mcp.json` does not declare a `headersHelper` ending in `bin/a2a-mcp-headers` (`jq`, else a text match) | `FAIL`; otherwise `OK` |
| `bin/a2a-mcp-headers` missing or not executable | `FAIL`; otherwise `OK bin/a2a-mcp-headers present and executable` |

The mode of `bin/a2a-mcp-headers` is no longer compared with 0755 here: every script of `bin/` is checked for a group or other write bit in section 4.2 (the old 755 and 775 rows are gone). The key and directory checks have their own stricter rules (a group or other bit on a key file is a `FAIL`). The old row that warned when `A2A_KEY_FILE` in the shell differed from the settings file is gone with the variable: the key file path is `harnesses.claude-code.key_file` of config.json, which `bin/a2a-mcp-headers` reads too. [verified: `tests/test_doctor.py` (the ignored-variable, leftover-settings, jq-missing and group-writable-script tests) and `tests/test_hook_config_failures.py`, hooks half of the 2026-12-07 run.]

### 4.5 Antigravity (agy)

The agy-only checks that follow the key block read `~/.gemini/config/mcp_config.json`, the file that holds the second copy of the key (the key file of the hooks is the one in the block above).

| Finding | Level |
| --- | --- |
| missing | `WARN` "agy entry not set up" (agy is optional for a Claude-only user) |
| a directory | `FAIL`; not readable: `WARN` |
| mode with any group or other bit (S3-SEC d1) | `FAIL` (it holds a key) |
| mode with only the owner execute bit, setuid, setgid or sticky on top of 0600 | `WARN` (it holds a key) |
| `jq` present and the file is not a JSON object | `WARN` "agy will not load it"; the text checks below still run |
| no `a2a-coord` entry (`jq`: `.mcpServers` has the key; no `jq`: the quoted name `"a2a-coord"` in the first 64 KiB) | `WARN` "agy entry not set up" |
| entry present, first `a2ak_` token missing | `FAIL` "has an a2a-coord entry but no a2ak_ key" |
| ... is the placeholder `a2ak_REPLACE_WITH_YOUR_KEY` | `FAIL` (the snippet was pasted and the key not replaced); no agy probe |
| ... is not of the form `a2ak_<env>_<keyid>_<secret>` | `FAIL` |
| `jq`: entry `url` (or the legacy `serverUrl`) is not `<server url>/mcp` | `WARN` (the entry's own value is not printed) |
| `jq`: entry has no `Authorization` header | `WARN` |
| `jq`: the first `a2ak_` token of the file is not the entry's | `WARN` "another a2ak_ key before the one in the a2a-coord entry" (since S3-SEC d2 the agy hooks read only the a2a-coord entry's Authorization header, so the stale token is ignored; remove it by hand) |
| the key file of the hooks (not a fallback) and the entry's literal hash differently (compared by `sha256sum`, `shasum` or `cksum`, neither value printed; `INFO` "comparison skipped" when none of the three exists) | `WARN` "antigravity key file and mcp_config.json literal differ (copy the current key to both places during rotation)"; equal is `OK` [verified: `test_agy_hash_compare_matches_and_warns_when_differing_without_printing_keys`] |
| orphan: `$HOME/.gemini/config/plugins/coordination/mcp_config.json` exists | `WARN` with the exact path (the pre-Z20 plugin-folder file; delete it by hand) |
| orphan: another server named `a2a-...` besides `a2a-coord` (`jq`: the keys of `.mcpServers`; no `jq`: quoted strings starting `"a2a-` found by text, which may be a false positive) | `WARN`, up to five names, key-shaped text hidden |

The entry's own literal is read the way `a2a-agy-session` reads a key file: the first `a2ak_[A-Za-z0-9_-]*` token in the first 64 KiB, which must match `a2ak_*_*_*` (the agy hooks apply the same rule to `keys/antigravity.key`). A token past 64 KiB is therefore not found, exactly as the hooks do not find it. [verified: `test_a_missing_agy_file_is_a_warning_...`, `test_the_agy_file_mode_is_checked_against_0600`, `test_a_good_agy_entry_is_ok`, `test_a_file_without_an_a2a_coord_entry_is_a_warning`, `test_an_empty_object_and_a_file_without_mcpservers_are_a_missing_entry`, `test_an_entry_without_a_usable_key_is_a_fail`, `test_the_placeholder_key_is_a_fail_and_is_not_probed`, `test_an_entry_url_that_is_not_the_effective_server_url_...`, `test_the_legacy_serverurl_key_counts_as_the_entry_url`, `test_a_first_key_that_is_not_the_entrys_key_is_a_warning`, `test_a_file_that_is_not_valid_json_...`, `test_the_old_pre_z20_plugin_folder_file_is_an_orphan_warning_...`, `test_another_a2a_server_entry_in_the_global_file_is_an_orphan_warning`, `test_without_jq_the_entry_and_orphans_are_found_by_text_...`]

The section ends with the snippet, as two `INFO` lines (an instruction, then the JSON on one line), consistent with the README:

```json
{"mcpServers": {"a2a-coord": {"type": "http", "url": "<server url>/mcp", "headers": {"Authorization": "Bearer a2ak_REPLACE_WITH_YOUR_KEY"}}}}
```

The instruction: merge it into the existing `mcpServers` object by hand, keep the file mode 0600, the plugin never edits it. [verified: `test_the_agy_snippet_is_printed_with_the_placeholder_and_the_effective_url`] That agy accepts `"type": "http"` in a global `mcp_config.json` is **[unverified]**: the spikes verified `url` and `headers`, and `server-api.md` 11.2 carries both spellings; the field is harmless to a reader that ignores it, and the README snippet carries it too so the two agree.

### 4.6 Server (skipped by `--no-network` and by a bad URL)

1. `GET <url>/healthz`, no key. `200` is `OK`; any other status, or no answer, is `FAIL` with the status or "no answer", the URL, and the hint that the stack runs under `plugins/coordination` with `docker compose up`. No server text is printed. When it fails the probes are skipped (`INFO probe sessions skipped`): [verified: `test_healthz_200_is_ok`, `test_healthz_with_another_status_is_a_fail_...`, `test_healthz_with_nothing_listening_is_a_fail_no_answer_and_fast`]
2. Claude probe, only when the Claude key is usable. The card is `harnesses.claude-code.card` of config.json, else `claude-code@<short host name>` computed as `a2a-register` does (first label, lowercased, characters outside `a-z0-9-` replaced by `-`, 32 bytes, leading `-` dropped). It must match `^[a-z0-9][a-z0-9-]{0,31}@[a-z0-9][a-z0-9-]{0,31}$`, otherwise `FAIL` "not a valid card" and no probe. The request is `a2a-register start`'s without a name hint: `POST /sessions` with `{"card": ..., "harness_session_id": "doctor-<pid>"}`, `Authorization` on stdin. Outcomes: `200` or `201` with a handle that matches the handle grammar (`server-api.md` 5.1) and begins with the card is `OK "Claude key accepted: registered as <handle>"`; `401` or `403` is `FAIL "the server rejected the Claude key"`; a 2xx without a valid handle is `FAIL`; no answer is `FAIL`; any other status is `FAIL` with the status only. The server's body is never printed.
3. After a successful registration the probe session is ended as `a2a-register end` does (`POST /sessions/end`, the same body) and the result is `INFO` "probe session ended", or `INFO` "could not be ended (status N); it ends by itself when idle". A registration that failed is not ended.
4. agy probe, only when a well-formed `a2ak_` token can be read from the antigravity key file (`keys/antigravity.key`, or the one-release fallback in the agy file; so not the placeholder): the same, with the card `harnesses.antigravity.card` of config.json, else `antigravity@<machine>` computed as `a2a-agy-session` does (`uname -n | cut -d. -f1`, lowercased, characters outside `a-z0-9\n-` replaced by `-`, 32 bytes), which must start `antigravity@` with a machine of `[a-z0-9][a-z0-9-]{0,31}`.

[verified: `test_a_healthy_install_is_all_green_and_exits_0`, `test_the_doctor_calls_healthz_without_a_key_and_registers_and_ends_a_probe_per_harness` (the bodies, headers and order the stub saw), `test_a_rejected_claude_key_is_a_fail`, `test_another_probe_status_is_a_fail_with_the_status_only`, `test_a_registration_without_a_valid_handle_for_this_card_is_a_fail_...`, `test_a_probe_session_is_ended_and_a_failed_end_is_info`, `test_the_end_request_is_not_sent_for_a_failed_registration`, `test_the_default_cards_are_computed_from_the_host_name_like_the_hook_scripts`, `test_a_host_name_with_odd_characters_is_reduced_like_the_hooks_do`, `test_an_invalid_claude_card_is_a_fail_and_not_probed`, `test_an_invalid_agy_card_is_a_fail_and_not_probed`, `test_with_no_usable_claude_key_only_the_agy_probe_runs`, `test_with_no_agy_key_only_the_claude_probe_runs`, `test_a_rejected_agy_key_is_a_fail_naming_agy`, `test_every_call_is_bounded_and_ignores_proxies` (a proxy variable does not divert a probe)]

A probe registers a real session on the server for a moment (`doctor-<pid>`, no name hint) and ends it again; the server may record both in its audit trail.

## 5. Not covered, and open

- **[unverified]** against the real server image: the tests use a stub that answers the documented statuses and shapes; the `docker compose` stack is not started here (the main session runs the full suite). The key probes against a real `a2a-coord` key were the user's live check; the PM reports the doctor ran with 0 FAIL against the real stack on the agy install of 2026-11-29 (and 1 WARN for a group-writable `bin/a2a-mcp-headers`) [reported, tasklist 2026-11-29; not re-run here, because the doctor reads the key files].
- **[unverified]** the real layouts of agy's `mcp_config.json`: only the `mcpServers` object with `url` (or `serverUrl`) and `headers.Authorization` is read, as the spikes recorded it. A different layout is read by the text checks only.
- **[unverified]** macOS: `stat -f %Lp`, the BSD `sed` and `tr` forms and `uname -n` on a Mac are exercised only through fakes or by shape (the script uses the same `tr`/`sed`/`cut` calls as the hook scripts).
- **[unverified]** the path of an installed plugin under either harness: the doctor finds its neighbours from `$0`, so it must be run in place; a symlink to it from elsewhere will not find `a2a-lib.sh` (and says so).
- It does not check that a hook is registered in a harness, that `claude` or `agy` is installed, or that the key's scope or Tailscale identity is right beyond what the server answers to the probe.
- The doctor reads at most 64 KiB of the agy file by text, like the hook; with `jq` it reads the whole file for the structure.
- **[unverified]** config.json (WS-C): no test of `tests/test_doctor.py` covers the config sections yet. Not run at all: a `config.json` owned by another user (the `not owned by you` line; it needs a second account) and a real macOS. The doctor's own network limits (`--connect-timeout 2`, `--max-time 5`) stay literals of the script: they are not hook tunables and have no key in the schema.
- When the claude-code and antigravity harnesses resolve different `client.server_url` values (a per-harness override), the server checks probe only the claude-code one and the antigravity block says so with a `WARN`.
