# shellcheck shell=sh
# a2a-lib.sh: the config reader of the coordination plugin's hook scripts, the doctor and the MCP
# headers helper (docs/specs/config.md, claude-hooks.md and agy-hooks.md). POSIX sh, sourced (`.`),
# never run. No shebang.
#
#   . "${0%/*}/a2a-lib.sh" && a2a_load_config claude-code      (or antigravity)
#
# The one source of every tunable is config.json, by default
# ${XDG_CONFIG_HOME:-$HOME/.config}/a2a-coord/config/config.json (A2A_CONFIG_FILE names another one).
# Its keys, types, bounds and defaults are the single schema
# servers/coordination/src/coordination/config_schema.json, which ships with the plugin; the same schema
# drives the server loader (coordination.configfile) and `a2a-coord config`. There is no settings file,
# no bridge and no fallback: the hooks read no tunable from the environment (the two env-override keys of
# the schema, server.log_level and client.a2a_route, are read by the server and bin/a2a-to-config, not the hooks).
# Only the bootstrap, per-job and test variables are read: A2A_CONFIG_FILE, A2A_STATE_DIR, A2A_PROC_DIR,
# A2A_OWNER_PID, A2A_TEST_*. Any other A2A_* variable is ignored (the doctor lists it), A2A_LISTEN_BACKGROUND included.
#
# a2a_load_config <harness> [<plugin bin dir>]
#   Runs ONE jq call over (config file, schema file, harness name): the jq program below validates the
#   whole document the way coordination.configfile.validate does and resolves the effective value of every
#   `client.*` key and of the `harness.*` keys of the harness (harness value > client section > schema
#   default; the environment is not a source). A key the schema marks `reserved` (no consumer yet) is not
#   emitted and has no `case` branch below. It
#   prints `NAME<TAB>value` lines, and the shell assigns each by an explicit `case` branch to A2A_C_<NAME>
#   (A2A_C_SERVER_URL, A2A_C_LISTEN_ROUND_S, A2A_C_CARD, A2A_C_KEY_FILE, A2A_C_LISTEN_MAX_S ...). A
#   `harness.*` key that has the name of a `client.*` key is called A2A_C_H_<NAME>
#   (A2A_C_H_PENDING_CONNECT_TIMEOUT_S, the agy pending hook; A2A_C_PENDING_CONNECT_TIMEOUT_S is the
#   Claude one). No eval, no `.` of file content, no indirect expansion: a value is only ever assigned.
#   A null value (card, key_file) is the empty string. A number is printed normalised (an int has no
#   leading zero, no fraction and no exponent; a float timeout goes to curl as printed).
#   Returns 0 when every value is valid. Returns 1 when jq is missing, the file is missing, unreadable,
#   untrusted or invalid; then no A2A_C_* name is set by this call and
#     A2A_CFG_NOTE  is one of a few constant texts (never a path, a value or any file content)
#     A2A_CFG_LOG   is the one log line a hook writes (the note, the file path and the fix; never any file
#                   content or key)
#   A script that has a log writes A2A_CFG_LOG and carries on or exits; a hook that prints a line prints
#   the one constant A2A_CFG_HOOK_LINE below (identical in every hook).
#   A file that cannot be trusted is refused as before (S3-SEC m3): one that the user does not own, one
#   whose mode has a group or other write bit, and a symlink whose TARGET is either (`test -O` and
#   `find -L` look through the link). A permission slip on this file would otherwise let another account
#   change client.server_url and collect the bearer key. The mode check is positive (`find ... -print`
#   must name the file), so a missing or failing `find` means "not trusted", never "trusted".
#
# a2a_config_path       sets A2A_CONFIG_PATH to the path of config.json (nothing is read)
# a2a_jq_config <mode> <harness> <config file> <schema file>
#                       the jq program: mode `load` (NAME<TAB>value), `validate` (one problem per line,
#                       the whole document) or `effective` (key<TAB>source<TAB>value, the value last because it
#                       can be empty; for the doctor)
# a2a_schema_path [<plugin bin dir>]   sets A2A_SCHEMA_PATH to the schema file next to this plugin
# a2a_validate_config <config file> [<plugin bin dir>]
#                       prints one problem per line (the whole document, the way
#                       coordination.configfile.validate does) and returns 1 when there is any, or when the
#                       file is not JSON or jq or the schema is missing; 0 and no output when valid. No
#                       trust check: the doctor does that on its own.
# a2a_hook_log <hook> <text>   one line to $A2A_STATE_DIR/hooks.log (the log of the hooks without one)

# The ONE line a hook prints when it cannot use config.json (missing, invalid, untrusted, jq absent).
# Identical byte for byte in every hook that prints a line; the doctor says what is wrong.
# shellcheck disable=SC2034 # read by the scripts that source this library
A2A_CFG_HOOK_LINE='[a2a] config.json is missing or invalid: run bin/a2a-doctor'

# The jq program of a2a_jq_config. Inputs: $cfgs (--slurpfile of the config: exactly one JSON document) and $schs (the schema); arguments $mode and $h.
# Exit status: 3 invalid document, 5 unknown harness.
# shellcheck disable=SC2016 # a jq program: the dollar signs are jq variables
A2A_JQ_PROG='
if ($cfgs | length) != 1 then ("not one JSON document" | halt_error(3)) else . end | $cfgs[0] as $cfg | $schs[0] as $sch |
def show($v): (if ($v | type) == "string" then "\u0027" + $v + "\u0027" else ($v | tojson) end) as $t | if ($t | length) <= 60 then $t else $t[0:57] + "..." end;
def numtext($n): if $n == ($n | floor) then ($n | floor | tostring) else ($n | tostring) end;
def kfind($x): ($sch.keys | map(select(.key == $x)) | first);
def bounds($k):
  if $k.type == "enum" then ($k.enum | join("|"))
  elif ($k.type == "int" or $k.type == "number") and $k.min != null and $k.max != null then "\(numtext($k.min))..\(numtext($k.max))"
  elif $k.type == "bool" then "true|false"
  elif $k.type == "list" then "list of strings" + (if $k.format == "cidr" then " (CIDR)" else "" end)
  else ($k.format // "text") end;
def v4($s): ($s | test("\\A(0|[1-9][0-9]{0,2})(\\.(0|[1-9][0-9]{0,2})){3}\\z")) and ($s | split(".") | map(tonumber) | all(. <= 255));
def v4mask($s): v4($s) and ((reduce ($s | split(".") | map(tonumber))[] as $o (0; . * 256 + $o)) as $n | ([range(0; 33)] | any(. as $k | $n == (4294967296 - pow(2; $k)) or $n == (pow(2; $k) - 1))));
def v6($x):
  ($x | split("::")) as $s
  | if ($s | length) > 2 or ($x | test("\\A[0-9A-Fa-f:.]+\\z") | not) then false
    else
      ($s | map(if . == "" then [] else split(":") end)) as $g
      | ($g | add) as $all
      | (if ($g[-1] | length) > 0 and ($all[-1] | contains(".")) then {h: $all[:-1], t: $all[-1]} else {h: $all, t: null} end) as $p
      | (($p.h | length) + (if $p.t == null then 0 else 2 end)) as $n
      | ($p.h | all(test("\\A[0-9A-Fa-f]{1,4}\\z"))) and ($p.t == null or v4($p.t))
        and (if ($s | length) == 1 then $n == 8 else $n <= 7 end)
    end;
def cidr_ok:
  split("/") as $p
  | ($p | length) <= 2 and (($p | length) == 1 or ($p[1] | length) > 0) and (
      if ($p[0] | contains(":")) then
        ($p[0] | split("%")) as $q
        | ($q | length) <= 2 and (($q | length) == 1 or ($q[1] | length) > 0) and v6($q[0])
          and (($p | length) == 1 or ($p[1] | test("\\A[0-9]+\\z") and (tonumber <= 128)))
      else
        v4($p[0]) and (($p | length) == 1 or ($p[1] | test("\\A[0-9]+\\z") and (tonumber <= 32)) or v4mask($p[1]))
      end);
def cv($k; $v):
  if $v == null then (if ($k.nullable // false) then null else "null is not allowed" end)
  elif $k.type == "bool" then (if ($v | type) == "boolean" then null else "expected true or false, got \(show($v))" end)
  elif $k.type == "int" or $k.type == "number" then
    if ($v | type) != "number" then "expected a number, got \(show($v))"
    elif $k.type == "int" and $v != ($v | floor) then "expected a whole number, got \(show($v))"
    elif ($k.min != null and $v < $k.min) or ($k.max != null and $v > $k.max) then "\(show($v)) is outside \(bounds($k))"
    else null end
  elif $k.type == "enum" then
    (if ($v | type) == "string" and ($k.enum | any(. == $v)) then null else "expected one of \($k.enum | join(", ")), got \(show($v))" end)
  elif $k.type == "list" then
    if ($v | type) != "array" or ($v | any(.[]; (type != "string") or (test("\\S") | not))) then "expected a list of non-empty strings"
    elif $k.format == "cidr" and ($v | any(.[]; cidr_ok | not)) then "expected IP addresses or CIDR ranges, got \(show(first($v[] | select(cidr_ok | not))))"
    else null end
  elif ($v | type) != "string" then "expected text, got \(show($v))"
  elif $k.format == "url" and ($v | test("\\Ahttps?://[A-Za-z0-9._~:/@%\\[\\]-]+\\z") | not) then "expected a plain http(s) URL, got \(show($v))"
  elif $k.format == "card" and ($v | test("\\A[a-z0-9][a-z0-9-]{0,31}@[a-z0-9][a-z0-9-]{0,31}\\z") | not) then "expected a card like claude-code@host, got \(show($v))"
  elif ($v | test("[\\x01-\\x1f\\x7f]")) or ($v | contains("\u0000")) or ($v | utf8bytelength) > 512 then "text has a control character or is longer than 512 bytes"
  else null end;
def sect_problems($s):
  if ($cfg | has($s) | not) then []
  elif ($cfg[$s] | type) != "object" then ["\($s): must be an object"]
  else [$cfg[$s] | to_entries[] | .key as $n | .value as $v | kfind("\($s).\($n)") as $k
      | if $k == null then "\($s).\($n): unknown key"
        else (cv($k; $v) | if . != null then "\($k.key): \(.)" else empty end) end]
  end;
def harn_problems:
  if ($cfg | has("harnesses") | not) then []
  elif ($cfg.harnesses | type) != "object" then ["harnesses: must be an object"]
  else [$cfg.harnesses | to_entries[] | .key as $hn | .value as $hb
      | if ($sch.harnesses | any(. == $hn) | not) then "harnesses.\($hn): unknown harness (allowed: \($sch.harnesses | join(", ")))"
        elif ($hb | type) != "object" then "harnesses.\($hn): must be an object"
        else ($hb | to_entries[] | .key as $n | .value as $v
          | kfind("harness.\($n)") as $hk
          | (if $hk != null then (if ($hk.harnesses | any(. == $hn)) then $hk else "NOT" end)
             else (kfind("client.\($n)") as $ck | if $ck != null and $ck.restart != "none" then $ck else null end) end) as $k
          | if $k == "NOT" then "harnesses.\($hn).\($n): not a key of this harness"
            elif $k == null then "harnesses.\($hn).\($n): unknown key"
            else (cv($k; $v) | if . != null then "harnesses.\($hn).\($n): \(.)" else empty end) end)
        end]
  end;
def secv($x): kfind($x) as $k | ($x | split(".")) as $p
  | if ($cfg[$p[0]] | type) == "object" and ($cfg[$p[0]] | has($p[1])) then $cfg[$p[0]][$p[1]] else $k.default end;
def hval($k; $hn): ((($cfg.harnesses // {})[$hn] // {}) | if has($k.key | split(".")[1]) then .[$k.key | split(".")[1]] else $k.default end);
def cons_problems:
  [($sch.constraints // [])[] | select(.rule == "le") | . as $r | kfind($r.a) as $ka | kfind($r.b) as $kb
    | if ($ka.key | startswith("harness.")) or ($kb.key | startswith("harness.")) then
        # a pair of per-harness keys is compared inside each harness that has both
        ($sch.harnesses[] | . as $hn | select(($ka.harnesses // []) | any(. == $hn)) | select(($kb.harnesses // []) | any(. == $hn))
          | hval($ka; $hn) as $va | hval($kb; $hn) as $vb
          | select($va != null and $vb != null and $va > $vb) | "harnesses.\($hn): \($r.message)")
      else
        (secv($r.a) as $va | secv($r.b) as $vb | select($va != null and $vb != null and $va > $vb) | $r.message)
      end];
def validate:
  if ($cfg | type) != "object" then ["the top level must be a JSON object"]
  else
    ([$cfg | keys_unsorted[] | select((. == "server" or . == "client" or . == "harnesses") | not)
        | "unknown section \(show(.)) (allowed: server, client, harnesses)"]
      + sect_problems("server") + sect_problems("client") + harn_problems) as $p
    | if ($p | length) == 0 then cons_problems else $p end
  end;
def hbody: (($cfg.harnesses // {})[$h] // {});
def effv($k):
  ($k.key | split(".")) as $p
  | {v: $k.default, s: "default"}
  | if $p[0] != "harness" and (($cfg[$p[0]] // {}) | has($p[1])) then {v: $cfg[$p[0]][$p[1]], s: "section"} else . end
  | if ($p[0] == "harness" or ($p[0] == "client" and $k.restart != "none")) and (hbody | has($p[1])) then {v: hbody[$p[1]], s: "harness"} else . end;
def vtext($k; $v): if $v == null then "" elif ($v | type) == "number" then (if $k.type == "int" then ($v | floor | tostring) else (($v + 0) | tostring) end) else ($v | tostring) end;
# the keys a hook reads: a reserved key (no consumer yet) is neither read nor assigned
def hook_keys: $sch.keys[] | select(.reserved == null) | select((.key | startswith("client.")) or ((.key | startswith("harness.")) and (.harnesses | any(. == $h))));
def lname($k): ($k.key | split(".")) as $p | ($p[1] | ascii_upcase) as $u
  | if $p[0] == "harness" and ($sch.keys | any(.key == "client." + $p[1])) then "H_" + $u else $u end;
validate as $problems
| if $mode == "validate" then $problems[]
  elif ($problems | length) > 0 then ("invalid" | halt_error(3))
  elif ($sch.harnesses | any(. == $h) | not) then ("harness" | halt_error(5))
  elif $mode == "effective" then (hook_keys as $k | effv($k) as $e | "\($k.key)\t\($e.s)\t\(vtext($k; $e.v))")
  else (hook_keys as $k | effv($k) as $e | "\(lname($k))\t\(vtext($k; $e.v))")
  end
'

a2a_config_path() {
  A2A_CONFIG_PATH=${A2A_CONFIG_FILE:-${XDG_CONFIG_HOME:-${HOME:-/nonexistent}/.config}/a2a-coord/config/config.json}
}

a2a_jq_config() {
  jq -rn --arg mode "$1" --arg h "$2" --slurpfile cfgs "$3" --slurpfile schs "$4" "$A2A_JQ_PROG"
}

# The constant texts of A2A_CFG_NOTE: one per reason, never a path or a value. a2a_cfg_fail <reason> sets A2A_CFG_NOTE and A2A_CFG_LOG and returns 1.
a2a_cfg_fail() {
  case $1 in
    jq)
      A2A_CFG_NOTE='jq is not installed (the hooks need it)'
      a2a_cf_fix='install jq'
      ;;
    missing)
      A2A_CFG_NOTE='config.json is missing'
      a2a_cf_fix='bin/a2a-config init'
      ;;
    unreadable)
      A2A_CFG_NOTE='config.json cannot be read'
      a2a_cf_fix='fix the file permissions (chmod 600), then run bin/a2a-doctor'
      ;;
    untrusted)
      A2A_CFG_NOTE='config.json is not trusted: not your own file, or group or other can write it'
      a2a_cf_fix='chmod 600 the file (it must be yours), then run bin/a2a-doctor'
      ;;
    schema)
      A2A_CFG_NOTE='the config schema file is missing (reinstall the plugin)'
      a2a_cf_fix='reinstall the plugin'
      ;;
    *)
      A2A_CFG_NOTE='config.json is invalid'
      a2a_cf_fix='bin/a2a-config validate'
      ;;
  esac
  # One line: the reason, the file (its path comes from the environment and the default, never from the file's
  # content) and the fix. The hook prints A2A_CFG_HOOK_LINE instead, never this.
  # shellcheck disable=SC2034 # read by the scripts that source this library
  A2A_CFG_LOG="$A2A_CFG_NOTE (file ${A2A_CONFIG_PATH:-unknown}); fix: $a2a_cf_fix (bin/a2a-doctor names the problem); hook skipped"
  unset a2a_cf_fix
  return 1
}

# The schema file: the plugin bin directory is the directory of the running script ($0), or the argument.
a2a_schema_path() {
  case $0 in
    */*) a2a_sp_dir=${0%/*} ;;
    *) a2a_sp_dir=. ;;
  esac
  a2a_sp_dir=${1:-$a2a_sp_dir}
  # shellcheck disable=SC2034 # read by the callers
  A2A_SCHEMA_PATH=$a2a_sp_dir/../servers/coordination/src/coordination/config_schema.json
  unset a2a_sp_dir
}

# One problem per line on stdout, return 1 when there is any (or the file is not JSON, jq or the schema is
# missing). The same checks as `a2a_load_config`, which refuses to load a file with any problem.
a2a_validate_config() {
  a2a_schema_path "${2:-}"
  if ! command -v jq > /dev/null 2>&1; then
    printf '%s\n' "jq is not installed"
    return 1
  fi
  if [ ! -r "$A2A_SCHEMA_PATH" ]; then
    printf '%s\n' "the config schema file is missing"
    return 1
  fi
  a2a_vc_out=$(a2a_jq_config validate "" "$1" "$A2A_SCHEMA_PATH" 2> /dev/null)
  a2a_vc_rc=$?
  if [ "$a2a_vc_rc" != 0 ]; then
    printf '%s\n' "not valid JSON"
    unset a2a_vc_out a2a_vc_rc
    return 1
  fi
  if [ -n "$a2a_vc_out" ]; then
    printf '%s\n' "$a2a_vc_out"
    unset a2a_vc_out a2a_vc_rc
    return 1
  fi
  unset a2a_vc_out a2a_vc_rc
  return 0
}

a2a_load_config() {
  A2A_CFG_NOTE=
  A2A_CFG_LOG=
  a2a_cfg_h=${1:-}
  a2a_config_path
  a2a_schema_path "${2:-}"
  a2a_cfg_schema=$A2A_SCHEMA_PATH
  a2a_cfg_find=$A2A_CONFIG_PATH
  case $a2a_cfg_find in -*) a2a_cfg_find="./$a2a_cfg_find" ;; esac
  a2a_cfg_out=
  # -O: a file the user does not own is not trusted (another local user could point the hooks at
  # their own listener and collect the bearer key).
  # shellcheck disable=SC3067 # -O is not in POSIX, but dash, bash and busybox all have it
  if ! command -v jq > /dev/null 2>&1; then
    a2a_cfg_fail jq
  elif [ ! -e "$A2A_CONFIG_PATH" ]; then
    a2a_cfg_fail missing
  elif [ ! -f "$A2A_CONFIG_PATH" ] || [ ! -r "$A2A_CONFIG_PATH" ]; then
    a2a_cfg_fail unreadable
  elif [ ! -O "$A2A_CONFIG_PATH" ] ||
    [ -z "$(find -L "$a2a_cfg_find" -maxdepth 0 ! -perm -020 ! -perm -002 -print 2> /dev/null)" ]; then
    a2a_cfg_fail untrusted
  elif [ ! -r "$a2a_cfg_schema" ]; then
    a2a_cfg_fail schema
  else
    a2a_cfg_out=$(a2a_jq_config load "$a2a_cfg_h" "$A2A_CONFIG_PATH" "$a2a_cfg_schema" 2> /dev/null)
    case $? in
      0) a2a_cfg_rc=0 ;;
      *) a2a_cfg_fail invalid ;;
    esac
  fi
  if [ -n "$A2A_CFG_NOTE" ]; then
    unset a2a_cfg_h a2a_cfg_schema a2a_cfg_find a2a_cfg_out a2a_cfg_rc
    return 1
  fi
  a2a_cfg_tab=$(printf '\t')
  # One explicit branch per name: no `eval`, no indirect expansion. A name with no branch is dropped
  # (tests/test_hooks_config_lib.py fails when a client.* or harness.* key of the schema has none).
  while IFS="$a2a_cfg_tab" read -r a2a_cfg_name a2a_cfg_val; do
    case $a2a_cfg_name in
      SERVER_URL) A2A_C_SERVER_URL=$a2a_cfg_val ;;
      LISTEN_ROUND_S) A2A_C_LISTEN_ROUND_S=$a2a_cfg_val ;;
      LISTEN_POLL_S) A2A_C_LISTEN_POLL_S=$a2a_cfg_val ;;
      LISTEN_BACKOFF_MAX_S) A2A_C_LISTEN_BACKOFF_MAX_S=$a2a_cfg_val ;;
      LISTEN_BACKOFF_RESET_S) A2A_C_LISTEN_BACKOFF_RESET_S=$a2a_cfg_val ;;
      LISTEN_RETRY_410_S) A2A_C_LISTEN_RETRY_410_S=$a2a_cfg_val ;;
      LISTEN_CONNECT_TIMEOUT_S) A2A_C_LISTEN_CONNECT_TIMEOUT_S=$a2a_cfg_val ;;
      LISTEN_ROUND_GRACE_S) A2A_C_LISTEN_ROUND_GRACE_S=$a2a_cfg_val ;;
      PENDING_CONNECT_TIMEOUT_S) A2A_C_PENDING_CONNECT_TIMEOUT_S=$a2a_cfg_val ;;
      PENDING_MAX_TIME_S) A2A_C_PENDING_MAX_TIME_S=$a2a_cfg_val ;;
      REGISTER_CONNECT_TIMEOUT_S) A2A_C_REGISTER_CONNECT_TIMEOUT_S=$a2a_cfg_val ;;
      REGISTER_MAX_TIME_S) A2A_C_REGISTER_MAX_TIME_S=$a2a_cfg_val ;;
      END_CONNECT_TIMEOUT_S) A2A_C_END_CONNECT_TIMEOUT_S=$a2a_cfg_val ;;
      END_MAX_TIME_S) A2A_C_END_MAX_TIME_S=$a2a_cfg_val ;;
      CLI_CONNECT_TIMEOUT_S) A2A_C_CLI_CONNECT_TIMEOUT_S=$a2a_cfg_val ;;
      CLI_REPLY_TIMEOUT_S) A2A_C_CLI_REPLY_TIMEOUT_S=$a2a_cfg_val ;;
      A2A_ROUTE) A2A_C_A2A_ROUTE=$a2a_cfg_val ;;
      PICKER_MAX_CANDIDATES) A2A_C_PICKER_MAX_CANDIDATES=$a2a_cfg_val ;;
      PICKER_PREVIEW_CHARS) A2A_C_PICKER_PREVIEW_CHARS=$a2a_cfg_val ;;
      HOOK_CONNECT_TIMEOUT_S) A2A_C_HOOK_CONNECT_TIMEOUT_S=$a2a_cfg_val ;;
      HOOK_MAX_TIME_S) A2A_C_HOOK_MAX_TIME_S=$a2a_cfg_val ;;
      CARD) A2A_C_CARD=$a2a_cfg_val ;;
      KEY_FILE) A2A_C_KEY_FILE=$a2a_cfg_val ;;
      LISTEN_MAX_S) A2A_C_LISTEN_MAX_S=$a2a_cfg_val ;;
      LISTEN_SAFETY_CAP_S) A2A_C_LISTEN_SAFETY_CAP_S=$a2a_cfg_val ;;
      SESSION_CONNECT_TIMEOUT_S) A2A_C_SESSION_CONNECT_TIMEOUT_S=$a2a_cfg_val ;;
      H_PENDING_CONNECT_TIMEOUT_S) A2A_C_H_PENDING_CONNECT_TIMEOUT_S=$a2a_cfg_val ;;
      MAX_TIME_S) A2A_C_MAX_TIME_S=$a2a_cfg_val ;;
    esac
  done << A2ACFGEOF
$a2a_cfg_out
A2ACFGEOF
  unset a2a_cfg_h a2a_cfg_schema a2a_cfg_find a2a_cfg_out a2a_cfg_rc a2a_cfg_tab a2a_cfg_name a2a_cfg_val
  return 0
}

# a2a_hook_log <hook> <text>: one line (UTC time, pid, hook name, text) appended to hooks.log in the
# state directory, for the hooks that have no log of their own. The directory must pass a2a_state_dir
# (a real directory of the user, mode 0700); the file is made 0600 and capped at 256 KiB. Silent, always
# returns 0. The text is a constant of the caller or A2A_CFG_LOG: never a value of the file, a key or any hook
# input.
a2a_hook_log() {
  a2a_hl_dir=${A2A_STATE_DIR:-${XDG_STATE_HOME:-${HOME:-/nonexistent}/.local/state}/a2a-coord}
  if a2a_state_dir "$a2a_hl_dir"; then
    a2a_hl_file=$a2a_hl_dir/hooks.log
    if [ -f "$a2a_hl_file" ] && [ "$(wc -c < "$a2a_hl_file" 2> /dev/null || echo 0)" -gt 262144 ]; then
      (umask 077 && : > "$a2a_hl_file") 2> /dev/null
    fi
    (umask 077 && printf '%s pid=%s hook=%s %s\n' "$(date -u +%Y-%m-%dT%H:%M:%SZ)" "$$" "$1" "$2" >> "$a2a_hl_file") 2> /dev/null
  fi
  unset a2a_hl_dir a2a_hl_file
  return 0
}

# The server URL rule (S3-SEC m3), one place for every hook script and the doctor:
#
#   a2a_url_check <url>     the URL as the caller holds it, trailing slash already dropped
#
# Returns 0 when the bearer key may be sent to it, 1 when it is not a plain http(s) URL (the old
# rule: `http://` or `https://` followed by something, and only the characters A-Za-z0-9._~:/@%-, so a
# value can never turn into a curl option), 2 when it is `http://` to a host that is not loopback.
# Plain http is for the documented dev case only: the authority must be exactly 127.0.0.1, localhost
# or [::1], with an optional :port of 1 to 5 digits. Any other host (a name, an address, a
# userinfo@host that merely starts with one of these) must be https://. `[::1]` is the one place the
# brackets are accepted, in either scheme; a bracket anywhere else is a bad shape. The function
# prints nothing, starts no process and leaves no variable behind.
a2a_url_check() {
  case $1 in
    http://?*) a2a_uc_http=1 ;;
    https://?*) a2a_uc_http=0 ;;
    *) return 1 ;;
  esac
  a2a_uc_rest=${1#*://}
  a2a_uc_auth=${a2a_uc_rest%%/*}
  # host and port of the authority; the one colon-bearing host is the exact literal [::1]
  a2a_uc_port=
  a2a_uc_hasport=0
  case $a2a_uc_auth in
    '[::1]')
      a2a_uc_host=$a2a_uc_auth
      ;;
    '[::1]:'*)
      a2a_uc_host='[::1]'
      a2a_uc_port=${a2a_uc_auth#'[::1]:'}
      a2a_uc_hasport=1
      ;;
    *:*)
      a2a_uc_host=${a2a_uc_auth%%:*}
      a2a_uc_port=${a2a_uc_auth#*:}
      a2a_uc_hasport=1
      ;;
    *) a2a_uc_host=$a2a_uc_auth ;;
  esac
  # the character rule, with the exact literal [::1] stood in for by a plain word
  a2a_uc_chk="$a2a_uc_rest"
  case $a2a_uc_auth in
    '[::1]' | '[::1]:'*) a2a_uc_chk="ip6loop${a2a_uc_rest#'[::1]'}" ;;
  esac
  a2a_uc_rc=0
  case $a2a_uc_chk in
    *[!A-Za-z0-9._~:/@%-]*) a2a_uc_rc=1 ;;
  esac
  a2a_uc_loop=0
  case $a2a_uc_host in
    127.0.0.1 | localhost | '[::1]') a2a_uc_loop=1 ;;
  esac
  if [ "$a2a_uc_rc" = 0 ] && [ "$a2a_uc_loop" = 1 ] && [ "$a2a_uc_hasport" = 1 ]; then
    # a loopback host with a colon needs a real port: 1 to 5 digits
    case $a2a_uc_port in
      '' | *[!0-9]*) a2a_uc_rc=1 ;;
      *) [ "${#a2a_uc_port}" -le 5 ] || a2a_uc_rc=1 ;;
    esac
  fi
  if [ "$a2a_uc_rc" = 0 ] && [ "$a2a_uc_http" = 1 ] && [ "$a2a_uc_loop" = 0 ]; then a2a_uc_rc=2; fi
  set -- "$a2a_uc_rc"
  unset a2a_uc_http a2a_uc_rest a2a_uc_auth a2a_uc_port a2a_uc_hasport a2a_uc_host a2a_uc_chk a2a_uc_rc a2a_uc_loop
  return "$1"
}

# The state directory rule (S3-SEC m4), for the scripts that keep markers and temp files in it:
#
#   a2a_state_dir <dir>
#
# Makes <dir> (created with umask 077, so a new one is 0700) and returns 0 only when it is a real
# directory, not a symlink, owned by this user, and mode exactly 0700. An own directory that is looser
# (one the user made by hand, 0755 or 0775) is tightened with chmod 700 and checked again; a symlink,
# a directory of another user or one that cannot be made 0700 returns 1 and nothing is written there.
# The temp files of a run are never named here: a caller makes its own with `mktemp -d` inside it.
# Prints nothing, leaves no variable behind.
a2a_state_dir() {
  [ -n "$1" ] || return 1
  a2a_sd_dir=$1
  while [ "$a2a_sd_dir" != "/" ] && [ "${a2a_sd_dir%/}" != "$a2a_sd_dir" ]; do
    a2a_sd_dir=${a2a_sd_dir%/}
  done
  a2a_sd_find=$a2a_sd_dir
  case $a2a_sd_find in -*) a2a_sd_find="./$a2a_sd_find" ;; esac
  a2a_sd_rc=1
  # shellcheck disable=SC3067 # -O is not in POSIX, but dash, bash and busybox all have it
  if [ ! -L "$a2a_sd_dir" ] &&
    (umask 077 && mkdir -p -- "$a2a_sd_dir") 2>/dev/null &&
    [ ! -L "$a2a_sd_dir" ] && [ -d "$a2a_sd_dir" ] && [ -w "$a2a_sd_dir" ] && [ -O "$a2a_sd_dir" ]; then
    if [ -n "$(find "$a2a_sd_find" -maxdepth 0 -type d -perm 0700 -print 2>/dev/null)" ]; then
      a2a_sd_rc=0
    elif chmod 700 -- "$a2a_sd_dir" 2>/dev/null &&
      [ -n "$(find "$a2a_sd_find" -maxdepth 0 -type d -perm 0700 -print 2>/dev/null)" ]; then
      a2a_sd_rc=0
    fi
  fi
  set -- "$a2a_sd_rc"
  unset a2a_sd_dir a2a_sd_find a2a_sd_rc
  return "$1"
}

# The antigravity key (S3-SEC d2), one reader for the three agy scripts:
#
#   a2a_agy_key <file>
#
# Sets A2A_AGY_KEY (not exported) to the key in <file>, or to the empty string, and returns 0 when
# there is one. The file is read up to 64 KiB. Two shapes:
#   - a bare key file (keys/antigravity.key, or any harnesses.antigravity.key_file that does not start with `{`):
#     the first a2ak_ token in it, as before;
#   - the user's mcp_config.json (the text starts with `{`): ONLY the a2ak_ token inside the
#     Authorization header of the `a2a-coord` server entry, `mcpServers` > `a2a-coord` > `headers` >
#     `Authorization`. Another server's token, however early in the file, is never taken; a file with
#     no such entry gives no key; an entry listed twice with different tokens is ambiguous and gives
#     no key. The JSON is walked by a small awk program (string-aware, so a brace or a quote inside a
#     value does not confuse it); a file that does not parse to that path gives no key.
# Needs awk for the JSON shape (POSIX; a missing awk gives no key, silently, like a missing file).
a2a_agy_key() {
  unset A2A_AGY_KEY a2a_ak_txt a2a_ak_vals a2a_ak_toks a2a_ak_line a2a_ak_tok
  A2A_AGY_KEY=
  [ -f "$1" ] && [ -r "$1" ] || return 1
  a2a_ak_txt=$(head -c 65536 "$1" 2>/dev/null | tr '\n\r\t' '   ')
  a2a_ak_bom=$(printf '\357\273\277')
  a2a_ak_txt=${a2a_ak_txt#"$a2a_ak_bom"}
  a2a_ak_lead=${a2a_ak_txt%%[! ]*}
  a2a_ak_trim=${a2a_ak_txt#"$a2a_ak_lead"}
  case $a2a_ak_trim in
    "$a2a_ak_bom"*)
      a2a_ak_trim=${a2a_ak_trim#"$a2a_ak_bom"}
      a2a_ak_lead=${a2a_ak_trim%%[! ]*}
      a2a_ak_trim=${a2a_ak_trim#"$a2a_ak_lead"}
      ;;
  esac
  case $a2a_ak_trim in
    '{'*)
      a2a_ak_vals=$(printf '%s\n' "$a2a_ak_txt" | awk '
        # Walk the JSON text character by character and print every string value found at
        # mcpServers.a2a-coord.headers.Authorization (one line each, no duplicates).
        { s = s $0 " " }
        END {
          n = length(s); depth = 0; pend = ""; i = 1; nv = 0; bad = 0
          while (i <= n) {
            c = substr(s, i, 1)
            if (c == "\"") {
              j = i + 1; str = ""
              while (j <= n) {
                d = substr(s, j, 1)
                if (d == "\\") { str = str substr(s, j, 2); j += 2; continue }
                if (d == "\"") break
                str = str d; j++
              }
              if (j > n) bad = 1
              k = j + 1
              while (k <= n && substr(s, k, 1) == " ") k++
              if (substr(s, k, 1) == ":") { pend = str }
              else {
                if (depth == 4 && pend == "Authorization" && key[1] == "" && key[2] == "mcpServers" && key[3] == "a2a-coord" && key[4] == "headers" && !(str in seen)) { seen[str] = 1; vals[nv++] = str }
                pend = ""
              }
              i = j + 1; continue
            }
            if (c == "{" || c == "[") { depth++; key[depth] = pend; pend = "" }
            else if (c == "}" || c == "]") { delete key[depth]; depth--; pend = ""; if (depth < 0) bad = 1 }
            else if (c == ",") { pend = "" }
            i++
          }
          # a text that does not close every object, or closes one too many, is not trusted
          if (depth == 0 && !bad) for (q = 0; q < nv; q++) print vals[q]
        }' 2>/dev/null)
      a2a_ak_toks=
      a2a_ak_n=0
      while IFS= read -r a2a_ak_line; do
        a2a_ak_tok=$(printf '%s' "$a2a_ak_line" | grep -o 'a2ak_[A-Za-z0-9_-]*' | head -n 1)
        [ -n "$a2a_ak_tok" ] || continue
        case " $a2a_ak_toks " in
          *" $a2a_ak_tok "*) ;;
          *)
            a2a_ak_toks="$a2a_ak_toks $a2a_ak_tok"
            a2a_ak_n=$((a2a_ak_n + 1))
            ;;
        esac
      done <<AWKEOF
$a2a_ak_vals
AWKEOF
      if [ "$a2a_ak_n" = 1 ]; then A2A_AGY_KEY=${a2a_ak_toks# }; fi
      ;;
    *)
      A2A_AGY_KEY=$(printf '%s' "$a2a_ak_txt" | grep -o 'a2ak_[A-Za-z0-9_-]*' | head -n 1)
      ;;
  esac
  unset a2a_ak_txt a2a_ak_bom a2a_ak_lead a2a_ak_trim a2a_ak_vals a2a_ak_toks a2a_ak_n a2a_ak_line a2a_ak_tok
  [ -n "$A2A_AGY_KEY" ]
}

# Per-harness key table and resolver helper (Z22, docs/specs/harness-keys.md):
# | Harness id   | Card prefix      | Canonical key file                   | Config key                       | One-release fallback source              |
# | claude-code  | claude-code@     | $CFGDIR/keys/claude-code.key         | harnesses.claude-code.key_file   | $CFGDIR/api-key                          |
# | antigravity  | antigravity@     | $CFGDIR/keys/antigravity.key         | harnesses.antigravity.key_file   | ~/.gemini/config/mcp_config.json         |
#
#   a2a_harness_table
# Prints one pipe-delimited row per harness:
#   harness_id|card_prefix|canonical_rel|config_key|fallback_spec
a2a_harness_table() {
  printf '%s\n' \
    'claude-code|claude-code@|keys/claude-code.key|harnesses.claude-code.key_file|cfg:api-key' \
    'antigravity|antigravity@|keys/antigravity.key|harnesses.antigravity.key_file|home:.gemini/config/mcp_config.json'
}
#
#   a2a_resolve_keyfile <harness_id>
# Sets A2A_RESOLVED_KEYFILE to the resolved key file path: harnesses.<harness>.key_file of config.json
# (A2A_C_KEY_FILE, set by a2a_load_config <harness>) when it is not null, else the canonical file, else
# the one-release fallback, else the canonical path. No eval, no backticks, no extra subshell.
# shellcheck disable=SC2034 # A2A_RESOLVED_KEYFILE is set for the caller that sources this library
a2a_resolve_keyfile() {
  a2a_rk_harness=$1
  [ -n "$a2a_rk_harness" ] || return 1

  a2a_rk_cfgdir=${XDG_CONFIG_HOME:-${HOME:-/nonexistent}/.config}/a2a-coord
  A2A_RESOLVED_KEYFILE=""
  # a leading ~/ of the configured path is the home directory (no other expansion happens)
  a2a_rk_conf=${A2A_C_KEY_FILE:-}
  case $a2a_rk_conf in
    \~/*) a2a_rk_conf=${HOME:-/nonexistent}/${a2a_rk_conf#\~/} ;;
  esac

  case $a2a_rk_harness in
    claude-code)
      if [ -n "$a2a_rk_conf" ]; then
        A2A_RESOLVED_KEYFILE="$a2a_rk_conf"
      elif [ -r "$a2a_rk_cfgdir/keys/claude-code.key" ]; then
        A2A_RESOLVED_KEYFILE="$a2a_rk_cfgdir/keys/claude-code.key"
      elif [ -r "$a2a_rk_cfgdir/api-key" ]; then
        A2A_RESOLVED_KEYFILE="$a2a_rk_cfgdir/api-key"
      else
        A2A_RESOLVED_KEYFILE="$a2a_rk_cfgdir/keys/claude-code.key"
      fi
      ;;
    antigravity)
      if [ -n "$a2a_rk_conf" ]; then
        A2A_RESOLVED_KEYFILE="$a2a_rk_conf"
      elif [ -r "$a2a_rk_cfgdir/keys/antigravity.key" ]; then
        A2A_RESOLVED_KEYFILE="$a2a_rk_cfgdir/keys/antigravity.key"
      elif [ -r "${HOME:-/nonexistent}/.gemini/config/mcp_config.json" ]; then
        A2A_RESOLVED_KEYFILE="${HOME:-/nonexistent}/.gemini/config/mcp_config.json"
      else
        A2A_RESOLVED_KEYFILE="$a2a_rk_cfgdir/keys/antigravity.key"
      fi
      ;;
    *)
      unset a2a_rk_harness a2a_rk_cfgdir a2a_rk_conf
      return 1
      ;;
  esac

  unset a2a_rk_harness a2a_rk_cfgdir a2a_rk_conf
  return 0
}
