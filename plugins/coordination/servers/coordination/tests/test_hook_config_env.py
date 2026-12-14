"""WS-C: what the environment can and cannot do to a hook (docs/specs/config.md section 4).

The only variables a hook reads are the bootstrap ones (`A2A_CONFIG_FILE`, `A2A_STATE_DIR`, `A2A_PROC_DIR`), the
per-job one (`A2A_OWNER_PID`; `A2A_LISTEN_BACKGROUND` is ignored since Z39) and the test seams. Every other
`A2A_*` variable is ignored, and the doctor lists it with the config.json key it maps to. These tests run the hooks
with a decoy server in the old variables and require:

- an unmarked `A2A_SERVER_URL` (and the `A2A_C_SERVER_URL` a caller could try to inject) never gets a request: the
  config file's server does;
- an old key-file or card variable changes neither the key sent nor the card registered;
- an old listener tunable (`A2A_ROUND_S`, `A2A_LISTEN_MAX_S`, ...) changes nothing the listener does;
- the two per-job variables still work, and still only in the exact form;
- the security keys of the schema (`client.server_url`, `harnesses.<h>.key_file`, `listen_max_s`,
  `listen_safety_cap_s`) are file-only: every one is `class: file-only` in the schema, and `a2a_load_config`
  holds the file's value however the environment is set.
"""


from __future__ import annotations

import json
import os
import subprocess
import time
from dataclasses import dataclass

import agy_hook_helpers as agy
import hook_helpers as hh
import pytest
from conftest import PLUGIN_DIR
from hook_config import needs_plugin_tree, write_config
from hook_helpers import Reply, hook_json, listen_reply, session_reply

from coordination import configfile as cf

pytestmark = [pytest.mark.hooks, needs_plugin_tree]

BIN = PLUGIN_DIR / "bin"
LIB = BIN / "a2a-lib.sh"
# Built at run time from parts, as the other tests build their keys, so no secret-shaped literal sits in the source.
DECOY_KEY = "-".join(["a2ak_test_decoy000_DECOY", "KEY", "THAT", "MUST", "NEVER", "BE", "SENT"])


@dataclass(frozen=True)
class Net:
    """A hook that calls the server."""

    id: str
    script: str
    harness: str
    args: tuple[str, ...]
    stdin: str


NET = [
    Net("register-start", "a2a-register", "claude-code", ("start",), hook_json("SessionStart", source="startup")),
    Net("register-end", "a2a-register", "claude-code", ("end",), hook_json("SessionEnd")),
    Net("pending", "a2a-pending", "claude-code", (), hook_json("UserPromptSubmit", prompt="hello")),
    Net("listen", "a2a-listen", "claude-code", (), hook_json("Stop")),
    Net("agy-session", "a2a-agy-session", "antigravity", (), agy.hook_input(event="SessionStart")),
    Net("agy-pending", "a2a-agy-pending", "antigravity", (), agy.hook_input()),
    Net("agy-listen", "a2a-agy-listen", "antigravity", (agy.CONV,), ""),
    Net("state-working", "a2a-state", "claude-code", ("working",), hook_json("UserPromptSubmit", prompt="hello")),
    Net("state-idle", "a2a-state", "claude-code", ("idle",), hook_json("Stop")),
]


@pytest.fixture
def decoy():
    hh.need_tools()
    server = hh.StubServer()
    try:
        yield server
    finally:
        server.close()


@pytest.fixture
def world(tmp_path):
    (tmp_path / "home").mkdir()
    key_file, key = hh.make_key_file(tmp_path)
    return tmp_path, key_file, key


def env_of(net: Net, world, url: str, **extra: str) -> dict[str, str]:
    tmp, key_file, _ = world
    env = hh.base_env(tmp, url, key_file, harness_name=net.harness, client={"listen_round_s": 1}, **extra)
    if net.harness == "antigravity":
        env.pop("CLAUDE_CODE_SESSION_ATTENDED", None)
    return env


def script_all(stub) -> None:
    """Every path answers, so a hook that gets that far finishes fast: the listeners are woken at once."""
    stub.script("/sessions", session_reply())
    stub.script("/sessions/end", Reply(200, "{}"))
    stub.script("/sessions/state", Reply(200, "{}"))
    stub.script("/wake/listen", listen_reply(200, "1"))
    stub.script("/wake/pending", Reply(200, "0"))


def go(net: Net, env: dict[str, str]):
    return hh.run_script(hh.plugin_file(f"bin/{net.script}"), net.args, stdin=net.stdin, env=env, timeout=30)


# ---- a decoy server in the old variables ---------------------------------------------------------


@pytest.mark.parametrize("net", NET, ids=lambda n: n.id)
@pytest.mark.parametrize("name", ["A2A_SERVER_URL", "A2A_C_SERVER_URL", "A2A_C_H_SERVER_URL"])
def test_a_server_url_variable_is_ignored_the_file_names_the_server(net, name, stub, decoy, world):
    script_all(stub)
    script_all(decoy)
    env = env_of(net, world, stub.url, **{name: decoy.url})
    go(net, env)
    assert decoy.requests() == [], f"{net.id}: {name} reached the decoy server"
    assert stub.requests(), f"{net.id}: the server of config.json got no request, the hook never ran"


@pytest.mark.parametrize("net", NET, ids=lambda n: n.id)
@pytest.mark.parametrize("name", ["A2A_KEY_FILE", "A2A_AGY_KEY_FILE", "A2A_C_KEY_FILE", "A2A_API_KEY"])
def test_a_key_variable_is_ignored_the_key_of_the_file_is_sent(net, name, stub, world):
    script_all(stub)
    tmp, _, key = world
    decoy_file = tmp / "decoy.key"
    decoy_file.write_text(DECOY_KEY + "\n")
    decoy_file.chmod(0o600)
    env = env_of(net, world, stub.url, **{name: DECOY_KEY if name == "A2A_API_KEY" else str(decoy_file)})
    go(net, env)
    sent = stub.requests()
    assert sent, f"{net.id}: no request"
    for req in sent:
        assert req.headers["authorization"] == f"Bearer {key}"
        assert DECOY_KEY not in json.dumps(req.headers)


@pytest.mark.parametrize("name", ["A2A_CARD", "A2A_AGY_CARD", "A2A_C_CARD", "A2A_C_H_CARD"])
def test_a_card_variable_is_ignored_the_card_of_the_file_is_registered(name, stub, world):
    script_all(stub)
    net = NET[0]
    go(net, env_of(net, world, stub.url, **{name: "evil@host"}))
    (req,) = stub.requests("/sessions")
    assert json.loads(req.body)["card"] == hh.CARD


# ---- the old listener tunables -------------------------------------------------------------------


@pytest.mark.parametrize("name", ["A2A_ROUND_S", "A2A_C_LISTEN_ROUND_S", "A2A_POLL_S", "A2A_BACKOFF_MAX_S"])
def test_a_listener_tunable_variable_changes_nothing_the_claude_listener_does(name, stub, world):
    script_all(stub)
    net = next(n for n in NET if n.id == "listen")
    tmp, key_file, _ = world
    env = hh.base_env(tmp, stub.url, key_file, **{name: "7"})  # the file keeps the default round of 900 s
    go(net, env)
    (req,) = stub.requests("/wake/listen")
    assert req.headers["x-coord-wait"] == "900", f"{name} changed the round the listener asked for"


@pytest.mark.parametrize("name", ["A2A_LISTEN_MAX_S", "A2A_C_LISTEN_MAX_S", "A2A_LISTEN_SAFETY_CAP_S"])
def test_an_old_lifetime_variable_does_not_expire_the_agy_listener(name, stub, world):
    """With the old A2A_LISTEN_MAX_S=1 honoured the listener would print the expiry line after about a second; the
    file says 0 (no printed expiry), so it keeps listening and the wake that comes after three empty rounds (408, 0.8 s each) arrives."""
    stub.script("/wake/listen", *[Reply(408, delay=0.8)] * 3, listen_reply(200, "2"))
    net = next(n for n in NET if n.id == "agy-listen")
    env = env_of(net, world, stub.url, **{name: "1" if "MAX" in name else "60"})
    t0 = time.monotonic()
    res = go(net, env)
    assert res.stdout == "[a2a] 2 pending. Call a2a_inbox. Then re-arm the listener.\n", res.stdout
    assert time.monotonic() - t0 >= 2.0, "the three empty rounds did not happen"
    log = (world[0] / "state" / "agy-listen.log").read_text()
    assert "max=0s" in log and "safety=604800s" in log, log


# ---- the per-job variable A2A_OWNER_PID is still honoured (A2A_LISTEN_BACKGROUND is not, Z39) ---------------------------------------------------

BG = {"CLAUDE_CODE_SESSION_ATTENDED": "0"}


def test_a_background_session_with_an_owner_pid_registers_and_listens_without_a_variable(stub, world):
    """Decision Z39: no A2A_LISTEN_BACKGROUND is needed (nor read); the owner pid is."""
    script_all(stub)
    reg, lis = NET[0], NET[3]
    owner = {"A2A_OWNER_PID": str(os.getpid())}
    start = go(reg, env_of(reg, world, stub.url, **BG, **owner))
    assert hh.HANDLE in start.stdout
    wake = go(lis, env_of(lis, world, stub.url, **BG, **owner))
    assert wake.returncode == 2 and wake.stderr == "[a2a] 1 pending. Call a2a_inbox.\n"
    assert stub.requests("/sessions") and stub.requests("/wake/listen")


@pytest.mark.parametrize("value", ["0", "1", "true", ""], ids=lambda v: repr(v))
def test_a2a_listen_background_has_no_effect_any_more(value, stub, world):
    script_all(stub)
    for net in (NET[0], NET[3]):
        res = go(net, env_of(net, world, stub.url, **BG, A2A_LISTEN_BACKGROUND=value, A2A_OWNER_PID=str(os.getpid())))
        assert res.returncode in (0, 2)
    assert stub.requests("/sessions") and stub.requests("/wake/listen")


def test_a2a_owner_pid_is_still_the_pid_whose_death_ends_a_background_listener(stub, world):
    script_all(stub)
    gone = subprocess.Popen(["sleep", "600"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    gone.kill()
    gone.wait()
    lis = NET[3]
    res = go(lis, env_of(lis, world, stub.url, **BG, A2A_OWNER_PID=str(gone.pid)))
    assert (res.returncode, res.stdout, res.stderr) == (0, "", "")
    assert stub.requests("/wake/listen") == [], "a gone owner ends the listener before any request"


def test_a_background_listener_needs_a_numeric_owner_pid_above_1(stub, world):
    script_all(stub)
    lis = NET[3]
    for pid in ("", "abc", "1", "0"):
        res = go(lis, env_of(lis, world, stub.url, **BG, A2A_OWNER_PID=pid))
        assert (res.returncode, res.stdout, res.stderr) == (0, "", ""), pid
    assert stub.requests() == []


# ---- the security keys are file-only -------------------------------------------------------------


def test_every_security_key_of_the_schema_is_file_only():
    raw = json.loads((PLUGIN_DIR / "servers" / "coordination" / "src" / "coordination" / "config_schema.json").read_text())
    secure = [k for k in raw["keys"] if k.get("security")]
    assert {k["key"] for k in secure} >= {
        "client.server_url",
        "harness.key_file",
        "harness.listen_max_s",
        "harness.listen_safety_cap_s",
    }
    assert [k["key"] for k in secure if k["class"] != "file-only"] == []


POISON = {
    "A2A_SERVER_URL": "http://127.0.0.1:9",
    "A2A_C_SERVER_URL": "http://127.0.0.1:9",
    "A2A_C_H_SERVER_URL": "http://127.0.0.1:9",
    "A2A_KEY_FILE": "/poison/key",
    "A2A_AGY_KEY_FILE": "/poison/key",
    "A2A_C_KEY_FILE": "/poison/key",
    "A2A_LISTEN_MAX_S": "5",
    "A2A_C_LISTEN_MAX_S": "5",
    "A2A_LISTEN_SAFETY_CAP_S": "61",
    "A2A_C_LISTEN_SAFETY_CAP_S": "61",
    "A2A_CARD": "evil@host",
    "A2A_C_CARD": "evil@host",
    "A2A_ROUND_S": "3",
    "A2A_C_LISTEN_ROUND_S": "3",
}


@pytest.mark.parametrize("harness", ["claude-code", "antigravity"])
def test_a_poisoned_environment_leaves_the_values_of_the_file(harness, tmp_path):
    body = {"card": f"{harness}@box", "key_file": "/file/key"}
    if harness == "antigravity":
        body.update(listen_max_s=100, listen_safety_cap_s=200)
    path = write_config(tmp_path / "c.json", client={"server_url": "http://127.0.0.1:8120", "listen_round_s": 11}, harnesses={harness: body})
    names = ("SERVER_URL", "KEY_FILE", "CARD", "LISTEN_ROUND_S", "LISTEN_MAX_S", "LISTEN_SAFETY_CAP_S")
    show = "".join(f'printf "%s=%s\\n" {n} "${{A2A_C_{n}:-}}"; ' for n in names)
    env = {"PATH": os.environ["PATH"], "HOME": str(tmp_path), "A2A_CONFIG_FILE": str(path), **POISON}
    res = subprocess.run(
        [hh.DASH, "-c", f'. "{LIB}"; a2a_load_config {harness} "{BIN}" || exit 9; {show}'],
        capture_output=True, text=True, env=env, check=False, timeout=30,
    )
    assert res.returncode == 0 and res.stderr == "", (res.returncode, res.stderr)
    got = dict(line.split("=", 1) for line in res.stdout.splitlines())
    assert got["SERVER_URL"] == "http://127.0.0.1:8120"
    assert got["KEY_FILE"] == "/file/key" and got["CARD"] == f"{harness}@box"
    assert got["LISTEN_ROUND_S"] == "11"
    if harness == "antigravity":
        assert (got["LISTEN_MAX_S"], got["LISTEN_SAFETY_CAP_S"]) == ("100", "200")
    # (claude-code has no lifetime key: a caller's A2A_C_LISTEN_MAX_S is not overwritten, and no claude-code hook reads it)
    # the Python reference agrees: the same environment changes no effective value of the file
    eff = cf.effective(json.loads(path.read_text()), POISON, harness=harness)
    assert all(e.source != "env" for e in eff.values()), [k for k, e in eff.items() if e.source == "env"]
    assert eff["client.server_url"].value == "http://127.0.0.1:8120"
    assert eff["harness.key_file"].value == "/file/key"
