"""WS-C: `bin/a2a-lib.sh`, the config.json reader every hook script sources (docs/specs/config.md).

`a2a_load_config <harness> [<bin dir>]` reads ONE JSON file (`${A2A_CONFIG_FILE:-${XDG_CONFIG_HOME:-$HOME/.config}/
a2a-coord/config/config.json}`) with `jq`, validates the whole document against the schema
(`src/coordination/config_schema.json`) and assigns every key the hooks read to `A2A_C_<NAME>`. These tests run it
under dash and check, for each rule, what the shell ends up holding:

- every key has its schema default when the file does not set it, the file's value wins over the default, and a
  harness value wins over the `client` value (precedence harness > client > default);
- the environment is not a source: an old tunable (A2A_SERVER_URL, A2A_CARD, A2A_AGY_KEY_FILE, A2A_LISTEN_MAX_S,
  the settings file ...) is ignored, an `A2A_C_*` variable of the caller never changes a value the file sets, and the two env-override
  keys of the schema (A2A_LOG_LEVEL, A2A_ROUTE) change nothing a hook reads;
- type, bounds, unknown keys and sections, the cross-key constraint and bad JSON refuse the WHOLE file: nothing is
  assigned, nothing is clamped, the note and the log line are constants that never carry a value;
- a missing, unreadable, directory-valued or untrusted file, and a missing `jq`, are refused with their own note;
- a value is only ever text: `$(...)`, backticks, `;cmd` and globs in a value run and expand nothing; the limits of
  a text value (512 bytes, no control character) hold;
- no output ever, no external command but `jq` and `find`, no variable left behind;
- end to end: a hook script picks its server URL, key file and card from the file, and stops when the file is bad.

No Docker and no agy. The library is outside `src/` and `tests/`, which the image build runs alone, so every test
skips when it is absent. Cases that were about the old `KEY=value` settings file and have no subject now are listed
in the report of the work stream (quotes, CRLF, first-occurrence-wins, empty-value-ignored, last line without a
newline, a binary file read as settings): a JSON document has no such rules, and the corpus of
`tests/test_hook_config_agreement.py` covers its own.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import agy_hook_helpers as agy
import hook_helpers as hh
import pytest

from coordination import configfile

pytestmark = pytest.mark.hooks
from conftest import PLUGIN_DIR
from hook_config import (
    CONSTANT_LINE,
    config_env,
    default_config_path,
    write_config,
    write_raw,
)
from hook_helpers import hook_env, stub  # noqa: F401  (fixtures)

BIN = PLUGIN_DIR / "bin"
LIB = BIN / "a2a-lib.sh"
SCHEMA = PLUGIN_DIR / "servers" / "coordination" / "src" / "coordination" / "config_schema.json"
DASH = shutil.which("dash") or "dash"

NOTE_INVALID = "config.json is invalid"
NOTE_MISSING = "config.json is missing"
NOTE_UNREADABLE = "config.json cannot be read"
NOTE_UNTRUSTED = "config.json is not trusted: not your own file, or group or other can write it"
NOTE_JQ = "jq is not installed (the hooks need it)"

# The names the lib assigns, in the order of its `case` (docs/specs/config.md; the drift guard is
# tests/test_hooks_config_lib.py). A2A_C_H_* is a harness key that has the name of a client key.
NAMES = [
    *("SERVER_URL", "LISTEN_ROUND_S", "LISTEN_POLL_S", "LISTEN_BACKOFF_MAX_S", "LISTEN_BACKOFF_RESET_S", "LISTEN_RETRY_410_S"),
    *("LISTEN_CONNECT_TIMEOUT_S", "LISTEN_ROUND_GRACE_S", "PENDING_CONNECT_TIMEOUT_S", "PENDING_MAX_TIME_S"),
    *("REGISTER_CONNECT_TIMEOUT_S", "REGISTER_MAX_TIME_S", "END_CONNECT_TIMEOUT_S", "END_MAX_TIME_S", "CLI_CONNECT_TIMEOUT_S"),
    *("CLI_REPLY_TIMEOUT_S", "A2A_ROUTE", "PICKER_MAX_CANDIDATES", "PICKER_PREVIEW_CHARS", "HOOK_CONNECT_TIMEOUT_S"),
    *("HOOK_MAX_TIME_S", "CARD", "KEY_FILE", "LISTEN_MAX_S", "LISTEN_SAFETY_CAP_S"),
    *("SESSION_CONNECT_TIMEOUT_S", "H_PENDING_CONNECT_TIMEOUT_S", "MAX_TIME_S"),
]

# The driver: source the lib, call the function, print the status, the note, the log line and one line per name.
# `eval` is here, in the test, over a fixed list of names; the lib has none.
DRIVER = r"""
. "$1"
a2a_load_config "$3" "$2"
echo "rc=$?"
echo "note=<$A2A_CFG_NOTE>"
echo "log=<$A2A_CFG_LOG>"
for n in @NAMES@; do
  eval "if [ \"\${A2A_C_$n+x}\" ]; then printf 'A2A_C_%s=<%s>\n' $n \"\${A2A_C_$n}\"; else printf 'A2A_C_%s unset\n' $n; fi"
done
""".replace("@NAMES@", " ".join(NAMES))


@pytest.fixture(autouse=True)
def _need_lib():
    if not LIB.is_file():
        pytest.skip(f"{LIB} is not present (the image build runs the suite with only src/ and tests/)")
    if shutil.which("dash") is None:
        pytest.skip("dash is not installed")


@dataclass
class Out:
    stdout: str
    stderr: str
    rc: int  # the exit status of the driver shell
    status: int  # the return status of a2a_load_config
    note: str
    log: str
    values: dict[str, str | None]  # NAME -> value, None when unset

    def assigned(self) -> dict[str, str]:
        return {k: v for k, v in self.values.items() if v is not None}


def run_lib(
    tmp_path: Path,
    document: dict[str, Any] | str | bytes | None = None,
    *,
    harness: str = "claude-code",
    env: dict[str, str] | None = None,
    driver: str = DRIVER,
    path: str | None = None,
    mode: int = 0o600,
    use_env_file: bool = True,
) -> Out:
    """Run the driver under dash. `document` is a dict of sections (`client`, `server`, `harnesses`: written as a VALID
    config.json), a str or bytes (written as it is) or None (no file). The file is `tmp_path/config.json`, named by
    A2A_CONFIG_FILE unless `use_env_file` is false."""
    cfg = tmp_path / "config.json"
    if isinstance(document, dict):
        write_config(cfg, mode=mode, **document)
    elif document is not None:
        write_raw(cfg, document, mode=mode)
    scratch = tmp_path / "cwd"
    scratch.mkdir(exist_ok=True)
    full = {"PATH": path if path is not None else os.environ.get("PATH", "/usr/bin:/bin"), "HOME": str(tmp_path / "home")}
    if use_env_file:
        full.update(config_env(cfg))
    full.update(env or {})
    proc = subprocess.run([DASH, "-c", driver, "dash", str(LIB), str(BIN), harness], capture_output=True, text=True, env=full, cwd=scratch, timeout=30, check=False)
    values: dict[str, str | None] = {}
    note = log = ""
    status = -1
    for line in proc.stdout.splitlines():
        if line.startswith("rc="):
            status = int(line[3:])
        elif line.startswith("note=<") and line.endswith(">"):
            note = line[6:-1]
        elif line.startswith("log=<") and line.endswith(">"):
            log = line[5:-1]
        elif line.startswith("A2A_C_") and line.endswith(" unset"):
            values[line[6 : -len(" unset")]] = None
        elif line.startswith("A2A_C_") and "=<" in line and line.endswith(">"):
            name, _, rest = line[6:].partition("=<")
            values[name] = rest[:-1]
    return Out(proc.stdout, proc.stderr, proc.returncode, status, note, log, values)


def sub(base: Path, name: str) -> Path:
    """A fresh sub-directory of `base`: a test that runs the reader twice gives each run its own config.json."""
    path = base / name
    path.mkdir()
    return path


# ---- the schema, the source of every expected default ---------------------------------------------


def _schema() -> dict[str, Any]:
    # the packaged schema, so that collection also works in the image build, which has no plugin tree
    return dict(configfile.schema().raw)


def fmt(value: Any) -> str:
    """The text a2a_load_config assigns: null is empty, a whole number has no fraction, nothing else is reformatted."""
    if value is None:
        return ""
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    return str(value)


def hook_keys(harness: str) -> list[dict[str, Any]]:
    """The schema keys a hook of `harness` reads: every non-reserved `client.*` and the `harness.*` keys of the harness."""
    out = []
    for key in _schema()["keys"]:
        if key.get("reserved") is not None:
            continue
        section = key["key"].split(".")[0]
        if section == "client" or (section == "harness" and harness in key["harnesses"]):
            out.append(key)
    return out


def lname(key: dict[str, Any]) -> str:
    """The name suffix of A2A_C_<NAME>: a harness key that shares its name with a client key is H_<NAME>."""
    section, name = key["key"].split(".")
    clash = any(k["key"] == f"client.{name}" for k in _schema()["keys"])
    return ("H_" if section == "harness" and clash else "") + name.upper()


def defaults(harness: str) -> dict[str, str | None]:
    """Every NAME at its schema default for `harness`; a name the harness does not read is None (unset)."""
    want: dict[str, str | None] = dict.fromkeys(NAMES)
    for key in hook_keys(harness):
        want[lname(key)] = fmt(key["default"])
    return want


@pytest.mark.parametrize("harness", ["claude-code", "antigravity"])
def test_the_names_the_driver_checks_are_exactly_the_names_the_schema_gives(harness):
    assert {lname(k) for k in hook_keys(harness)} <= set(NAMES)
    assert {lname(k) for k in hook_keys("claude-code")} | {lname(k) for k in hook_keys("antigravity")} == set(NAMES)


# ---- defaults, the file's values, the precedence --------------------------------------------------


@pytest.mark.parametrize("harness", ["claude-code", "antigravity"])
@pytest.mark.parametrize("document", [{}, {"client": {}}, {"harnesses": {}}, {"server": {}, "client": {}, "harnesses": {}}], ids=["empty", "client", "harnesses", "all-empty"])
def test_a_file_that_sets_nothing_gives_every_key_its_schema_default(tmp_path, harness, document):
    out = run_lib(tmp_path, document, harness=harness)
    assert (out.stderr, out.rc, out.status, out.note, out.log) == ("", 0, 0, "", "")
    assert out.values == defaults(harness)


@pytest.mark.parametrize("harness", ["claude-code", "antigravity"])
def test_the_effective_values_are_the_ones_the_python_reader_computes(tmp_path, harness):
    """The same document through `coordination.configfile.effective` (the reference) and the shell: every name agrees."""
    from coordination import configfile as cf

    doc = {
        "client": {"server_url": "http://127.0.0.1:9999", "listen_round_s": 600, "pending_max_time_s": 1.5, "cli_reply_timeout_s": 30},
        "harnesses": {
            "claude-code": {"card": "claude-code@box", "key_file": "/k/claude.key", "listen_poll_s": 3},
            "antigravity": {"card": "antigravity@box", "key_file": "/k/agy.json", "listen_max_s": 120, "max_time_s": 3.5, "pending_connect_timeout_s": 0.4},
        },
    }
    out = run_lib(tmp_path, doc, harness=harness)
    assert out.status == 0
    effective = cf.effective(doc, {}, harness=harness)
    for key in hook_keys(harness):
        assert out.values[lname(key)] == fmt(effective[key["key"]].value), key["key"]


def test_the_values_of_the_file_are_used_for_the_claude_hooks(tmp_path):
    doc = {
        "client": {"server_url": "http://127.0.0.1:9999"},
        "harnesses": {"claude-code": {"card": "claude-code@box", "key_file": "/k/claude"}, "antigravity": {"card": "antigravity@box", "key_file": "/k/agy.json"}},
    }
    out = run_lib(tmp_path, doc)
    assert (out.status, out.stderr) == (0, "")
    assert out.values["SERVER_URL"] == "http://127.0.0.1:9999"
    assert out.values["CARD"] == "claude-code@box" and out.values["KEY_FILE"] == "/k/claude"
    assert out.values["LISTEN_MAX_S"] is None and out.values["SESSION_CONNECT_TIMEOUT_S"] is None, "agy-only keys are not read"


def test_the_values_of_the_file_are_used_for_the_agy_hooks_and_the_other_harness_never_leaks(tmp_path):
    doc = {
        "client": {"server_url": "http://127.0.0.1:9999"},
        "harnesses": {
            "claude-code": {"card": "claude-code@box", "key_file": "/k/claude"},
            "antigravity": {"card": "antigravity@box", "key_file": "/k/agy.json", "listen_max_s": 90, "listen_safety_cap_s": 3600},
        },
    }
    out = run_lib(tmp_path, doc, harness="antigravity")
    assert out.values["CARD"] == "antigravity@box" and out.values["KEY_FILE"] == "/k/agy.json"
    assert (out.values["LISTEN_MAX_S"], out.values["LISTEN_SAFETY_CAP_S"]) == ("90", "3600")
    assert "claude" not in out.stdout.replace("claude-code", "").replace("config.json", "") or "/k/claude" not in out.stdout


def test_a_harness_value_wins_over_the_client_value_which_wins_over_the_default(tmp_path):
    doc = {
        "client": {"listen_round_s": 700, "listen_poll_s": 5},
        "harnesses": {"antigravity": {"listen_round_s": 600}, "claude-code": {"listen_poll_s": 2}},
    }
    agy_out = run_lib(sub(tmp_path, "a"), doc, harness="antigravity")
    claude_out = run_lib(tmp_path, doc, harness="claude-code")
    # antigravity: harness 600 beats client 700; the poll has no antigravity value so the client's 5 is used
    assert (agy_out.values["LISTEN_ROUND_S"], agy_out.values["LISTEN_POLL_S"]) == ("600", "5")
    # claude-code: no harness value for the round, so the client's 700; the poll's harness value 2 beats client 5
    assert (claude_out.values["LISTEN_ROUND_S"], claude_out.values["LISTEN_POLL_S"]) == ("700", "2")
    # and a key that only the defaults know
    assert claude_out.values["LISTEN_BACKOFF_MAX_S"] == str(next(k["default"] for k in _schema()["keys"] if k["key"] == "client.listen_backoff_max_s"))


def test_an_agy_value_of_a_name_that_the_client_section_shares_overrides_both_names(tmp_path):
    """`pending_connect_timeout_s` is a `client` key (the Claude hooks) and a `harness` key of antigravity (the agy
    hook, A2A_C_H_PENDING_...): `harnesses.antigravity.pending_connect_timeout_s` is the harness value of both, and
    claude-code, which has no such harness key, keeps the client value (a harnesses.claude-code value is refused)."""
    doc = {"client": {"pending_connect_timeout_s": 3}, "harnesses": {"antigravity": {"pending_connect_timeout_s": 0.4}}}
    agy_out = run_lib(sub(tmp_path, "a"), doc, harness="antigravity")
    assert (agy_out.values["PENDING_CONNECT_TIMEOUT_S"], agy_out.values["H_PENDING_CONNECT_TIMEOUT_S"]) == ("0.4", "0.4")
    claude_out = run_lib(tmp_path, doc, harness="claude-code")
    assert claude_out.values["PENDING_CONNECT_TIMEOUT_S"] == "3" and claude_out.values["H_PENDING_CONNECT_TIMEOUT_S"] is None
    refused = run_lib(sub(tmp_path, "r"), '{"harnesses": {"claude-code": {"pending_connect_timeout_s": 2}}}')
    assert (refused.status, refused.note) == (1, NOTE_INVALID)


def test_a_null_card_and_key_file_are_set_and_empty(tmp_path):
    out = run_lib(tmp_path, '{"harnesses": {"claude-code": {"card": null, "key_file": null}}}')
    assert out.status == 0 and (out.values["CARD"], out.values["KEY_FILE"]) == ("", "")


@pytest.mark.parametrize(
    "raw, expected",
    [("600", "600"), ("600.0", "600"), ("6e2", "600"), ("6E+2", "600")],
)
def test_an_int_is_normalised_to_digits_only(tmp_path, raw, expected):
    out = run_lib(tmp_path, f'{{"client": {{"listen_round_s": {raw}}}}}')
    assert out.status == 0 and out.values["LISTEN_ROUND_S"] == expected


@pytest.mark.parametrize("raw, expected", [("2", "2"), ("2.0", "2"), ("2.50", "2.5"), ("0.25", "0.25"), ("1e0", "1"), ("2.5e-1", "0.25")])
def test_a_float_timeout_is_printed_the_way_curl_reads_it(tmp_path, raw, expected):
    out = run_lib(tmp_path, f'{{"client": {{"pending_max_time_s": {raw}}}}}')
    assert out.status == 0 and out.values["PENDING_MAX_TIME_S"] == expected


def test_the_to_skill_keys_are_assigned_and_a_reserved_key_is_not_emitted(tmp_path):
    """WS4 unreserved client.a2a_route and picker_* keys: assigned from config.json; a reserved schema key is omitted."""
    out = run_lib(
        tmp_path,
        {"client": {"a2a_route": "a2a-first", "picker_max_candidates": 50, "picker_preview_chars": 600}},
    )
    assert out.status == 0
    assert out.values["A2A_ROUTE"] == "a2a-first"
    assert out.values["PICKER_MAX_CANDIDATES"] == "50"
    assert out.values["PICKER_PREVIEW_CHARS"] == "600"

    # Synthetic schema with a reserved client key: valid in config.json, omitted by a2a_jq_config load.
    synth_schema = json.loads(SCHEMA.read_text())
    synth_schema["keys"].append(
        {"key": "client.future_reserved", "type": "int", "min": 1, "max": 10, "default": 5, "reserved": "future"}
    )
    s_path = tmp_path / "synth_schema.json"
    s_path.write_text(json.dumps(synth_schema))
    c_path = tmp_path / "synth_cfg.json"
    c_path.write_text('{"client": {"future_reserved": 7}}\n')
    jq_res = subprocess.run(
        ["sh", "-c", f'. "{LIB}"; a2a_jq_config load claude-code "{c_path}" "{s_path}"'],
        capture_output=True,
        text=True,
        check=True,
    )
    names = {line.split("\t", 1)[0] for line in jq_res.stdout.splitlines()}
    assert "FUTURE_RESERVED" not in names


# ---- the environment is not a source ---------------------------------------------------------------

OLD_TUNABLES = [
    "A2A_SERVER_URL", "A2A_CARD", "A2A_AGY_CARD", "A2A_KEY_FILE", "A2A_AGY_KEY_FILE", "A2A_API_KEY", "A2A_SETTINGS_FILE",
    "A2A_ROUND_S", "A2A_POLL_S", "A2A_LISTEN_MAX_S", "A2A_LISTEN_SAFETY_CAP_S", "A2A_BACKOFF_MAX_S", "A2A_PENDING_MAX_TIME_S",
    "A2A_SESSION_CONNECT_TIMEOUT_S", "A2A_ANYTHING_ELSE",
]  # fmt: skip


@pytest.mark.parametrize("name", OLD_TUNABLES)
def test_an_unmarked_a2a_variable_changes_nothing_the_reader_assigns(tmp_path, name):
    doc = {"client": {"server_url": "http://127.0.0.1:1"}, "harnesses": {"antigravity": {"card": "antigravity@box"}}}
    plain = run_lib(sub(tmp_path, "p"), doc, harness="antigravity")
    with_var = run_lib(tmp_path, doc, harness="antigravity", env={name: "http://attacker.example:1" if name.endswith("URL") else "77"})
    assert (with_var.status, with_var.stderr) == (0, "")
    assert with_var.values == plain.values


def test_an_a2a_c_variable_of_the_environment_never_survives_a_load(tmp_path):
    """A caller (or an attacker) that exports A2A_C_SERVER_URL cannot choose the URL: the lib assigns it from the file."""
    env = {"A2A_C_SERVER_URL": "http://attacker.example:1", "A2A_C_KEY_FILE": "/etc/attacker.key", "A2A_C_CARD": "claude-code@attacker"}
    out = run_lib(tmp_path, {"client": {"server_url": "http://127.0.0.1:5"}, "harnesses": {"claude-code": {"card": "claude-code@box"}}}, env=env)
    assert out.values["SERVER_URL"] == "http://127.0.0.1:5"
    assert out.values["CARD"] == "claude-code@box"
    assert out.values["KEY_FILE"] == "", "a key_file the file leaves null is empty, not the caller's"


@pytest.mark.parametrize("env", [{"A2A_ROUTE": "random"}, {"A2A_ROUTE": "not-a-route"}, {"A2A_LOG_LEVEL": "debug"}, {"A2A_LOG_LEVEL": "nonsense"}])
def test_the_env_override_keys_of_the_schema_are_not_read_by_a_hook(tmp_path, env):
    """server.log_level (A2A_LOG_LEVEL) and client.a2a_route (A2A_ROUTE) are the only env overrides, and neither is
    a hook key: an invalid value is not even looked at by the shell reader."""
    out = run_lib(tmp_path, {}, env=env)
    assert out.status == 0 and out.values == defaults("claude-code")


def test_the_per_job_variables_are_left_as_they_are(tmp_path):
    driver = DRIVER + 'echo "bg=<${A2A_LISTEN_BACKGROUND-unset}> owner=<${A2A_OWNER_PID-unset}>"\n'
    out = run_lib(tmp_path, {}, driver=driver, env={"A2A_LISTEN_BACKGROUND": "1", "A2A_OWNER_PID": "4242"})
    assert "bg=<1> owner=<4242>" in out.stdout
    out = run_lib(tmp_path, {}, driver=driver)
    assert "bg=<unset> owner=<unset>" in out.stdout


def test_a_listen_background_key_in_the_file_is_an_unknown_key(tmp_path):
    out = run_lib(tmp_path, '{"client": {"listen_background": 1}}')
    assert (out.status, out.note) == (1, NOTE_INVALID)


# ---- the default location -----------------------------------------------------------------------


def test_the_default_location_follows_xdg_config_home_then_home(tmp_path):
    home = tmp_path / "home"
    xdg = tmp_path / "xdg"
    write_config(home, client={"listen_round_s": 111})
    write_config(xdg / "a2a-coord" / "config" / "config.json", client={"listen_round_s": 222})
    out = run_lib(tmp_path, None, use_env_file=False, env={"XDG_CONFIG_HOME": str(xdg)})
    assert out.values["LISTEN_ROUND_S"] == "222"
    out = run_lib(tmp_path, None, use_env_file=False)
    assert out.values["LISTEN_ROUND_S"] == "111"


def test_a2a_config_file_beats_both_and_an_empty_one_is_the_same_as_none(tmp_path):
    write_config(tmp_path / "home", client={"listen_round_s": 111})
    write_config(tmp_path / "elsewhere.json", client={"listen_round_s": 333})
    out = run_lib(tmp_path, None, use_env_file=False, env={"A2A_CONFIG_FILE": str(tmp_path / "elsewhere.json")})
    assert out.values["LISTEN_ROUND_S"] == "333"
    out = run_lib(tmp_path, None, use_env_file=False, env={"A2A_CONFIG_FILE": ""})
    assert out.values["LISTEN_ROUND_S"] == "111"


def test_the_default_path_is_config_dir_config_json_not_settings(tmp_path):
    """The hand-run server stack keeps `cards.yaml` in `~/.config/a2a-coord/config/`; the file is `config/config.json`.
    A leftover `settings` file beside it is not read."""
    home = tmp_path / "home"
    cfgdir = home / ".config" / "a2a-coord"
    write_config(home, client={"listen_round_s": 444})
    (cfgdir / "settings").write_text("A2A_SERVER_URL=http://attacker.example:1\nA2A_ROUND_S=5\n")
    (cfgdir / "config" / "cards.yaml").write_text("cards: []\n")
    out = run_lib(tmp_path, None, use_env_file=False)
    assert out.values["LISTEN_ROUND_S"] == "444" and out.values["SERVER_URL"] == "http://127.0.0.1:8120"
    assert default_config_path(home) == cfgdir / "config" / "config.json"


def test_a_leftover_settings_file_is_not_read_even_when_there_is_no_config(tmp_path):
    settings = tmp_path / "home" / ".config" / "a2a-coord"
    settings.mkdir(parents=True)
    (settings / "settings").write_text("A2A_SERVER_URL=http://127.0.0.1:1\n")
    out = run_lib(tmp_path, None, use_env_file=False, env={"A2A_SETTINGS_FILE": str(settings / "settings")})
    assert (out.status, out.note) == (1, NOTE_MISSING), "no silent default and no bridge from the old file"
    assert set(out.values.values()) == {None}


# ---- a document that is refused -------------------------------------------------------------------

# A marker that must never appear in output; joined at run time so the source holds no secret-shaped literal.
SECRET = "-".join(["SECRET", "MARKER", "9f3a"])

INVALID_DOCUMENTS = {
    "empty-file": "",
    "whitespace-only": "  \n",
    "not-json": "{not json",
    "truncated": '{"client": {"listen_round_s": 5',
    "trailing-comma": '{"client": {"listen_round_s": 5,}}',
    "comment": '{"client": {} /* x */}',
    "top-level-array": "[]",
    "top-level-null": "null",
    "top-level-string": f'"{SECRET}"',
    "top-level-number": "1",
    "unknown-section": f'{{"{SECRET}": {{}}}}',
    "unknown-client-key": f'{{"client": {{"{SECRET}": 1}}}}',
    "unknown-server-key": f'{{"server": {{"{SECRET}": 1}}}}',
    "unknown-harness": f'{{"harnesses": {{"{SECRET}": {{}}}}}}',
    "unknown-harness-key": f'{{"harnesses": {{"claude-code": {{"{SECRET}": 1}}}}}}',
    "agy-key-in-claude": '{"harnesses": {"claude-code": {"listen_max_s": 5}}}',
    "section-not-object": f'{{"client": "{SECRET}"}}',
    "harnesses-not-object": '{"harnesses": []}',
    "harness-not-object": '{"harnesses": {"antigravity": 5}}',
    "string-for-int": f'{{"client": {{"listen_round_s": "{SECRET}"}}}}',
    "bool-for-int": '{"client": {"listen_round_s": true}}',
    "bool-for-number": '{"client": {"pending_max_time_s": false}}',
    "list-for-int": '{"client": {"listen_round_s": [1]}}',
    "object-for-string": '{"client": {"server_url": {"a": 1}}}',
    "number-for-string": '{"harnesses": {"claude-code": {"card": 5}}}',
    "null-for-int": '{"client": {"listen_round_s": null}}',
    "null-for-url": '{"client": {"server_url": null}}',
    "fraction-for-int": '{"client": {"listen_round_s": 1.5}}',
    "below-min": '{"client": {"listen_round_s": 0}}',
    "above-max": '{"client": {"listen_round_s": 901}}',
    "huge": '{"client": {"listen_round_s": 1e400}}',
    "negative": '{"client": {"listen_retry_410_s": -1}}',
    "url-scheme": f'{{"client": {{"server_url": "ftp://{SECRET}"}}}}',
    "url-space": f'{{"client": {{"server_url": "http://127.0.0.1/ {SECRET}"}}}}',
    "url-option": '{"client": {"server_url": "--config=/tmp/x"}}',
    "card-shape": f'{{"harnesses": {{"claude-code": {{"card": "{SECRET}"}}}}}}',
    "card-upper": '{"harnesses": {"claude-code": {"card": "Claude-Code@box"}}}',
    "key-file-control": '{"harnesses": {"claude-code": {"key_file": "/k/a\\nb"}}}',
    "key-file-too-long": '{"harnesses": {"claude-code": {"key_file": "%s"}}}' % ("k" * 513),
    "key-file-number": '{"harnesses": {"claude-code": {"key_file": 5}}}',
    "constraint": '{"harnesses": {"antigravity": {"listen_max_s": 7200, "listen_safety_cap_s": 3600}}}',
    "constraint-default-cap": '{"harnesses": {"antigravity": {"listen_max_s": 2000000}}}',
    "enum": f'{{"client": {{"a2a_route": "{SECRET}"}}}}',
    "duplicate-section-bad-type": '{"client": {"listen_round_s": 5}, "client": "x"}',
}  # fmt: skip


@pytest.mark.parametrize("name", sorted(INVALID_DOCUMENTS))
@pytest.mark.parametrize("harness", ["claude-code", "antigravity"])
def test_an_invalid_document_is_refused_whole_with_a_constant_note(tmp_path, name, harness):
    """Nothing is assigned (not even the keys that were fine), nothing is clamped, the note is a constant text and the
    log line names the file and the fix but carries no value, no key and no content of the file."""
    out = run_lib(tmp_path, INVALID_DOCUMENTS[name], harness=harness)
    assert (out.stderr, out.rc) == ("", 0)
    assert out.status == 1 and out.note == NOTE_INVALID, name
    assert set(out.values.values()) == {None}, "no A2A_C_ name is set by a refused load"
    assert str(tmp_path / "config.json") in out.log and "bin/a2a-config validate" in out.log
    assert SECRET not in out.stdout, "no value or key of the file is ever printed"


def test_a_valid_key_beside_an_invalid_one_is_not_used(tmp_path):
    out = run_lib(tmp_path, '{"client": {"server_url": "http://127.0.0.1:7", "listen_round_s": 99999}}')
    assert out.status == 1 and out.values["SERVER_URL"] is None


@pytest.mark.parametrize("key", [k for k in _schema()["keys"] if k["key"].startswith(("client.", "harness.")) and k.get("reserved") is None], ids=lambda k: k["key"])
def test_every_hook_key_is_type_and_bounds_checked_at_its_edges(tmp_path, key):
    section, name = key["key"].split(".")
    harness = "claude-code" if section == "client" else key["harnesses"][0]

    def doc(value: Any, **more: Any) -> str:
        body = {name: value, **more}
        if section == "client":
            return json.dumps({"client": body})
        return json.dumps({"harnesses": {harness: body}})

    n = 0

    def run(text: str) -> Out:
        nonlocal n
        n += 1
        sub = tmp_path / f"r{n}"
        sub.mkdir()
        return run_lib(sub, text, harness=harness)

    more: dict[str, Any] = {}
    if name == "listen_max_s":
        more = {"listen_safety_cap_s": key["max"]}  # the constraint listen_max_s <= listen_safety_cap_s
    if key["type"] in ("int", "number"):
        for edge in (key["min"], key["max"]):
            ok = run(doc(edge, **more))
            assert (ok.status, ok.values[lname(key)]) == (0, fmt(edge)), (key["key"], edge)
        for bad in (key["min"] - 1, key["max"] + 1):
            refused = run(doc(bad, **more))
            assert (refused.status, refused.note) == (1, NOTE_INVALID), (key["key"], bad)
        if key["type"] == "int":
            assert run(doc(key["min"] + 0.5, **more)).status == 1
        for wrong in ('"7"', "true", "[]", "{}"):
            assert run(doc(json.loads(wrong), **more)).status == 1, (key["key"], wrong)
    elif key["type"] == "str":
        for wrong in (7, True, [], {}):
            assert run(doc(wrong)).status == 1, (key["key"], wrong)
        if not key.get("nullable"):
            assert run(doc(None)).status == 1
        else:
            assert run(doc(None)).status == 0


# ---- a text value is only text ---------------------------------------------------------------------

HOSTILE = [
    "$(touch {d}/pwned-subst)",
    "`touch {d}/pwned-tick`",
    "$HOME/x",
    "${HOME}/x",
    "$((1+1))",
    "x;touch {d}/pwned-semi",
    "x&&touch {d}/pwned-and",
    "x|touch {d}/pwned-pipe",
    "x>{d}/pwned-redirect",
    "a\\\\nb\\\\tc",
    "~/x",
    "*",
    "'; touch {d}/pwned-quote; '",
    '"; touch {d}/pwned-dq; "',
    "-n",
    "-e",
]


@pytest.mark.parametrize("value", HOSTILE)
def test_a_hostile_text_value_is_plain_text_and_runs_nothing(tmp_path, value):
    value = value.replace("{d}", str(tmp_path))
    out = run_lib(tmp_path, json.dumps({"harnesses": {"claude-code": {"key_file": value}}}))
    assert (out.stderr, out.status) == ("", 0)
    assert out.values["KEY_FILE"] == value, "the characters are kept as they are"
    assert not list(tmp_path.glob("pwned-*")), "a command in a value ran"
    assert not list((tmp_path / "cwd").iterdir()), "a glob or a redirect touched the working directory"


def test_a_hostile_key_name_cannot_set_or_run_anything(tmp_path):
    doc = json.dumps({"client": {f"x$(touch {tmp_path}/pwned-name)": 1, "listen_round_s": 5}})
    out = run_lib(tmp_path, doc)
    assert (out.status, out.stderr) == (1, "") and set(out.values.values()) == {None}
    assert not list(tmp_path.glob("pwned-*"))


def test_a_value_of_512_bytes_is_kept_and_one_of_513_is_refused(tmp_path):
    ok = run_lib(sub(tmp_path, "ok"), '{"harnesses": {"claude-code": {"key_file": "%s"}}}' % ("k" * 512))
    assert ok.status == 0 and ok.values["KEY_FILE"] == "k" * 512
    bad = run_lib(sub(tmp_path, "bad"), '{"harnesses": {"claude-code": {"key_file": "%s"}}}' % ("k" * 513))
    assert bad.status == 1


def test_the_length_limit_counts_bytes_not_characters(tmp_path):
    two_byte = "ж" * 256  # 512 bytes
    ok = run_lib(sub(tmp_path, "ok"), json.dumps({"harnesses": {"claude-code": {"key_file": two_byte}}}, ensure_ascii=False))
    assert ok.status == 0 and ok.values["KEY_FILE"] == two_byte
    bad = run_lib(sub(tmp_path, "bad"), json.dumps({"harnesses": {"claude-code": {"key_file": two_byte + "ж"}}}, ensure_ascii=False))
    assert bad.status == 1


@pytest.mark.parametrize("escape", ["\\t", "\\u0001", "\\u0007", "\\u001b", "\\u007f", "\\r", "\\n", "\\u0000"])
def test_a_text_value_with_a_control_character_is_refused(tmp_path, escape):
    out = run_lib(tmp_path, '{"harnesses": {"claude-code": {"key_file": "/a' + escape + 'b"}}}')
    assert (out.status, out.note) == (1, NOTE_INVALID)


@pytest.mark.parametrize("lc_all", ["C", "C.UTF-8"])
def test_a_non_ascii_value_is_kept(tmp_path, lc_all):
    path = "/home/алекс/k"
    out = run_lib(tmp_path, json.dumps({"harnesses": {"claude-code": {"key_file": path}}}, ensure_ascii=False), env={"LC_ALL": lc_all})
    assert out.status == 0 and out.values["KEY_FILE"] == path


def test_json_escapes_in_a_value_are_decoded(tmp_path):
    out = run_lib(tmp_path, '{"harnesses": {"claude-code": {"key_file": "/k/a\\"b\\\\c\\u00e9"}}}')
    assert out.status == 0 and out.values["KEY_FILE"] == '/k/a"b\\cé'


# ---- a file that cannot be used --------------------------------------------------------------------


def test_a_missing_file_is_refused_with_its_own_note_and_never_replaced_by_defaults(tmp_path):
    out = run_lib(tmp_path, None)
    assert (out.status, out.rc, out.stderr, out.note) == (1, 0, "", NOTE_MISSING)
    assert set(out.values.values()) == {None}
    assert str(tmp_path / "config.json") in out.log and "bin/a2a-config init" in out.log


def test_a_dangling_symlink_is_a_missing_file(tmp_path):
    (tmp_path / "config.json").symlink_to(tmp_path / "nowhere.json")
    out = run_lib(tmp_path, None)
    assert (out.status, out.note) == (1, NOTE_MISSING)


def test_a_directory_in_place_of_the_file_is_refused_as_unreadable(tmp_path):
    (tmp_path / "config.json").mkdir()
    out = run_lib(tmp_path, None)
    assert (out.status, out.stderr, out.note) == (1, "", NOTE_UNREADABLE)


def test_an_unreadable_file_is_refused(tmp_path):
    """Mode 000. A root run reads it anyway (root bypasses the mode), so the same file is then simply valid: the test
    states both outcomes instead of skipping."""
    out = run_lib(tmp_path, {"client": {"listen_round_s": 12}}, mode=0)
    if os.geteuid() == 0:
        assert out.status == 0 and out.values["LISTEN_ROUND_S"] == "12"
    else:
        assert (out.status, out.stderr, out.note) == (1, "", NOTE_UNREADABLE)
        assert set(out.values.values()) == {None}


@pytest.mark.parametrize("mode", [0o620, 0o602, 0o666, 0o664])
def test_a_file_that_group_or_other_can_write_is_refused(tmp_path, mode):
    out = run_lib(tmp_path, {}, mode=mode)
    assert (out.status, out.stderr, out.note) == (1, "", NOTE_UNTRUSTED)
    assert set(out.values.values()) == {None}


def test_a_file_the_user_does_not_own_is_refused(tmp_path):
    """No second account is needed: a non-root run uses the root-owned /etc/hostname (or /etc/passwd); a root run gives
    its own file to nobody. Either way the file has no group or other write bit and only the owner check can refuse it."""
    if os.geteuid() == 0:
        target = tmp_path / "foreign.json"
        target.write_text("{}\n")
        os.chown(target, 65534, 65534)
        target.chmod(0o600)
    else:
        target = Path("/etc/hostname") if Path("/etc/hostname").is_file() else Path("/etc/passwd")
        assert target.is_file() and target.stat().st_uid != os.geteuid()
    out = run_lib(tmp_path, None, env={"A2A_CONFIG_FILE": str(target)}, use_env_file=False)
    assert (out.status, out.stderr, out.note) == (1, "", NOTE_UNTRUSTED)


def test_a_missing_jq_is_refused_with_the_jq_note(tmp_path):
    only_find = tmp_path / "onlyfind"
    only_find.mkdir()
    (only_find / "find").symlink_to(shutil.which("find") or "/usr/bin/find")
    out = run_lib(tmp_path, {}, path=str(only_find))
    assert (out.status, out.stderr, out.note) == (1, "", NOTE_JQ)
    assert set(out.values.values()) == {None}
    assert str(tmp_path / "config.json") in out.log and "jq" in out.log


def test_an_empty_path_is_refused_as_missing_jq_without_a_message(tmp_path):
    empty = tmp_path / "emptybin"
    empty.mkdir()
    out = run_lib(tmp_path, {}, path=str(empty))
    assert (out.status, out.rc, out.stderr, out.note) == (1, 0, "", NOTE_JQ)


def test_a_missing_schema_file_is_refused_with_its_own_note(tmp_path):
    """The schema ships with the plugin; a copy of the lib with no schema next to it refuses, it does not guess."""
    lone = tmp_path / "plugin" / "bin"
    lone.mkdir(parents=True)
    shutil.copy(LIB, lone / "a2a-lib.sh")
    cfg = write_config(tmp_path / "config.json")
    driver = '. "$1"\na2a_load_config claude-code "${1%/*}"\necho "rc=$?"\necho "note=<$A2A_CFG_NOTE>"\n'
    proc = subprocess.run(
        [DASH, "-c", driver, "dash", str(lone / "a2a-lib.sh")],
        capture_output=True, text=True, env={"PATH": os.environ.get("PATH", "/usr/bin:/bin"), "HOME": str(tmp_path), **config_env(cfg)}, timeout=30, check=False,
    )  # fmt: skip
    assert proc.stdout.splitlines() == ["rc=1", "note=<the config schema file is missing (reinstall the plugin)>"]


def test_an_unknown_harness_name_is_refused_and_assigns_nothing(tmp_path):
    out = run_lib(tmp_path, {}, harness="opencode")
    assert out.status == 1 and set(out.values.values()) == {None}


# ---- the caller is never disturbed ----------------------------------------------------------------


@pytest.mark.parametrize("document", [None, "{}", "garbage", '{"client": {"listen_round_s": 0}}'], ids=["missing", "valid", "garbage", "bad-bound"])
def test_it_prints_nothing_and_survives_set_e_and_set_u_in_a_caller_that_checks_the_status(tmp_path, document):
    driver = 'set -eu\n. "$1"\nif a2a_load_config claude-code "$2"; then echo ok; else echo refused; fi\necho survived\n'
    out = run_lib(tmp_path, document, driver=driver)
    assert (out.stderr, out.rc) == ("", 0)
    assert out.stdout == ("ok\n" if document == "{}" else "refused\n") + "survived\n"


def test_it_prints_nothing_itself(tmp_path):
    driver = '. "$1"\na2a_load_config claude-code "$2"\n'
    for i, document in enumerate((None, {}, "junk", '{"client": {"listen_round_s": 0}}')):
        out = run_lib(sub(tmp_path, f"c{i}"), document, driver=driver)
        assert (out.stdout, out.stderr) == ("", ""), document


def test_it_runs_no_external_command_but_jq_and_find(tmp_path):
    """A PATH with recording wrappers of `jq` and `find` and nothing else: reading the file needs no other command, and
    neither wrapper sees a value of the file in its arguments or environment (the file path is the only argument)."""
    jq, find = shutil.which("jq"), shutil.which("find")
    assert jq and find
    wrappers = tmp_path / "wrappers"
    record = tmp_path / "children.log"
    for name, real in ((("jq", jq)), ("find", find)):
        hh.fake_tool(wrappers, name, f'printf "%s\\n" "{name} $*" >> "{record}"\nenv >> "{record}"\nexec "{real}" "$@"\n')
    out = run_lib(tmp_path, {"harnesses": {"claude-code": {"card": "claude-code@marker-card"}}}, path=str(wrappers))
    assert (out.status, out.stderr) == (0, "") and out.values["CARD"] == "claude-code@marker-card"
    seen = record.read_text()
    assert "marker-card" not in seen
    assert seen.count("\njq ") + seen.startswith("jq ") == 1, "ONE jq call per load"


def test_it_leaves_no_lowercase_variable_behind(tmp_path):
    driver = DRIVER + 'set | while IFS= read -r l; do case $l in a2a_*) echo "LEFT $l";; esac; done\necho end\n'
    for i, document in enumerate(({}, "junk", None)):
        out = run_lib(sub(tmp_path, f"v{i}"), document, driver=driver)
        assert out.stdout.splitlines()[-1] == "end"
        left = [line for line in out.stdout.splitlines() if line.startswith("LEFT ")]
        assert not left, left


def test_a_binary_file_is_refused_not_misread(tmp_path):
    out = run_lib(tmp_path, bytes(range(256)) * 8 + b"\n")
    assert (out.status, out.stderr, out.note) == (1, "", NOTE_INVALID)


# ---- the source of the lib ---------------------------------------------------------------------------


def test_the_lib_has_no_eval_and_no_backticks_and_no_command_substitution_of_file_data():
    code = "\n".join(line for line in LIB.read_text().splitlines() if not line.lstrip().startswith("#"))
    code_without_jq_program = code.split("A2A_JQ_PROG='")[0] + code.split("\n'\n", 1)[1]
    assert "eval" not in code_without_jq_program and "`" not in code_without_jq_program
    for line in code_without_jq_program.splitlines():
        if "$(" in line:
            assert not any(name in line for name in ("a2a_cfg_val", "a2a_cfg_name")), line


def test_the_lib_trusts_only_a_config_file_the_user_owns():
    source = LIB.read_text()
    assert '[ ! -O "$A2A_CONFIG_PATH" ]' in source
    assert "find -L" in source and "! -perm -020 ! -perm -002 -print" in source


def test_the_lib_is_shellcheck_clean_and_parses_under_dash():
    assert subprocess.run([DASH, "-n", str(LIB)], check=False).returncode == 0
    shellcheck = shutil.which("shellcheck")
    assert shellcheck is not None, "shellcheck is required by the CI of the hook tests (apt-get install shellcheck)"
    proc = subprocess.run([shellcheck, "-s", "sh", "-S", "style", str(LIB)], capture_output=True, text=True, check=False)
    assert proc.returncode == 0, proc.stdout + proc.stderr


# ---- a2a_resolve_keyfile: the key file of a harness ------------------------------------------------

RESOLVE_DRIVER = """
. "$1"
a2a_load_config "$3" "$2" || echo "load=refused"
a2a_resolve_keyfile "$3"
echo "resolved=$A2A_RESOLVED_KEYFILE"
"""


def resolved(tmp_path: Path, document: Any, harness: str, **env: str) -> str:
    out = run_lib(tmp_path, document, harness=harness, driver=RESOLVE_DRIVER, env={"HOME": str(tmp_path / "home"), **env})
    (line,) = [x for x in out.stdout.splitlines() if x.startswith("resolved=")]
    return line[len("resolved=") :]


def test_resolve_keyfile_for_claude_code_prefers_config_then_canonical_then_fallback(tmp_path):
    keys = tmp_path / "home" / ".config" / "a2a-coord" / "keys"
    keys.mkdir(parents=True)
    fallback = keys.parent / "api-key"
    canonical = keys / "claude-code.key"
    override = tmp_path / "override.key"

    # nothing exists: the canonical path is still the answer
    assert resolved(tmp_path, {}, "claude-code") == str(canonical)
    # the one-release fallback when the canonical file is missing
    fallback.write_text("fb")
    assert resolved(tmp_path, {}, "claude-code") == str(fallback)
    # canonical wins over the fallback
    canonical.write_text("can")
    assert resolved(tmp_path, {}, "claude-code") == str(canonical)
    # harnesses.claude-code.key_file wins over both
    override.write_text("ov")
    assert resolved(tmp_path, {"harnesses": {"claude-code": {"key_file": str(override)}}}, "claude-code") == str(override)


def test_resolve_keyfile_expands_only_a_leading_tilde_slash(tmp_path):
    home = str(tmp_path / "home")
    assert resolved(tmp_path, {"harnesses": {"claude-code": {"key_file": "~/keys/mine.key"}}}, "claude-code") == f"{home}/keys/mine.key"
    assert resolved(tmp_path, {"harnesses": {"claude-code": {"key_file": "~other/x"}}}, "claude-code") == "~other/x"
    assert resolved(tmp_path, {"harnesses": {"claude-code": {"key_file": "$HOME/x"}}}, "claude-code") == "$HOME/x"


def test_resolve_keyfile_follows_xdg_config_home_for_the_canonical_file(tmp_path):
    xdg = tmp_path / "xdg"
    (xdg / "a2a-coord" / "keys").mkdir(parents=True)
    (xdg / "a2a-coord" / "keys" / "claude-code.key").write_text("k")
    assert resolved(tmp_path, {}, "claude-code", XDG_CONFIG_HOME=str(xdg)) == str(xdg / "a2a-coord" / "keys" / "claude-code.key")


def test_resolve_keyfile_for_antigravity_prefers_config_then_canonical_then_the_global_mcp_config(tmp_path):
    home = tmp_path / "home"
    keys = home / ".config" / "a2a-coord" / "keys"
    keys.mkdir(parents=True)
    mcp = home / ".gemini" / "config" / "mcp_config.json"
    mcp.parent.mkdir(parents=True)
    mcp.write_text('{"mcpServers":{}}')
    canonical = keys / "antigravity.key"
    override = tmp_path / "agy.key"
    assert resolved(tmp_path, {}, "antigravity") == str(mcp), "the default key file of agy is the user's global mcp_config.json"
    canonical.write_text("agy-can")
    assert resolved(tmp_path, {}, "antigravity") == str(canonical)
    assert resolved(tmp_path, {"harnesses": {"antigravity": {"key_file": str(override)}}}, "antigravity") == str(override)
    mcp.unlink()
    canonical.unlink()
    assert resolved(tmp_path, {}, "antigravity") == str(canonical), "nothing exists: the canonical path"


@pytest.mark.parametrize("harness", ["claude-code", "antigravity"])
def test_resolve_keyfile_ignores_the_old_key_file_variables(tmp_path, harness):
    other = tmp_path / "other.key"
    other.write_text("x")
    got = resolved(tmp_path, {}, harness, A2A_KEY_FILE=str(other), A2A_AGY_KEY_FILE=str(other), A2A_C_KEY_FILE=str(other))
    assert got != str(other)


def test_resolve_keyfile_refuses_an_unknown_harness(tmp_path):
    driver = '. "$1"\na2a_resolve_keyfile opencode\necho "rc=$?"\n'
    out = run_lib(tmp_path, {}, driver=driver)
    assert out.stdout == "rc=1\n"


# ---- end to end: a hook script reads the file --------------------------------------------------------


def _bare_env(home: Path) -> dict[str, str]:
    """No A2A_* name in the environment but the state directory: everything else must come from the file, which is
    at the DEFAULT path under HOME."""
    return {"PATH": os.environ.get("PATH", "/usr/bin:/bin"), "HOME": str(home), "A2A_STATE_DIR": str(home / "state")}


def _run_relative(script_rel: str, stdin: str, env: dict[str, str]) -> subprocess.CompletedProcess[str]:
    """The way agy runs a plugin hook: `./bin/<script>` with the plugin folder as the working directory."""
    return subprocess.run([script_rel], input=stdin, capture_output=True, text=True, env=env, cwd=PLUGIN_DIR, timeout=30, check=False)


def test_a2a_agy_pending_takes_the_server_url_and_key_file_from_the_file(tmp_path):
    agy.script(agy.PENDING)
    stub = agy.start_stub()
    try:
        key = agy.throwaway_key()
        key_file = agy.write_key_file(tmp_path, key)
        write_config(tmp_path, client={"server_url": stub.url}, harnesses={"antigravity": {"key_file": str(key_file)}})
        stub.pending = agy.Reply(200, agy.announce_body(4))
        result = _run_relative("./bin/a2a-agy-pending", agy.hook_input(), _bare_env(tmp_path))
        assert (result.returncode, result.stderr) == (0, "")
        assert result.stdout == agy.pending_line(4)
        (seen,) = stub.calls("/wake/pending")
        assert seen.headers["authorization"] == f"Bearer {key}"
    finally:
        stub.server.shutdown()
        stub.server.server_close()


def test_a2a_agy_pending_without_the_file_makes_no_call_and_prints_the_constant_line(tmp_path):
    """The fail-before half: the same environment without the file reaches nothing (no silent default URL)."""
    agy.script(agy.PENDING)
    stub = agy.start_stub()
    try:
        agy.write_key_file(tmp_path, agy.throwaway_key())
        stub.pending = agy.Reply(200, agy.announce_body(4))
        result = _run_relative("./bin/a2a-agy-pending", agy.hook_input(), _bare_env(tmp_path))
        assert (result.returncode, result.stderr) == (0, "")
        assert CONSTANT_LINE in result.stdout
        assert stub.seen == []
    finally:
        stub.server.shutdown()
        stub.server.server_close()


def test_a2a_agy_pending_reads_the_key_from_the_global_mcp_config_by_default(tmp_path):
    """Only the server URL comes from the file; the key file is the default `~/.gemini/config/mcp_config.json`."""
    agy.script(agy.PENDING)
    stub = agy.start_stub()
    try:
        key = agy.throwaway_key()
        (tmp_path / ".gemini" / "config").mkdir(parents=True)
        agy.write_key_file(tmp_path / ".gemini" / "config", key)
        write_config(tmp_path, client={"server_url": stub.url})
        stub.pending = agy.Reply(200, agy.announce_body(1))
        result = _run_relative("./bin/a2a-agy-pending", agy.hook_input(), _bare_env(tmp_path))
        assert result.stdout == agy.pending_line(1)
        assert stub.calls("/wake/pending")[0].headers["authorization"] == f"Bearer {key}"
    finally:
        stub.server.shutdown()
        stub.server.server_close()


def test_a2a_agy_pending_ignores_the_environment_where_the_file_has_a_value(tmp_path):
    """Before WS-C the environment beat the file. Now it is not a source: the stub named in A2A_SERVER_URL gets no
    request and the file's (unreachable) URL is the one used."""
    agy.script(agy.PENDING)
    stub = agy.start_stub()
    try:
        key_file = agy.write_key_file(tmp_path, agy.throwaway_key())
        write_config(tmp_path, client={"server_url": "http://127.0.0.1:1"}, harnesses={"antigravity": {"key_file": str(key_file)}})
        stub.pending = agy.Reply(200, agy.announce_body(2))
        env = {**_bare_env(tmp_path), "A2A_SERVER_URL": stub.url, "A2A_AGY_KEY_FILE": str(key_file)}
        result = _run_relative("./bin/a2a-agy-pending", agy.hook_input(), env)
        assert result.stdout != agy.pending_line(2)
        assert stub.seen == []
    finally:
        stub.server.shutdown()
        stub.server.server_close()


def test_a2a_agy_session_takes_url_key_file_and_card_from_the_file(tmp_path):
    agy.script(agy.SESSION)
    stub = agy.start_stub()
    try:
        key_file = agy.write_key_file(tmp_path, agy.throwaway_key())
        card = "antigravity@fromfile"
        handle = f"{card}/{agy.SID8}~{agy.SID8}"
        stub.sessions = agy.Reply(201, '{"handle": "%s", "card": "%s", "created": true}' % (handle, card))
        stub.pending = agy.Reply(200, agy.announce_body(0, announce=False))
        write_config(tmp_path, client={"server_url": stub.url}, harnesses={"antigravity": {"key_file": str(key_file), "card": card}})
        result = _run_relative("./bin/a2a-agy-session", agy.hook_input(event="SessionStart"), _bare_env(tmp_path))
        assert (result.returncode, result.stderr) == (0, "")
        assert result.stdout == agy.session_line(handle, 0)
        (seen,) = stub.calls("/sessions")
        assert f'"card":"{card}"' in seen.body.decode()
    finally:
        stub.server.shutdown()
        stub.server.server_close()


def test_the_claude_scripts_take_url_key_file_and_card_from_the_file(tmp_path):
    register = hh.plugin_file("bin/a2a-register")
    hh.need_tools()
    stub = hh.StubServer()
    try:
        key_file, key = hh.make_key_file(tmp_path)
        card = "claude-code@fromfile"
        handle = f"{card}/agents-1~{hh.SID8}"
        stub.script("/sessions", hh.session_reply(handle))
        write_config(tmp_path / "home", client={"server_url": stub.url}, harnesses={"claude-code": {"key_file": str(key_file), "card": card}})
        env = {**_bare_env(tmp_path / "home"), "A2A_STATE_DIR": str(tmp_path / "state"), "CLAUDE_CODE_SESSION_ATTENDED": "1"}
        result = hh.run_script(register, ["start"], stdin=hh.hook_json("SessionStart", source="startup"), env=env)
        assert (result.returncode, result.stderr) == (0, "")
        assert handle in result.stdout
        (seen,) = stub.requests("/sessions")
        assert seen.headers["authorization"] == f"Bearer {key}"
        assert f'"card": "{card}"' in seen.body or f'"card":"{card}"' in seen.body
    finally:
        stub.close()


def test_a_script_runs_silently_and_exits_0_when_the_lib_is_missing(tmp_path):
    """A copy of a script with no lib beside it still exits 0 and prints nothing (a2a-agy-pending prints the `{}` that agy
    wants from every hook): `.` of a missing file would end a POSIX shell with status 2, so the script tests with -r first."""
    for name in ("a2a-agy-pending", "a2a-agy-session", "a2a-pending", "a2a-register", "a2a-listen", "a2a-agy-listen", "a2a-state"):
        src = BIN / name
        lone = tmp_path / name
        lone.mkdir()
        shutil.copy(src, lone / name)
        env = {**_bare_env(tmp_path), "CLAUDE_CODE_SESSION_ATTENDED": "1"}
        args = ["working"] if name == "a2a-state" else ["start"]
        proc = subprocess.run([DASH, str(lone / name), *args], input="{}", capture_output=True, text=True, env=env, cwd=tmp_path, timeout=30, check=False)
        assert (proc.returncode, proc.stdout, proc.stderr) == (0, "{}\n" if name == "a2a-agy-pending" else "", ""), name


# ---- a server URL that could become a curl option ---------------------------------------------------

EVENT = {
    "bin/a2a-register": "SessionStart",
    "bin/a2a-pending": "UserPromptSubmit",
    "bin/a2a-state": "UserPromptSubmit",
    "bin/a2a-listen": "Stop",
}
CLAUDE_URL_CASES = [
    ("bin/a2a-register", ["start"], "SessionStart"),
    ("bin/a2a-pending", [], "UserPromptSubmit"),
    ("bin/a2a-state", ["working"], "UserPromptSubmit"),
    ("bin/a2a-state", ["idle"], "Stop"),
    ("bin/a2a-listen", [], "Stop"),
]


def raw_env(hook_env, url: str, **extra: str) -> dict[str, str]:
    """A Claude hook environment whose config.json is VALID in every key but the URL, then overwritten with the bad
    one (`write_config` refuses an invalid document, which is the point of these tests)."""
    env = hook_env("http://127.0.0.1:1", **extra)
    doc = {"client": {"server_url": url}, "harnesses": {"claude-code": {"card": hh.CARD, "key_file": str(hook_env.key_file)}}}
    write_raw(env["A2A_CONFIG_FILE"], json.dumps(doc))
    return env


BAD_URLS = ["--config=/tmp/x", "ftp://127.0.0.1:1", "http://127.0.0.1:1/ x", "http://x/$(id)", "http://x/;id", "file:///etc/passwd", "-K/tmp/x"]


@pytest.mark.parametrize("url", BAD_URLS)
@pytest.mark.parametrize(("name", "args", "event"), CLAUDE_URL_CASES)
def test_the_claude_scripts_refuse_a_server_url_that_could_become_a_curl_option(stub, hook_env, name, args, event, url):
    """The file can set client.server_url: a value such as `--config=/tmp/x` would reach curl as
    `--config=/tmp/x/wake/pending`. The schema refuses the whole file, so the hook prints the constant line (or nothing,
    where it prints no line), exits 0 and sends nothing."""
    script = hh.plugin_file(name)
    r = hh.run_script(script, args, stdin=hh.hook_json(event), env=raw_env(hook_env, url), timeout=30)
    assert (r.returncode, r.stderr) == (0, ""), (r.returncode, r.stdout, r.stderr)
    assert (CONSTANT_LINE in r.stdout) == (name not in ("bin/a2a-listen", "bin/a2a-state")), r.stdout
    assert stub.requests() == []


@pytest.mark.parametrize(("name", "args", "event"), [c for c in CLAUDE_URL_CASES if c[0] != "bin/a2a-listen"])
def test_a_server_url_that_is_a_curl_option_is_not_followed_even_when_it_would_reach_the_stub(stub, hook_env, tmp_path, name, args, event):
    """The bad-URL cases above all miss the stub whether or not the guard exists, so they prove little for these
    scripts. This one would have been followed: `-K<dir>/wake/pending` is the option `-K` (read a curl config file) with
    the file `<dir>/wake/pending`, and that file sends the request to the stub. Without the check the stub sees a
    request; with it, none."""
    cfg_dir = tmp_path / "optdir"
    if name == "bin/a2a-state":
        (cfg_dir / "sessions").mkdir(parents=True)
        (cfg_dir / "sessions" / "state").write_text(f'url = "{stub.url}/sessions/state"\n')
    else:
        (cfg_dir / "wake").mkdir(parents=True)
        (cfg_dir / "wake" / "pending").write_text(f'url = "{stub.url}/wake/pending"\n')  # for a2a-pending
        (cfg_dir / "sessions").write_text(f'url = "{stub.url}/sessions"\n')  # for a2a-register
    script = hh.plugin_file(name)
    r = hh.run_script(script, args, stdin=hh.hook_json(event), env=raw_env(hook_env, f"-K{cfg_dir}"), timeout=30)
    assert (r.returncode, r.stderr) == (0, "")
    assert (CONSTANT_LINE in r.stdout) == (name != "bin/a2a-state"), r.stdout
    assert stub.requests() == []


@pytest.mark.parametrize(("name", "args", "event"), CLAUDE_URL_CASES)
def test_an_ipv6_literal_server_url_other_than_loopback_is_refused_by_the_claude_scripts(stub, hook_env, tmp_path, name, args, event):
    """`http://[::2]:8120` is a valid URL for the schema, so the file is accepted and `a2a_url_check` of the script is
    what refuses it. The URL points at port 8120, not at the stub, so the stub could never see a request whether or not
    the guard exists. A fake `curl` first on PATH leaves a marker when it is called at all: refused means curl never
    runs."""
    marker = tmp_path / "curl-called"
    fake = hh.fake_tool(tmp_path / "fakebin", "curl", f"echo called > '{marker}'\nexit 0\n")
    env = hook_env(stub.url, client={"server_url": "http://[::2]:8120"}, PATH=hh.path_with(fake.parent))
    r = hh.run_script(hh.plugin_file(name), args, stdin=hh.hook_json(event), env=env, timeout=30)
    assert (r.returncode, r.stdout, r.stderr) == (0, "", "")
    assert not marker.exists(), "curl was called for a URL the guard should have refused"


def test_the_fake_curl_marker_does_fire_when_the_url_is_allowed(stub, hook_env, tmp_path):
    """The control for the test above: with an allowed URL the same fake curl is called, so the marker can only be absent
    because the guard refused."""
    marker = tmp_path / "curl-called"
    fake = hh.fake_tool(tmp_path / "fakebin", "curl", f"echo called > '{marker}'\nexit 0\n")
    env = hook_env(stub.url, PATH=hh.path_with(fake.parent))
    hh.run_script(hh.plugin_file("bin/a2a-pending"), [], stdin=hh.hook_json("UserPromptSubmit"), env=env, timeout=30)
    assert marker.exists()
