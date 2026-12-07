"""Decision Z39 (2026-12-08, reverses Z21 item 4 and Z24, supersedes the opt-in of Z28): a background Claude
session (`CLAUDE_CODE_SESSION_ATTENDED=0`) takes the same path as an attended one. `A2A_LISTEN_BACKGROUND` is
not read. One rule stays: a background session needs a numeric `CLAUDE_PID` or `A2A_OWNER_PID` above 1, else
`a2a-listen` logs one line and exits 0 (no listener may outlive its job). Stub server, no Docker, scripts run
under dash as a hook would run them.

What each test pins:

- a background session with a numeric owner pid listens: a 200 wakes it with the same constant text and exit
  2 (Stop, UserPromptSubmit and SessionStart alike), a 408 round loops, and `A2A_LISTEN_BACKGROUND` (any
  value) changes nothing;
- a background session without a real owner pid exits 0 with the one log line, no request;
- every other guard still holds (no key, bad session id, an owner that is gone, a 409, the 410 notice with
  its marker, stderr carries only the constant lines);
- `a2a-register` registers and ends a background session like an attended one; `a2a-pending` is unchanged.
"""

from __future__ import annotations

import pytest

pytestmark = pytest.mark.hooks

import os
import re
import signal
import subprocess
import time

from hook_helpers import (
    HANDLE,
    SID,
    Reply,
    hook_json,
    kill_quietly,
    listen_reply,
    plugin_file,
    run_script,
    session_reply,
    start_script,
    wait_for,
)

BG = {"CLAUDE_CODE_SESSION_ATTENDED": "0"}
# A background listener needs a real owner pid (CLAUDE_PID): this test process stands in for `claude`.
BG_OWNER = {**BG, "CLAUDE_PID": str(os.getpid())}
WAKE = "[a2a] {n} pending. Call a2a_inbox.\n"
PENDING_JSON = '{"hookSpecificOutput": {"hookEventName": "UserPromptSubmit", "additionalContext": "[a2a] %s pending. Call a2a_inbox."}}'
NO_OWNER_LINE = "guard: no numeric CLAUDE_PID or A2A_OWNER_PID above 1 in a background session (CLAUDE_CODE_SESSION_ATTENDED=0), exit 0"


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


# ============================================== the listener ======================================


@pytest.mark.parametrize(
    "stdin",
    [stop(), hook_json("UserPromptSubmit", prompt="hi"), hook_json("SessionStart", source="startup")],
    ids=["stop", "user-prompt-submit", "startup"],
)
def test_a_background_session_with_an_owner_pid_is_woken_with_the_constant_text(listen, stub, hook_env, stdin):
    stub.script("/wake/listen", listen_reply(200, "3"))
    r = run_script(listen, stdin=stdin, env=hook_env(stub.url, **BG_OWNER))
    assert r.returncode == 2
    assert r.stderr == WAKE.format(n=3) and r.stdout == ""
    (req,) = stub.requests("/wake/listen")
    assert req.headers["authorization"] == f"Bearer {hook_env.key}"
    assert req.headers["x-coord-session"] == SID
    log = log_text(hook_env)
    assert "guard:" not in log and "A2A_LISTEN_BACKGROUND" not in log


def test_a_background_listener_parks_until_the_wake(listen, stub, hook_env):
    """The round is held by the server (a parked request), then a 200 wakes: the listener is the
    same loop as an attended one, so a 408 round is followed by the next round."""
    stub.script("/wake/listen", listen_reply(408), Reply(200, "2", delay=1.5))
    t0 = time.monotonic()
    r = run_script(listen, stdin=stop(), env=hook_env(stub.url, client={"listen_round_s": 1}, **BG_OWNER))
    assert r.returncode == 2 and r.stderr == WAKE.format(n=2) and r.stdout == ""
    assert time.monotonic() - t0 >= 1.4
    assert [q.headers["x-coord-again"] for q in stub.requests("/wake/listen")] == ["1", "2"]


@pytest.mark.parametrize("value", [None, "", "0", "1", "true", "11"], ids=lambda v: repr(v))
def test_a2a_listen_background_is_not_read_in_a_background_or_an_attended_session(listen, stub, hook_env, value):
    """Whatever the value, the outcome is the same as without the variable: a background session with an
    owner pid listens, an attended one listens, and the log never mentions the variable."""
    for base in (BG_OWNER, {"CLAUDE_CODE_SESSION_ATTENDED": "1"}):
        stub.script("/wake/listen", listen_reply(200, "1"))
        extra = dict(base)
        if value is not None:
            extra["A2A_LISTEN_BACKGROUND"] = value
        r = run_script(listen, stdin=stop(), env=hook_env(stub.url, **extra))
        assert r.returncode == 2 and r.stderr == WAKE.format(n=1)
    assert "A2A_LISTEN_BACKGROUND" not in log_text(hook_env)


@pytest.mark.parametrize("pid", [None, "", "abc", "0", "1", "12x", "-5"], ids=lambda v: repr(v))
def test_a_background_session_without_a_real_owner_pid_exits_0_with_one_log_line(listen, stub, hook_env, pid):
    """No CLAUDE_PID (or one that is not a pid above 1) means the owner would be the hook's sh parent,
    which outlives a killed `claude`: no listener at all, a constant log line, exit 0."""
    stub.script("/wake/listen", listen_reply(200, "3"))
    extra = dict(BG)
    if pid is not None:
        extra["CLAUDE_PID"] = pid
    r = run_script(listen, stdin=stop(), env=hook_env(stub.url, **extra))
    assert (r.returncode, r.stdout, r.stderr) == (0, "", "")
    assert stub.requests() == []
    (line,) = log_text(hook_env).splitlines()
    assert re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ pid=\d+ sid=3f2a9c1d " + re.escape(NO_OWNER_LINE), line)


def test_an_explicit_a2a_owner_pid_also_satisfies_the_background_owner_rule(listen, stub, hook_env):
    stub.script("/wake/listen", listen_reply(200, "3"))
    r = run_script(listen, stdin=stop(), env=hook_env(stub.url, A2A_OWNER_PID=str(os.getpid()), **BG))
    assert r.returncode == 2 and r.stderr == WAKE.format(n=3)


def test_a_non_numeric_a2a_owner_pid_falls_back_to_claude_pid_and_the_session_listens(listen, stub, hook_env):
    stub.script("/wake/listen", listen_reply(200, "3"))
    r = run_script(listen, stdin=stop(), env=hook_env(stub.url, A2A_OWNER_PID="abc", **BG_OWNER))
    assert r.returncode == 2 and r.stderr == WAKE.format(n=3)


@pytest.mark.parametrize("pid", ["0", "1"])
def test_a_numeric_a2a_owner_pid_at_or_below_1_is_refused_even_with_a_valid_claude_pid(listen, stub, hook_env, pid):
    """A numeric A2A_OWNER_PID wins over CLAUDE_PID (section 4), so 0 or 1 leaves no real owner: no listener and
    the one log line. Falling back to CLAUDE_PID here would pass the guard but watch the hook's parent."""
    stub.script("/wake/listen", listen_reply(200, "3"))
    r = run_script(listen, stdin=stop(), env=hook_env(stub.url, A2A_OWNER_PID=pid, **BG_OWNER))
    assert (r.returncode, r.stdout, r.stderr) == (0, "", "")
    assert stub.requests() == [] and NO_OWNER_LINE in log_text(hook_env)


def test_the_owner_rule_does_not_touch_an_attended_session(listen, stub, hook_env):
    """Attended sessions keep the PPID fallback of section 4: no CLAUDE_PID is fine there."""
    stub.script("/wake/listen", listen_reply(200, "3"))
    r = run_script(listen, stdin=stop(), env=hook_env(stub.url))
    assert r.returncode == 2 and r.stderr == WAKE.format(n=3)


# ---- every other guard still holds in a background session ------------------------------------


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
def test_the_other_guards_still_apply_in_a_background_session(listen, stub, hook_env, stdin, harness, guard_line):
    stub.script("/wake/listen", listen_reply(200, "1"))
    r = run_script(listen, stdin=stdin, env=hook_env(stub.url, harness=harness, **BG_OWNER))
    assert (r.returncode, r.stdout, r.stderr) == (0, "", "")
    assert guard_line in log_text(hook_env)
    assert stub.requests() == []


def test_a_gone_owner_ends_a_background_listener_without_a_request(listen, stub, hook_env):
    dead = subprocess.Popen(["sleep", "600"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    dead.kill()
    dead.wait()
    stub.script("/wake/listen", listen_reply(200, "1"))
    r = run_script(listen, stdin=stop(), env=hook_env(stub.url, **{**BG_OWNER, "A2A_OWNER_PID": str(dead.pid)}))
    assert r.returncode == 0 and r.stdout == "" and r.stderr == ""
    assert stub.requests("/wake/listen") == []
    assert f"owner {dead.pid} is not alive at start" in log_text(hook_env)


def test_the_owner_dying_while_a_background_listener_is_parked_ends_it_and_posts_the_end(listen, stub, hook_env):
    """A killed `claude` (CLAUDE_PID) ends the background listener within a few ticks: this is what
    the numeric-CLAUDE_PID requirement buys."""
    parent = subprocess.Popen(["sleep", "600"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    stub.script("/wake/listen", Reply(408, "", delay=60.0))
    stub.script("/sessions/end", Reply(200, "{}"))
    env = hook_env(stub.url, client={"listen_round_s": 900}, **{**BG_OWNER, "CLAUDE_PID": str(parent.pid)})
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


def test_a_409_ends_a_background_listener_silently(listen, stub, hook_env):
    stub.script("/wake/listen", listen_reply(409))
    r = run_script(listen, stdin=stop(), env=hook_env(stub.url, **BG_OWNER))
    assert (r.returncode, r.stdout, r.stderr) == (0, "", "")
    assert len(stub.requests("/wake/listen")) == 1


def test_a_401_gives_the_constant_notice_once_in_a_background_session_too(listen, stub, hook_env):
    stub.script("/wake/listen", listen_reply(401))
    first = run_script(listen, stdin=stop(), env=hook_env(stub.url, **BG_OWNER))
    second = run_script(listen, stdin=stop(), env=hook_env(stub.url, **BG_OWNER))
    assert first.returncode == 2
    assert first.stderr == "[a2a] wake listener stopped: the server answered 401. Check the coordination server and the API key.\n"
    assert (second.returncode, second.stderr) == (0, "")
    assert (hook_env.state / f"notice-{SID}").exists()


def test_an_unwritable_log_puts_no_shell_error_into_the_wake_text_of_a_background_session(listen, stub, hook_env):
    stub.script("/wake/listen", listen_reply(200, "2"))
    hook_env.state.mkdir(mode=0o700, parents=True)
    (hook_env.state / "listen.log").mkdir()  # a directory where the log file should be: every write fails
    r = run_script(listen, stdin=stop(), env=hook_env(stub.url, **BG_OWNER))
    assert r.returncode == 2 and r.stderr == WAKE.format(n=2) and r.stdout == ""


# ============================================== register and pending ==============================


@pytest.mark.parametrize("value", [None, "1", "0"], ids=lambda v: repr(v))
def test_register_registers_and_ends_a_background_session_like_an_attended_one(register, stub, hook_env, value):
    stub.script("/sessions", session_reply())
    stub.script("/sessions/end", Reply(200, "{}"))
    extra = dict(BG)  # no owner pid and no A2A_LISTEN_BACKGROUND needed: registration has no owner rule
    if value is not None:
        extra["A2A_LISTEN_BACKGROUND"] = value
    env = hook_env(stub.url, **extra)
    start = run_script(register, ["start"], stdin=hook_json("SessionStart", session_title="agents-52"), env=env)
    assert start.returncode == 0 and start.stderr == ""
    assert HANDLE in start.stdout and "Call a2a_hello with it" in start.stdout
    end = run_script(register, ["end"], stdin=hook_json("SessionEnd"), env=env)
    assert (end.returncode, end.stdout, end.stderr) == (0, "", "")
    assert len(stub.requests("/sessions")) == 1 and len(stub.requests("/sessions/end")) == 1
    assert (hook_env.state / f"notice-{SID}").exists(), "the end marker, so the listener leaves silently"


def test_pending_is_the_same_for_a_background_and_an_attended_session(pending, stub, hook_env):
    stub.script("/wake/pending", Reply(200, PENDING_JSON % 2))
    for extra in (BG, BG_OWNER, {}):
        r = run_script(pending, [], stdin=hook_json("UserPromptSubmit"), env=hook_env(stub.url, **extra))
        assert r.returncode == 0 and r.stderr == ""
        assert r.stdout == PENDING_JSON % 2 + "\n"
    assert len(stub.requests("/wake/pending")) == 3
