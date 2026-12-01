# shellcheck shell=sh
# a2a-lib.sh: the settings reader of the coordination plugin's hook scripts (decision Z21 item 5;
# docs/specs/claude-hooks.md and agy-hooks.md). POSIX sh, sourced (`.`), never run. No shebang.
#
#   . "${0%/*}/a2a-lib.sh" && a2a_load_config
#
# The settings file is plain `KEY=value` lines, by default
# ${XDG_CONFIG_HOME:-$HOME/.config}/a2a-coord/settings (A2A_SETTINGS_FILE names another one). It is read
# line by line with `read -r` and is never sourced, evaluated or expanded: a value is only ever
# assigned, so `$(cmd)`, a backtick and `$VAR` in it stay the characters they are.
#
# Rules
#   - Only these names are taken, any other line is ignored: A2A_SERVER_URL A2A_CARD A2A_AGY_CARD
#     A2A_KEY_FILE A2A_AGY_KEY_FILE A2A_LISTEN_BACKGROUND (decision Z24: the lib only carries the
#     value; the Claude scripts act on it only when it is exactly 1).
#   - A blank line, a `#` comment, a line without `=`, an empty value and a CR at the end of a line
#     (a file saved with CRLF) are ignored or dropped. Nothing else is trimmed: a name must start in
#     column 1 and sit right before the `=`.
#   - One optional pair of matching single or double quotes around the value is removed, nothing else
#     (no escapes, no `$`, no backtick).
#   - A value with a control character, or longer than 512 bytes, is dropped: the name stays unset.
#   - An environment variable that is already set and not empty wins over the file.
#   - A missing or unreadable file is ignored, silently.
#   - A file that cannot be trusted is ignored too (S3-SEC m3): one that the user does not own, one
#     whose mode has a group or other write bit, and a symlink whose TARGET is either (`test -O` and
#     `find -L` look through the link). A permission slip on this file would otherwise let another
#     account change A2A_SERVER_URL and collect the bearer key. The function then sets the constant
#     A2A_CFG_NOTE (never a path or a value) for a script that has a log to write it to; the other
#     scripts stay silent. The mode check is a positive one (`find ... -print` must name the file), so
#     a missing or failing `find` means "not trusted", never "trusted".
#
# The function prints nothing, changes no shell option, leaves no variable behind except the names
# above and A2A_CFG_NOTE (its own are prefixed `a2a_cfg_` and unset at the end), and returns 0 whatever
# happens. The names are set, not exported. A file that exists is checked with one `find`; with no
# file the function starts no process.

a2a_load_config() {
  a2a_cfg_file=${A2A_SETTINGS_FILE:-${XDG_CONFIG_HOME:-${HOME:-/nonexistent}/.config}/a2a-coord/settings}
  A2A_CFG_NOTE=
  a2a_cfg_ok=0
  a2a_cfg_find=$a2a_cfg_file
  case $a2a_cfg_find in -*) a2a_cfg_find="./$a2a_cfg_find" ;; esac
  # -O: a file the user does not own is not trusted (another local user could point the hooks at
  # their own listener and collect the bearer key).
  # shellcheck disable=SC3067 # -O is not in POSIX, but dash, bash and busybox all have it
  if [ -f "$a2a_cfg_file" ] && [ -r "$a2a_cfg_file" ]; then
    # shellcheck disable=SC3067
    if [ -O "$a2a_cfg_file" ] &&
      [ -n "$(find -L "$a2a_cfg_find" -maxdepth 0 ! -perm -020 ! -perm -002 -print 2>/dev/null)" ]; then
      a2a_cfg_ok=1
    else
      # shellcheck disable=SC2034 # read by the scripts that source this library
      A2A_CFG_NOTE="settings file ignored: group or other can write it, or it is not the user's own file"
    fi
  fi
  if [ "$a2a_cfg_ok" = 1 ]; then
    a2a_cfg_cr=$(printf '\r')
    # The redirection comes after `2>/dev/null` so that a failed open prints nothing either.
    while IFS= read -r a2a_cfg_line || [ -n "$a2a_cfg_line" ]; do
      a2a_cfg_line=${a2a_cfg_line%"$a2a_cfg_cr"}
      case $a2a_cfg_line in
        '#'*) continue ;;
        *=*) a2a_cfg_name=${a2a_cfg_line%%=*} ;;
        *) continue ;; # blank, or no equals sign
      esac
      case $a2a_cfg_name in
        A2A_SERVER_URL | A2A_CARD | A2A_AGY_CARD | A2A_KEY_FILE | A2A_AGY_KEY_FILE | A2A_LISTEN_BACKGROUND) ;;
        *) continue ;;
      esac
      a2a_cfg_val=${a2a_cfg_line#*=}
      case $a2a_cfg_val in
        # one matching pair of quotes (at least the two quote characters): remove it
        \"*\" | \'*\')
          a2a_cfg_val=${a2a_cfg_val#?}
          a2a_cfg_val=${a2a_cfg_val%?}
          ;;
      esac
      [ -n "$a2a_cfg_val" ] || continue
      [ "${#a2a_cfg_val}" -le 512 ] || continue
      case $a2a_cfg_val in
        *[[:cntrl:]]*) continue ;;
      esac
      # One explicit branch per name: no `eval`, no indirect expansion, and an environment variable
      # that is set and not empty is left alone.
      case $a2a_cfg_name in
        A2A_SERVER_URL) [ -n "${A2A_SERVER_URL:-}" ] || A2A_SERVER_URL=$a2a_cfg_val ;;
        A2A_CARD) [ -n "${A2A_CARD:-}" ] || A2A_CARD=$a2a_cfg_val ;;
        A2A_AGY_CARD) [ -n "${A2A_AGY_CARD:-}" ] || A2A_AGY_CARD=$a2a_cfg_val ;;
        A2A_KEY_FILE) [ -n "${A2A_KEY_FILE:-}" ] || A2A_KEY_FILE=$a2a_cfg_val ;;
        A2A_AGY_KEY_FILE) [ -n "${A2A_AGY_KEY_FILE:-}" ] || A2A_AGY_KEY_FILE=$a2a_cfg_val ;;
        A2A_LISTEN_BACKGROUND) [ -n "${A2A_LISTEN_BACKGROUND:-}" ] || A2A_LISTEN_BACKGROUND=$a2a_cfg_val ;;
      esac
    done 2>/dev/null < "$a2a_cfg_file"
  fi
  unset a2a_cfg_file a2a_cfg_find a2a_cfg_ok a2a_cfg_cr a2a_cfg_line a2a_cfg_name a2a_cfg_val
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
#   - a bare key file (keys/antigravity.key, or any A2A_AGY_KEY_FILE that does not start with `{`):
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
# | Harness id   | Card prefix      | Canonical key file                   | Settings override | One-release fallback source              |
# | claude-code  | claude-code@     | $CFGDIR/keys/claude-code.key         | A2A_KEY_FILE      | $CFGDIR/api-key                          |
# | antigravity  | antigravity@     | $CFGDIR/keys/antigravity.key         | A2A_AGY_KEY_FILE  | ~/.gemini/config/mcp_config.json         |
#
#   a2a_harness_table
# Prints one pipe-delimited row per harness:
#   harness_id|card_prefix|canonical_rel|override_var|fallback_spec
a2a_harness_table() {
  printf '%s\n' \
    'claude-code|claude-code@|keys/claude-code.key|A2A_KEY_FILE|cfg:api-key' \
    'antigravity|antigravity@|keys/antigravity.key|A2A_AGY_KEY_FILE|home:.gemini/config/mcp_config.json'
}
#
#   a2a_resolve_keyfile <harness_id>
# Sets A2A_RESOLVED_KEYFILE to the resolved key file path with canonical-wins precedence,
# override support, and one-release fallback.
# No eval, no backticks, no extra subshell.
# shellcheck disable=SC2034 # A2A_RESOLVED_KEYFILE is set for the caller that sources this library
a2a_resolve_keyfile() {
  a2a_rk_harness=$1
  [ -n "$a2a_rk_harness" ] || return 1

  a2a_rk_cfgdir=${XDG_CONFIG_HOME:-${HOME:-/nonexistent}/.config}/a2a-coord
  A2A_RESOLVED_KEYFILE=""

  case $a2a_rk_harness in
    claude-code)
      if [ -n "${A2A_KEY_FILE:-}" ]; then
        A2A_RESOLVED_KEYFILE="${A2A_KEY_FILE}"
      elif [ -r "$a2a_rk_cfgdir/keys/claude-code.key" ]; then
        A2A_RESOLVED_KEYFILE="$a2a_rk_cfgdir/keys/claude-code.key"
      elif [ -r "$a2a_rk_cfgdir/api-key" ]; then
        A2A_RESOLVED_KEYFILE="$a2a_rk_cfgdir/api-key"
      else
        A2A_RESOLVED_KEYFILE="$a2a_rk_cfgdir/keys/claude-code.key"
      fi
      ;;
    antigravity)
      if [ -n "${A2A_AGY_KEY_FILE:-}" ]; then
        A2A_RESOLVED_KEYFILE="${A2A_AGY_KEY_FILE}"
      elif [ -r "$a2a_rk_cfgdir/keys/antigravity.key" ]; then
        A2A_RESOLVED_KEYFILE="$a2a_rk_cfgdir/keys/antigravity.key"
      elif [ -r "${HOME:-/nonexistent}/.gemini/config/mcp_config.json" ]; then
        A2A_RESOLVED_KEYFILE="${HOME:-/nonexistent}/.gemini/config/mcp_config.json"
      else
        A2A_RESOLVED_KEYFILE="$a2a_rk_cfgdir/keys/antigravity.key"
      fi
      ;;
    *)
      unset a2a_rk_harness a2a_rk_cfgdir
      return 1
      ;;
  esac

  unset a2a_rk_harness a2a_rk_cfgdir
  return 0
}
