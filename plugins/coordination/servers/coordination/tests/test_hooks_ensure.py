"""`bin/a2a-register ensure` and the `registered-<sid>` marker, driven as a hook runs them (hook JSON on
stdin) under dash against a stub HTTP server. No Docker needed. The real-server half is in
`test_hooks_e2e.py`.

Why `ensure` exists: Claude Code `/bg` moves an attended session into a NEW background job with a NEW session
id and does not fire `SessionStart` for it, so `start` never registers it (observed live 2026-12-22); a
registration that failed at SessionStart (server down at that moment) leaves the same hole. `ensure` runs at
UserPromptSubmit: marker present, exit at once with no request; marker absent, register exactly as `start` does.

Covered:

- `ensure` without a marker registers once (the body of `start`), writes the marker, prints nothing;
- `ensure` with the marker makes no request and prints nothing;
- `start` writes the marker on success only; `ensure` after a failed registration retries;
- `end` leaves the marker, so an ended session is never revived by `ensure`;
- a bad session id creates no file and sends no request; a symlinked state dir or marker is refused;
- the key is not in argv or curl's environment for `ensure` either (test_hooks_register_pending.py);
- an unreachable server: exit 0, no output, inside the time cap.
"""

from __future__ import annotations

import os
import time

import pytest

pytestmark = pytest.mark.hooks

import json

from conftest import free_port
from hook_helpers import (
    CARD,
    SID,
    Reply,
    hook_json,
    plugin_file,
    run_script,
    session_reply,
)

PROMPT = hook_json("UserPromptSubmit", prompt="hello")


@pytest.fixture
def register():
    return plugin_file("bin/a2a-register")


def marker(hook_env, sid: str = SID):
    return hook_env.state / f"registered-{sid}"


def ensure(register, env, sid: str = SID):
    return run_script(register, ["ensure"], stdin=hook_json("UserPromptSubmit", sid=sid, prompt="hello"), env=env)


# ======================================= ensure: the two main paths ==============================


def test_ensure_without_a_marker_registers_once_writes_the_marker_and_prints_nothing(register, stub, hook_env):
    stub.script("/sessions", session_reply())
    r = ensure(register, hook_env(stub.url))
    assert (r.returncode, r.stdout, r.stderr) == (0, "", "")
    (req,) = stub.requests()
    assert (req.method, req.path) == ("POST", "/sessions")
    assert req.headers["authorization"] == f"Bearer {hook_env.key}"
    assert json.loads(req.body) == {"card": CARD, "harness_session_id": SID}
    assert marker(hook_env).is_file()
    assert oct(marker(hook_env).stat().st_mode & 0o777) == "0o600"
    assert oct(hook_env.state.stat().st_mode & 0o777) == "0o700"


def test_ensure_sends_the_job_id_like_start_does(register, stub, hook_env):
    stub.script("/sessions", session_reply())
    r = ensure(register, hook_env(stub.url, CLAUDE_JOB_DIR="/home/x/.claude/jobs/0a1b2c3d"))
    assert (r.returncode, r.stdout, r.stderr) == (0, "", "")
    assert json.loads(stub.requests()[0].body) == {"card": CARD, "harness_session_id": SID, "job_id": "0a1b2c3d"}


def test_ensure_with_the_marker_makes_no_request_and_prints_nothing(register, stub, hook_env):
    stub.script("/sessions", session_reply())
    env = hook_env(stub.url)
    first = ensure(register, env)
    second = ensure(register, env)
    third = ensure(register, env)
    for r in (first, second, third):
        assert (r.returncode, r.stdout, r.stderr) == (0, "", "")
    assert len(stub.requests()) == 1, "only the first call may reach the server"


def test_ensure_with_a_marker_needs_no_config_and_no_key_and_no_network(register, stub, hook_env):
    """The fast path is before the config is read: a marker means exit at once."""
    env = hook_env(stub.url)
    hook_env.state.mkdir(mode=0o700)
    marker(hook_env).touch()
    hook_env.config.unlink()  # a missing config.json would log and print on the slow path
    r = ensure(register, env)
    assert (r.returncode, r.stdout, r.stderr) == (0, "", "")
    assert stub.requests() == []
    assert not (hook_env.state / "hooks.log").exists()


def test_ensure_stays_silent_whatever_the_server_answers(register, stub, hook_env):
    for status in (500, 401, 403, 404):
        stub.script("/sessions", Reply(status, "{}"))
        r = ensure(register, hook_env(stub.url))
        assert (r.returncode, r.stdout, r.stderr) == (0, "", ""), status
    stub.script("/sessions", Reply(201, "not json"))
    r = ensure(register, hook_env(stub.url))
    assert (r.returncode, r.stdout, r.stderr) == (0, "", "")


# ======================================= the marker: start, failure, retry =======================


def test_start_writes_the_marker_on_success(register, stub, hook_env):
    stub.script("/sessions", session_reply())
    r = run_script(register, ["start"], stdin=hook_json("SessionStart", source="startup"), env=hook_env(stub.url))
    assert r.returncode == 0 and r.stdout != ""
    assert marker(hook_env).is_file()


@pytest.mark.parametrize("status", [500, 401, 400])
def test_start_writes_no_marker_when_the_registration_fails(register, stub, hook_env, status):
    stub.script("/sessions", Reply(status, ""))
    r = run_script(register, ["start"], stdin=hook_json("SessionStart", source="startup"), env=hook_env(stub.url))
    assert (r.returncode, r.stdout) == (0, "")
    assert not marker(hook_env).exists()


def test_start_writes_no_marker_when_the_server_is_down(register, hook_env):
    r = run_script(register, ["start"], stdin=hook_json("SessionStart", source="startup"), env=hook_env(f"http://127.0.0.1:{free_port()}"))
    assert (r.returncode, r.stdout) == (0, "")
    assert not marker(hook_env).exists()


def test_a_successful_start_makes_the_next_ensure_a_no_op(register, stub, hook_env):
    stub.script("/sessions", session_reply())
    env = hook_env(stub.url)
    run_script(register, ["start"], stdin=hook_json("SessionStart", source="startup"), env=env)
    r = ensure(register, env)
    assert (r.returncode, r.stdout, r.stderr) == (0, "", "")
    assert len(stub.requests("/sessions")) == 1


def test_ensure_after_a_failed_registration_retries_on_the_next_call(register, stub, hook_env):
    stub.script("/sessions", Reply(500, ""), Reply(500, ""), session_reply())
    env = hook_env(stub.url)
    run_script(register, ["start"], stdin=hook_json("SessionStart", source="startup"), env=env)  # fails
    assert not marker(hook_env).exists()
    ensure(register, env)  # fails again, still no marker
    assert not marker(hook_env).exists()
    r = ensure(register, env)  # the third answer is a success
    assert (r.returncode, r.stdout, r.stderr) == (0, "", "")
    assert marker(hook_env).is_file()
    assert len(stub.requests("/sessions")) == 3
    ensure(register, env)
    assert len(stub.requests("/sessions")) == 3


def test_ensure_clears_a_stale_notice_marker_like_start_does(register, stub, hook_env):
    stub.script("/sessions", session_reply())
    hook_env.state.mkdir(mode=0o700)
    (hook_env.state / f"notice-{SID}").touch()
    ensure(register, hook_env(stub.url))
    assert not (hook_env.state / f"notice-{SID}").exists()


# ======================================= an ended session stays ended ============================


def test_end_leaves_the_marker_and_ensure_does_not_revive_the_ended_session(register, stub, hook_env):
    stub.script("/sessions", session_reply())
    stub.script("/sessions/end", Reply(200, "{}"))
    env = hook_env(stub.url)
    ensure(register, env)
    assert marker(hook_env).exists()
    run_script(register, ["end"], stdin=hook_json("SessionEnd"), env=env)
    assert marker(hook_env).exists(), "end must NOT delete the registered marker (it would let ensure revive the session)"
    assert (hook_env.state / f"notice-{SID}").exists()
    r = ensure(register, env)
    assert (r.returncode, r.stdout, r.stderr) == (0, "", "")
    assert len(stub.requests("/sessions")) == 1
    assert len(stub.requests("/sessions/end")) == 1


def test_a_resume_start_after_an_end_registers_again_and_ensure_stays_quiet(register, stub, hook_env):
    """`start` is unchanged: the SessionStart of a resume registers regardless of the marker."""
    stub.script("/sessions", session_reply())
    stub.script("/sessions/end", Reply(200, "{}"))
    env = hook_env(stub.url)
    run_script(register, ["start"], stdin=hook_json("SessionStart", source="startup"), env=env)
    run_script(register, ["end"], stdin=hook_json("SessionEnd"), env=env)
    r = run_script(register, ["start"], stdin=hook_json("SessionStart", source="resume"), env=env)
    assert r.stdout != ""
    assert len(stub.requests("/sessions")) == 2
    ensure(register, env)
    assert len(stub.requests("/sessions")) == 2


# ======================================= hostile and bad input ===================================


@pytest.mark.parametrize("sid", ["a/b", "../x", "a b", "x" * 129, "..", "a;b", "a$b", "a\\b"])
@pytest.mark.parametrize("mode", ["ensure", "start"])
def test_a_bad_session_id_creates_no_file_and_sends_no_request(register, stub, hook_env, sid, mode):
    env = hook_env(stub.url)
    r = run_script(register, [mode], stdin=json.dumps({"session_id": sid, "hook_event_name": "UserPromptSubmit"}), env=env)
    assert (r.returncode, r.stdout, r.stderr) == (0, "", "")
    assert stub.requests() == []
    assert not hook_env.state.exists() or [p.name for p in hook_env.state.iterdir()] == []
    assert not [p for p in hook_env.tmp.rglob("registered-*")]


@pytest.mark.parametrize("stdin", ["", "{}", '{"session_id": ""}', "not json"])
def test_a_missing_or_empty_session_id_does_nothing(register, stub, hook_env, stdin):
    r = run_script(register, ["ensure"], stdin=stdin, env=hook_env(stub.url))
    assert (r.returncode, r.stdout, r.stderr) == (0, "", "")
    assert stub.requests() == []
    assert not [p for p in hook_env.tmp.rglob("registered-*")]


def test_a_symlinked_state_dir_is_refused_by_ensure_without_a_request(register, stub, hook_env):
    real_dir = hook_env.tmp / "elsewhere"
    real_dir.mkdir(mode=0o700)
    hook_env.tmp.joinpath("state").symlink_to(real_dir)
    stub.script("/sessions", session_reply())
    r = ensure(register, hook_env(stub.url))
    assert (r.returncode, r.stdout, r.stderr) == (0, "", "")
    assert stub.requests() == []
    assert list(real_dir.iterdir()) == []


def test_a_symlinked_state_dir_gets_no_marker_from_start_which_still_registers(register, stub, hook_env):
    real_dir = hook_env.tmp / "elsewhere"
    real_dir.mkdir(mode=0o700)
    hook_env.tmp.joinpath("state").symlink_to(real_dir)
    stub.script("/sessions", session_reply())
    r = run_script(register, ["start"], stdin=hook_json("SessionStart", source="startup"), env=hook_env(stub.url))
    assert r.returncode == 0 and r.stdout != "", "start is unchanged: it registers"
    assert list(real_dir.iterdir()) == []


@pytest.mark.parametrize("target_exists", [False, True])
@pytest.mark.parametrize("mode", ["ensure", "start"])
def test_a_symlinked_marker_is_neither_followed_nor_trusted(register, stub, hook_env, target_exists, mode):
    hook_env.state.mkdir(mode=0o700)
    target = hook_env.tmp / "victim"
    if target_exists:
        target.write_text("keep me")
    marker(hook_env).symlink_to(target)
    stub.script("/sessions", session_reply())
    env = hook_env(stub.url)
    if mode == "ensure":
        r = ensure(register, env)
        assert (r.returncode, r.stdout, r.stderr) == (0, "", "")
        assert stub.requests() == [], "a symlinked marker is refused: no request"
    else:
        r = run_script(register, ["start"], stdin=hook_json("SessionStart", source="startup"), env=env)
        assert r.returncode == 0 and r.stdout != ""
    if target_exists:
        assert target.read_text() == "keep me"
    else:
        assert not target.exists(), "the symlink must not be followed to create the target"


def test_an_unreachable_server_exits_0_silently_within_the_time_cap(register, hook_env):
    env = hook_env(f"http://127.0.0.1:{free_port()}")
    t0 = time.monotonic()
    r = ensure(register, env)
    assert (r.returncode, r.stdout, r.stderr) == (0, "", "")
    assert time.monotonic() - t0 < 8
    assert not marker(hook_env).exists()


def test_a_stalled_server_is_cut_at_the_register_time_limit(register, stub, hook_env):
    stub.script("/sessions", Reply(201, "{}", delay=12))
    t0 = time.monotonic()
    r = ensure(register, hook_env(stub.url))
    assert (r.returncode, r.stdout, r.stderr) == (0, "", "")
    assert time.monotonic() - t0 < 8
    assert not marker(hook_env).exists()


def test_ensure_with_an_unusable_config_logs_one_line_prints_nothing_and_writes_no_marker(register, stub, hook_env):
    env = hook_env(stub.url)
    hook_env.config.write_text("{not json")
    hook_env.config.chmod(0o600)
    r = ensure(register, env)
    assert (r.returncode, r.stdout, r.stderr) == (0, "", "")
    assert stub.requests() == []
    assert not marker(hook_env).exists()
    assert "hook=a2a-register" in (hook_env.state / "hooks.log").read_text()


# ======================================= housekeeping ============================================


def test_start_prunes_registered_markers_older_than_30_days_and_keeps_the_rest(register, stub, hook_env):
    hook_env.state.mkdir(mode=0o700)
    old = hook_env.state / "registered-old-session"
    young = hook_env.state / "registered-young-session"
    old.touch()
    young.touch()
    forty_days_ago = time.time() - 40 * 86400
    os.utime(old, (forty_days_ago, forty_days_ago))
    stub.script("/sessions", session_reply())
    run_script(register, ["start"], stdin=hook_json("SessionStart", source="startup"), env=hook_env(stub.url))
    assert not old.exists()
    assert young.exists() and marker(hook_env).exists()
