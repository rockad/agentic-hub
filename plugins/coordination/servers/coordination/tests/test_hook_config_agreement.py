"""WS-C: the jq validator of the shell and the Python reference validator say the same about the same file.

The hooks cannot import Python, so `bin/a2a-lib.sh` carries a jq program (`a2a_validate_config`, and the same
checks inside `a2a_load_config`) that mirrors `coordination.configfile.validate`. Two implementations of one rule
drift, so this corpus runs the same documents through both and requires:

- the same verdict, valid or not;
- the same first problem: the same key (or section, or harness) is named first, so the doctor and the CLI
  point a person at the same line;
- the verdict the corpus says the document deserves (each entry states it), so a pair that drifts together is
  caught too.

The corpus is text, not Python objects, so bad JSON and odd documents (duplicate keys, huge numbers, an empty
file, a top level that is not an object) go through the same two doors. Not in the corpus on purpose: two things
reported as bugs of the jq reader instead of being locked in here:

- the numbers jq 1.8 reads and the Python parser refuses (`099`, `+1`, `.5`, `1.`, `nan`);
- a SECOND JSON value in the config file: `input as $cfg | input as $sch` (bin/a2a-lib.sh, the jq program) reads
  it as the schema, so `{"client": {"nope": 1}} {"keys": [{"key": "client.nope", "type": "int"}], ...}` is valid
  to the hooks and the doctor and invalid to Python.
"""

from __future__ import annotations

import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest
from conftest import PLUGIN_DIR
from hook_config import needs_plugin_tree, write_raw

from coordination import configfile as cf

pytestmark = [pytest.mark.hooks, needs_plugin_tree]

BIN = PLUGIN_DIR / "bin"
LIB = BIN / "a2a-lib.sh"
DASH = shutil.which("dash") or "/bin/sh"


def doc(**sections: object) -> str:
    return json.dumps(sections)


def client(**keys: object) -> str:
    return doc(client=keys)


def server(**keys: object) -> str:
    return doc(server=keys)


def harness(name: str, **keys: object) -> str:
    return doc(harnesses={name: keys})


# (id, text, valid). Valid documents first, then one entry per rule that refuses a file.
CORPUS: list[tuple[str, str, bool]] = [
    # ---- valid
    ("empty-object", "{}", True),
    ("whitespace-around", "  \n {} \n\n", True),
    ("empty-sections", doc(server={}, client={}, harnesses={}), True),
    ("https-url", client(server_url="https://coord.example.org"), True),
    ("loopback-url-with-port", client(server_url="http://127.0.0.1:8120"), True),
    ("ipv6-loopback-url", client(server_url="http://[::1]:8120"), True),
    ("url-with-trailing-slash", client(server_url="http://localhost:8120/"), True),
    ("card-and-key-file", harness("claude-code", card="claude-code@box", key_file="/home/user/.config/a2a-coord/keys/claude.key"), True),
    ("both-harnesses", doc(harnesses={"claude-code": {"card": "claude-code@box"}, "antigravity": {"card": "antigravity@box"}}), True),
    ("float-timeout", client(pending_connect_timeout_s=0.5, pending_max_time_s=1.5), True),
    ("whole-number-as-float", client(listen_round_s=900.0), True),
    ("lower-bound", client(listen_round_s=1, listen_poll_s=1), True),
    ("upper-bound", client(listen_round_s=900, listen_poll_s=60), True),
    ("zero-allowed-where-min-is-zero", client(listen_retry_410_s=0), True),
    ("harness-overrides-a-client-key", harness("claude-code", listen_round_s=5), True),
    ("agy-only-keys", harness("antigravity", listen_max_s=0, listen_safety_cap_s=60, max_time_s=3), True),
    ("max-equals-cap", harness("antigravity", listen_max_s=100, listen_safety_cap_s=100), True),
    ("bool-key", server(allow_writes=True), True),
    ("enum-key", server(env="live", log_level="warning"), True),
    ("list-key", server(allowed_hosts=["a.example", "b.example"]), True),
    ("cidr-list", server(trusted_proxy_ips=["10.0.0.0/8", "::1", "192.168.1.5"]), True),
    ("nullable-null", server(public_listen=None), True),
    ("text-of-512-bytes", harness("claude-code", key_file="/" + "k" * 511), True),
    ("unicode-text", harness("claude-code", key_file="/home/üser/key"), True),
    ("duplicate-key-last-wins-valid", '{"client": {"listen_round_s": 0, "listen_round_s": 5}}', True),
    ("wait-equals-max", server(wait_default_s=55, max_wait_s=55), True),
    # ---- not JSON, not an object
    ("truncated-json", '{"client": {"listen_round_s": ', False),
    ("trailing-comma", '{"client": {"listen_round_s": 5,}}', False),
    # a second JSON value must not be read as the schema by the jq program (it once was)
    ("two-documents", '{"client": {"nope": 1}} {"keys": [{"key": "client.nope", "type": "int"}], "harnesses": ["claude-code"]}', False),
    ("two-valid-documents", "{} {}", False),
    ("single-quotes", "{'client': {}}", False),
    ("empty-file", "", False),
    ("only-whitespace", "  \n", False),
    ("top-level-null", "null", False),
    ("top-level-array", "[]", False),
    ("top-level-string", '"client"', False),
    ("top-level-number", "1", False),
    ("top-level-true", "true", False),
    # ---- sections and shape
    ("unknown-section", doc(extra={}), False),
    ("unknown-section-after-valid", doc(client={"listen_round_s": 5}, extra=1), False),
    ("client-is-a-list", doc(client=[]), False),
    ("server-is-a-string", doc(server="x"), False),
    ("harnesses-is-a-list", doc(harnesses=[]), False),
    ("harness-body-is-a-string", doc(harnesses={"claude-code": "x"}), False),
    ("unknown-harness", doc(harnesses={"opencode": {}}), False),
    # ---- keys
    ("unknown-client-key", client(nope=1), False),
    ("unknown-server-key", server(nope=1), False),
    ("dotted-key-name", client(**{"a.b": 1}), False),
    ("empty-key-name", '{"client": {"": 1}}', False),
    ("unknown-harness-key", harness("claude-code", nope=1), False),
    ("agy-only-key-under-claude-code", harness("claude-code", listen_max_s=5), False),
    ("agy-only-timeout-under-claude-code", harness("claude-code", pending_connect_timeout_s=0.5), False),
    ("server-key-under-a-harness", harness("antigravity", allow_writes=True), False),
    # ---- types
    ("string-for-int", client(listen_round_s="5"), False),
    ("bool-for-int", client(listen_round_s=True), False),
    ("null-for-int", client(listen_round_s=None), False),
    ("list-for-int", client(listen_round_s=[5]), False),
    ("fraction-for-int", client(listen_poll_s=1.5), False),
    ("int-for-string", harness("claude-code", card=5), False),
    ("int-for-bool", server(allow_writes=1), False),
    ("string-for-bool", server(allow_writes="true"), False),
    ("string-for-list", server(allowed_hosts="a.example"), False),
    ("list-of-ints", server(allowed_hosts=[1]), False),
    ("list-with-empty-string", server(allowed_hosts=["a.example", ""]), False),
    ("list-with-blank-string", server(allowed_hosts=["  "]), False),
    ("bad-cidr", server(trusted_proxy_ips=["10.0.0.0/33"]), False),
    ("not-an-address", server(trusted_proxy_ips=["not-an-ip"]), False),
    ("bad-enum", server(env="staging"), False),
    ("enum-not-a-string", server(env=1), False),
    ("null-for-nullable-text", harness("claude-code", key_file=None), True),
    ("null-for-non-nullable-url", client(server_url=None), False),
    # ---- bounds
    ("below-min", client(listen_round_s=0), False),
    ("above-max", client(listen_round_s=901), False),
    ("negative", client(listen_poll_s=-1), False),
    ("float-below-min", client(pending_connect_timeout_s=0.09), False),
    ("float-above-max", client(pending_max_time_s=4.01), False),
    ("huge-number", '{"client": {"listen_round_s": 1e999}}', False),
    ("very-large-integer", '{"client": {"listen_round_s": 123456789012345678901234567890}}', False),
    ("agy-below-min", harness("antigravity", max_time_s=0.1), False),
    ("duplicate-key-last-wins-invalid", '{"client": {"listen_round_s": 5, "listen_round_s": 0}}', False),
    # ---- text
    ("url-ftp", client(server_url="ftp://127.0.0.1"), False),
    ("url-no-scheme", client(server_url="127.0.0.1:8120"), False),
    ("url-empty-host", client(server_url="http://"), False),
    ("url-with-space", client(server_url="http://127.0.0.1 :8120"), False),
    ("url-with-query-characters", client(server_url="http://127.0.0.1:8120/?a=b&c=d"), False),
    ("url-empty", client(server_url=""), False),
    ("card-uppercase", harness("claude-code", card="Claude@Box"), False),
    ("card-without-host", harness("claude-code", card="claude-code"), False),
    ("control-character", harness("claude-code", key_file="/k\u0001ey"), False),
    ("newline-in-text", harness("claude-code", key_file="/k\ney"), False),
    ("text-of-513-bytes", harness("claude-code", key_file="/" + "k" * 512), False),
    # ---- the cross-key constraint
    ("max-above-cap", harness("antigravity", listen_max_s=900, listen_safety_cap_s=100), False),
    ("wait-above-max", server(wait_default_s=56, max_wait_s=55), False),
    ("data-above-part", server(max_data_bytes=262144, max_part_bytes=1024), False),
    # ---- several problems: the order of the first
    ("section-before-key", doc(extra={}, client={"nope": 1}), False),
    ("key-before-bounds", doc(client={"nope": 1, "listen_round_s": 0}), False),
    ("bounds-in-two-sections", doc(server={"max_wait_s": 0}, client={"listen_round_s": 0}), False),
]


def first_key(problem: str) -> str:
    """The thing a problem line names first: `client.nope: unknown key` -> client.nope; `unknown section 'x' (...)`
    -> unknown section 'x'."""
    m = re.match(r"^([A-Za-z0-9_.\-]+): ", problem)
    return m.group(1) if m else problem.split(" (", 1)[0]


def shell_problems(path: Path) -> tuple[int, list[str]]:
    res = subprocess.run(
        [DASH, "-c", f'. "{LIB}"; a2a_validate_config "{path}" "{BIN}"'],
        capture_output=True, text=True, check=False, timeout=30,
    )
    assert res.stderr == "", res.stderr
    return res.returncode, [line for line in res.stdout.splitlines() if line]


def python_problems(text: str) -> list[str]:
    try:
        data = json.loads(text)
    except ValueError:
        return ["not valid JSON"]
    return cf.validate(data)


@pytest.fixture(scope="module", autouse=True)
def need_jq() -> None:
    assert shutil.which("jq") is not None, "jq is not installed: the agreement tests need it"
    assert LIB.is_file(), f"{LIB} is missing"


def test_the_corpus_is_big_enough_and_mixed():
    ids = [c[0] for c in CORPUS]
    assert len(ids) == len(set(ids)), "an id appears twice"
    assert len(CORPUS) >= 40
    assert sum(1 for c in CORPUS if c[2]) >= 15 and sum(1 for c in CORPUS if not c[2]) >= 40


@pytest.mark.parametrize(("case", "text", "valid"), CORPUS, ids=[c[0] for c in CORPUS])
def test_the_shell_and_the_python_validator_agree(tmp_path, case, text, valid):
    path = write_raw(tmp_path / "config.json", text)
    code, shell = shell_problems(path)
    py = python_problems(text)
    assert (code == 0) == (not shell), (code, shell)
    assert (not shell) == (not py), f"verdicts differ: shell {shell} python {py}"
    assert (not py) == valid, f"the corpus says valid={valid}: shell {shell} python {py}"
    if py:
        assert first_key(shell[0]) == first_key(py[0]), f"first problem differs: shell {shell[0]!r} python {py[0]!r}"


# Only the wording of the number differs for a number beyond float range (`1E+999 is outside 1..900` against
# `expected a whole number, got Infinity`): the key and the verdict agree, which the test above checks.
SAME_LINES = [c for c in CORPUS if not c[2] and c[0] != "huge-number"]


@pytest.mark.parametrize(("case", "text", "valid"), SAME_LINES, ids=[c[0] for c in SAME_LINES])
def test_the_problem_lists_agree_line_for_line(tmp_path, case, text, valid):
    """Stronger than the first problem: the doctor and `a2a-config validate` print the same lines."""
    path = write_raw(tmp_path / "config.json", text)
    _, shell = shell_problems(path)
    assert shell == python_problems(text)


def test_the_loader_refuses_exactly_what_the_validator_refuses(tmp_path):
    """`a2a_load_config` and `a2a_validate_config` are the same checks: a hook never loads a file the doctor fails."""
    for case, text, valid in CORPUS:
        path = write_raw(tmp_path / f"{case}.json", text)
        res = subprocess.run(
            [DASH, "-c", f'. "{LIB}"; A2A_CONFIG_FILE="{path}"; export A2A_CONFIG_FILE; a2a_load_config claude-code "{BIN}"'],
            capture_output=True, text=True, check=False, timeout=30,
        )
        assert (res.returncode == 0) == valid, (case, res.returncode)
        assert res.stdout == "" and res.stderr == ""
