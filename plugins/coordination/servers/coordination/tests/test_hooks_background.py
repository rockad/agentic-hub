"""Decision Z24 (WS1b): the opt-in background listener. `A2A_LISTEN_BACKGROUND=1` (a per-job environment
variable; since WS-C there is no file source) lets a Claude session with `CLAUDE_CODE_SESSION_ATTENDED=0` run `a2a-listen` and be
registered by `a2a-register`; any other value, or none, keeps the attended guard of Z21 item 4. Stub
server, no Docker, scripts run under dash as a hook would run them.

What each test pins:

- the default is unchanged: unset, `0`, `true`, `yes`, `2`, ` 1`, `11` all keep the guard (exit 0, no
  request, a guard line in the log);
- with the setting, a background listener parks, a 200 wakes it with the same constant text and exit 2
  (Stop, UserPromptSubmit and SessionStart alike), and a 408 round loops;
- the setting has no file source: a leftover settings file, an `A2A_SETTINGS_FILE` and a `listen_background`
  key in config.json (an unknown key, so an invalid file) change nothing;
- every other guard still holds in a background session (no key, bad session id, an owner that is
  gone, a 409, the 410 notice with its marker, stderr carries only the constant lines);
- `a2a-register` registers and ends a background session only with the setting; `a2a-pending` has no
  attended guard and is unchanged.
"""

from __future__ import annotations

import pytest

pytestmark = pytest.mark.hooks

import os
import re
import signal
import subprocess
import time

from hook_config import write_raw
from hook_helpers import (
    HANDLE,
    SID,
    Reply,
    hook_env,  # noqa: F401  (fixture)
    hook_json,
    listen_reply,
    plugin_file,
    run_script,
    session_reply,
    kill_quietly,
    start_script,
    stub,  # noqa: F401  (fixture)
    wait_for,
)

BG = {"CLAUDE_CODE_SESSION_ATTENDED": "0"}
# A background listener needs a real owner pid (CLAUDE_PID): this test process stands in for `claude`.
BG_ON = {**BG, "A2A_LISTEN_BACKGROUND": "1", "CLAUDE_PID": str(os.getpid())}
BG_NO_PID = {**BG, "A2A_LISTEN_BACKGROUND": "1"}
WAKE = "[a2a] {n} pending. Call a2a_inbox.\n"
PENDING_JSON = '{"hookSpecificOutput": {"hookEventName": "UserPromptSubmit", "additionalContext": "[a2a] %s pending. Call a2a_inbox."}}'


@pytest.fixture
def listen():
    return plugin_file("bin/a2a-listen")


@pytest.fixture
def register():
    return plugin_file("bin/a2a-register")


@pytest.fixture
def pending():
    return plugin_file("bin/a2a-pending")


def stop() -> str:
    return hook_json("Stop")


def log_text(hook_env) -> str:
    log = hook_env.state / "listen.log"
    return log.read_text() if log.exists() else ""


def settings_file(hook_env, *lines: str):
    path = hook_env.tmp / "settings"
    path.write_text("".join(f"{line}\n" for line in lines))
    path.chmod(0o600)
    return path


# ============================================== the listener ======================================


@pytest.mark.parametrize("value", [None, "", "0", "true", "yes", "2", " 1", "1 ", "11", "on"], ids=lambda v: repr(v))
def test_the_guard_is_unchanged_unless_the_value_is_exactly_1(listen, stub, hook_env, value):
    stub.script("/wake/listen", listen_reply(200, "3"))
    extra = dict(BG)
    if value is not None:
        extra["A2A_LISTEN_BACKGROUND"] = value
    t0 = time.monotonic()
    r = run_script(listen, stdin=stop(), env=hook_env(stub.url, **extra))
    assert (r.returncode, r.stdout, r.stderr) == (0, "", "")
    assert time.monotonic() - t0 < 3
    assert stub.requests() == []
    assert "guard: CLAUDE_CODE_SESSION_ATTENDED=0" in log_text(hook_env)


@pytest.mark.parametrize(
    "stdin",
    [stop(), hook_json("UserPromptSubmit", prompt="hi"), hook_json("SessionStart", source="startup")],
    ids=["stop", "user-prompt-submit", "startup"],
)
def test_with_the_setting_a_background_session_is_woken_with_the_constant_text(listen, stub, hook_env, stdin):
    stub.script("/wake/listen", listen_reply(200, "3"))
    r = run_script(listen, stdin=stdin, env=hook_env(stub.url, **BG_ON))
    assert r.returncode == 2
    assert r.stderr == WAKE.format(n=3) and r.stdout == ""
    (req,) = stub.requests("/wake/listen")
    assert req.headers["authorization"] == f"Bearer {hook_env.key}"
    assert req.headers["x-coord-session"] == SID
    assert "background session: A2A_LISTEN_BACKGROUND=1" in log_text(hook_env)
    assert "guard: CLAUDE_CODE_SESSION_ATTENDED=0" not in log_text(hook_env)


def test_with_the_setting_a_background_listener_parks_until_the_wake(listen, stub, hook_env):
    """The round is held by the server (a parked request), then a 200 wakes: the listener is the
    same loop as an attended one, so a 408 round is followed by the next round."""
    stub.script("/wake/listen", listen_reply(408), Reply(200, "2", delay=1.5))
    t0 = time.monotonic()
    r = run_script(listen, stdin=stop(), env=hook_env(stub.url, client={"listen_round_s": 1}, **BG_ON))
    assert r.returncode == 2 and r.stderr == WAKE.format(n=2) and r.stdout == ""
    assert time.monotonic() - t0 >= 1.4
    assert [q.headers["x-coord-again"] for q in stub.requests("/wake/listen")] == ["1", "2"]


def test_the_setting_changes_nothing_for_an_attended_session(listen, stub, hook_env):
    stub.script("/wake/listen", listen_reply(200, "1"))
    r = run_script(listen, stdin=stop(), env=hook_env(stub.url, A2A_LISTEN_BACKGROUND="1"))
    assert r.returncode == 2 and r.stderr == WAKE.format(n=1)
    assert "background session" not in log_text(hook_env)


def test_a_leftover_settings_file_with_the_setting_is_not_read(listen, stub, hook_env):
    """Since WS-C the setting has no file source. The old settings file (named by A2A_SETTINGS_FILE, or at the
    default path under HOME) is not read: the background session keeps the attended guard."""
    stub.script("/wake/listen", listen_reply(200, "4"))
    path = settings_file(hook_env, "# background listener", "A2A_LISTEN_BACKGROUND=1")
    default = hook_env.tmp / "home" / ".config" / "a2a-coord"
    default.mkdir(parents=True)
    (default / "settings").write_text("A2A_LISTEN_BACKGROUND=1\n")
    (default / "settings").chmod(0o600)
    r = run_script(listen, stdin=stop(), env=hook_env(stub.url, A2A_SETTINGS_FILE=str(path), CLAUDE_PID=str(os.getpid()), **BG))
    assert (r.returncode, r.stdout, r.stderr) == (0, "", "")
    assert stub.requests() == []
    assert "guard: CLAUDE_CODE_SESSION_ATTENDED=0" in log_text(hook_env)


def test_a_listen_background_key_in_config_json_is_an_unknown_key_and_refuses_the_file(listen, stub, hook_env):
    """There is no file source of the setting, so a `listen_background` key is a typo of a key that does not
    exist: the file is invalid, the listener makes no request and says why in its log."""
    stub.script("/wake/listen", listen_reply(200, "4"))
    env = hook_env(stub.url, CLAUDE_PID=str(os.getpid()), **BG)
    write_raw(hook_env.config, '{"client": {"listen_background": true}}')
    r = run_script(listen, stdin=stop(), env=env)
    assert (r.returncode, r.stdout, r.stderr) == (0, "", "")
    assert stub.requests() == []
    assert "config.json is invalid" in log_text(hook_env)


def test_the_variable_is_per_job_the_environment_is_the_only_source(listen, stub, hook_env):
    """The setting still works from the environment (the per-job route, claude --bg --settings): with
    exactly 1 the session is woken, with a leftover settings file saying 0 the file changes nothing."""
    stub.script("/wake/listen", listen_reply(200, "4"))
    path = settings_file(hook_env, "A2A_LISTEN_BACKGROUND=0")
    r = run_script(listen, stdin=stop(), env=hook_env(stub.url, A2A_SETTINGS_FILE=str(path), **BG_ON))
    assert r.returncode == 2 and r.stderr == WAKE.format(n=4)


# ---- every other guard still holds in a background session ------------------------------------


BYPASS_LINE = "background session: A2A_LISTEN_BACKGROUND=1, the attended guard does not apply"


@pytest.mark.parametrize(
    ("stdin", "harness", "guard_line"),
    [
        (hook_json("Stop", sid="bad id!"), {}, "guard: session_id missing or fails"),
        (hook_json("SessionEnd"), {}, "guard: event is not Stop, UserPromptSubmit or SessionStart"),
        (hook_json("SessionStart", source="compact"), {}, "guard: SessionStart source is not startup, resume or clear"),
        (stop(), {"key_file": "/nonexistent/key"}, "no usable API key in the key file"),
    ],
    ids=["bad-session-id", "wrong-event", "compact", "no-key"],
)
def test_the_other_guards_still_apply_with_the_setting(listen, stub, hook_env, stdin, harness, guard_line):
    """The log shows that the attended guard was passed (the bypass line) and that the named guard,
    not the old attended one, ended the run: with the old scripts this fails on the bypass line."""
    stub.script("/wake/listen", listen_reply(200, "1"))
    r = run_script(listen, stdin=stdin, env=hook_env(stub.url, harness=harness, **BG_ON))
    assert (r.returncode, r.stdout, r.stderr) == (0, "", "")
    log = log_text(hook_env)
    assert BYPASS_LINE in log and guard_line in log
    assert "guard: CLAUDE_CODE_SESSION_ATTENDED=0" not in log
    assert stub.requests() == []


def test_a_gone_owner_ends_a_background_listener_without_a_request(listen, stub, hook_env):
    dead = subprocess.Popen(["sleep", "600"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    dead.kill()
    dead.wait()
    stub.script("/wake/listen", listen_reply(200, "1"))
    r = run_script(listen, stdin=stop(), env=hook_env(stub.url, **{**BG_ON, "A2A_OWNER_PID": str(dead.pid)}))
    assert r.returncode == 0 and r.stdout == "" and r.stderr == ""
    assert stub.requests("/wake/listen") == []
    log = log_text(hook_env)
    assert BYPASS_LINE in log and f"owner {dead.pid} is not alive at start" in log


def test_the_owner_dying_while_a_background_listener_is_parked_ends_it_and_posts_the_end(listen, stub, hook_env):
    """A killed `claude` (CLAUDE_PID) ends the background listener within a few ticks: this is what
    the numeric-CLAUDE_PID requirement buys."""
    parent = subprocess.Popen(["sleep", "600"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    stub.script("/wake/listen", Reply(408, "", delay=60.0))
    stub.script("/sessions/end", Reply(200, "{}"))
    env = hook_env(stub.url, client={"listen_round_s": 900}, **{**BG_ON, "CLAUDE_PID": str(parent.pid)})
    proc = start_script(listen, stdin=stop(), env=env)
    try:
        wait_for(lambda: stub.requests("/wake/listen"), 10, "the background listener to park")
        t0 = time.monotonic()
        parent.send_signal(signal.SIGKILL)
        parent.wait()
        out, err = proc.communicate(timeout=10)
        took = time.monotonic() - t0
    finally:
        kill_quietly(proc)
        parent.kill()
    assert proc.returncode == 0 and out == "" and err == ""
    assert took < 4.5
    assert len(stub.requests("/sessions/end")) == 1
    assert f"owner {parent.pid} gone while parked" in log_text(hook_env)


NO_OWNER_LINE = "guard: A2A_LISTEN_BACKGROUND=1 but no numeric CLAUDE_PID or A2A_OWNER_PID in a background session, exit 0"


@pytest.mark.parametrize("pid", [None, "", "abc", "0", "1", "12x", "-5"], ids=lambda v: repr(v))
def test_a_background_session_without_a_real_owner_pid_gets_no_listener(listen, stub, hook_env, pid):
    """No CLAUDE_PID (or one that is not a pid above 1) means the owner would be the hook's sh parent,
    which outlives a killed `claude`: no listener at all, a constant log line, exit 0."""
    stub.script("/wake/listen", listen_reply(200, "3"))
    extra = dict(BG_NO_PID)
    if pid is not None:
        extra["CLAUDE_PID"] = pid
    r = run_script(listen, stdin=stop(), env=hook_env(stub.url, **extra))
    assert (r.returncode, r.stdout, r.stderr) == (0, "", "")
    assert stub.requests() == []
    log = log_text(hook_env)
    assert NO_OWNER_LINE in log and BYPASS_LINE not in log


def test_an_explicit_a2a_owner_pid_also_satisfies_the_background_owner_rule(listen, stub, hook_env):
    stub.script("/wake/listen", listen_reply(200, "3"))
    r = run_script(listen, stdin=stop(), env=hook_env(stub.url, A2A_OWNER_PID=str(os.getpid()), **BG_NO_PID))
    assert r.returncode == 2 and r.stderr == WAKE.format(n=3)


def test_the_no_owner_rule_does_not_touch_an_attended_session(listen, stub, hook_env):
    """Attended sessions keep the PPID fallback of section 4: no CLAUDE_PID is fine there."""
    stub.script("/wake/listen", listen_reply(200, "3"))
    r = run_script(listen, stdin=stop(), env=hook_env(stub.url, A2A_LISTEN_BACKGROUND="1"))
    assert r.returncode == 2 and r.stderr == WAKE.format(n=3)


def test_the_unset_path_log_line_is_exactly_the_old_one(listen, stub, hook_env):
    """Byte-for-byte: the one log line of an unset-setting background run is the pre-Z24 line."""
    r = run_script(listen, stdin=stop(), env=hook_env(stub.url, **BG))
    assert (r.returncode, r.stdout, r.stderr) == (0, "", "")
    (line,) = log_text(hook_env).splitlines()
    assert re.fullmatch(
        r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ pid=\d+ sid=3f2a9c1d guard: CLAUDE_CODE_SESSION_ATTENDED=0 \(a non-interactive or background session\), exit 0",
        line,
    )


def test_a_409_ends_a_background_listener_silently(listen, stub, hook_env):
    stub.script("/wake/listen", listen_reply(409))
    r = run_script(listen, stdin=stop(), env=hook_env(stub.url, **BG_ON))
    assert (r.returncode, r.stdout, r.stderr) == (0, "", "")
    assert len(stub.requests("/wake/listen")) == 1


def test_a_401_gives_the_constant_notice_once_in_a_background_session_too(listen, stub, hook_env):
    stub.script("/wake/listen", listen_reply(401))
    first = run_script(listen, stdin=stop(), env=hook_env(stub.url, **BG_ON))
    second = run_script(listen, stdin=stop(), env=hook_env(stub.url, **BG_ON))
    assert first.returncode == 2
    assert first.stderr == "[a2a] wake listener stopped: the server answered 401. Check the coordination server and the API key.\n"
    assert (second.returncode, second.stderr) == (0, "")
    assert (hook_env.state / f"notice-{SID}").exists()


def test_an_unwritable_log_puts_no_shell_error_into_the_wake_text_of_a_background_session(listen, stub, hook_env):
    stub.script("/wake/listen", listen_reply(200, "2"))
    hook_env.state.mkdir(mode=0o700, parents=True)
    (hook_env.state / "listen.log").mkdir()  # a directory where the log file should be: every write fails
    r = run_script(listen, stdin=stop(), env=hook_env(stub.url, **BG_ON))
    assert r.returncode == 2 and r.stderr == WAKE.format(n=2) and r.stdout == ""


# ============================================== register and pending ==============================


@pytest.mark.parametrize("value", [None, "0", "true", "yes", "11", ""], ids=lambda v: repr(v))
def test_register_does_nothing_for_a_background_session_unless_the_value_is_exactly_1(register, stub, hook_env, value):
    stub.script("/sessions", session_reply())
    stub.script("/sessions/end", Reply(200, "{}"))
    extra = dict(BG)
    if value is not None:
        extra["A2A_LISTEN_BACKGROUND"] = value
    env = hook_env(stub.url, **extra)
    for mode, event in (("start", "SessionStart"), ("end", "SessionEnd")):
        r = run_script(register, [mode], stdin=hook_json(event), env=env)
        assert (r.returncode, r.stdout, r.stderr) == (0, "", "")
    assert stub.requests() == []
    assert not hook_env.state.exists()


def test_register_registers_and_ends_a_background_session_with_the_setting(register, stub, hook_env):
    stub.script("/sessions", session_reply())
    stub.script("/sessions/end", Reply(200, "{}"))
    env = hook_env(stub.url, **BG_ON)
    start = run_script(register, ["start"], stdin=hook_json("SessionStart", session_title="agents-52"), env=env)
    assert start.returncode == 0 and start.stderr == ""
    assert HANDLE in start.stdout and "Call a2a_hello with it" in start.stdout
    end = run_script(register, ["end"], stdin=hook_json("SessionEnd"), env=env)
    assert (end.returncode, end.stdout, end.stderr) == (0, "", "")
    assert len(stub.requests("/sessions")) == 1 and len(stub.requests("/sessions/end")) == 1
    assert (hook_env.state / f"notice-{SID}").exists(), "the end marker, so the listener leaves silently"


def test_register_does_not_take_the_setting_from_a_leftover_settings_file(register, stub, hook_env):
    """The old test read the setting from the settings file; the file is gone as a source (WS-C)."""
    stub.script("/sessions", session_reply())
    path = settings_file(hook_env, "A2A_LISTEN_BACKGROUND=1")
    r = run_script(register, ["start"], stdin=hook_json("SessionStart"), env=hook_env(stub.url, A2A_SETTINGS_FILE=str(path), **BG))
    assert (r.returncode, r.stdout, r.stderr) == (0, "", "")
    assert stub.requests() == []


def test_pending_has_no_attended_guard_with_or_without_the_setting(pending, stub, hook_env):
    stub.script("/wake/pending", Reply(200, PENDING_JSON % 2))
    for extra in (BG, BG_ON):
        r = run_script(pending, [], stdin=hook_json("UserPromptSubmit"), env=hook_env(stub.url, **extra))
        assert r.returncode == 0 and r.stderr == ""
        assert r.stdout == PENDING_JSON % 2 + "\n"
    assert len(stub.requests("/wake/pending")) == 2
