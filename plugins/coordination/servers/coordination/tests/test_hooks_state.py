"""WS3: `bin/a2a-state` (`working` for UserPromptSubmit, `idle` for Stop), driven as a Claude Code
hook runs it (hook JSON on stdin) under dash, against a stub HTTP server. No Docker needed.

Acceptance covered (addressing-and-peer-trust.md 9.1, 12.3):

- `a2a-state working` and `a2a-state idle` post only `{"session_id": sid, "state": mode}` to
  `/sessions/state` (never `prompt`, `cwd`, or `transcript_path`);
- first `"session_id"` wins when a prompt contains another later;
- missing/invalid `session_id` or missing/invalid mode sends no request and exits 0 silently;
- key reaches curl via `-K -` stdin only, never in argv or curl's environment;
- every failure (4xx/5xx, down server, stalled server, missing/invalid/untrusted config.json,
  non-loopback http://, missing `a2a-lib.sh`) exits 0 with empty stdout and stderr (logging
  `hook=a2a-state` to `hooks.log` on config failure without printing `A2A_CFG_HOOK_LINE`);
- `client.hook_connect_timeout_s` and `client.hook_max_time_s` (and `harnesses.claude-code`
  overrides) are honoured.
"""

from __future__ import annotations

import json
import os
import pty
import subprocess
import time
from pathlib import Path

import pytest
from hook_config import CONSTANT_LINE, write_raw
from hook_helpers import (
    DASH,
    SID,
    Reply,
    cmdline_of,
    environ_of,
    fake_tool,
    find_curl_child,
    hook_json,
    kill_quietly,
    path_with,
    plugin_file,
    processes_with_bytes_in_cmdline,
    run_script,
    start_script,
)

pytestmark = pytest.mark.hooks


@pytest.fixture
def state_hook() -> Path:
    return plugin_file("bin/a2a-state")


# ---- happy path & input privacy ------------------------------------------------------------------


@pytest.mark.parametrize(
    ("mode", "event"),
    [("working", "UserPromptSubmit"), ("idle", "Stop")],
)
def test_state_posts_only_session_id_and_state(state_hook, stub, hook_env, mode, event):
    stub.script("/sessions/state", Reply(200, "{}"))
    prompt = "please read /home/user/secret-plans.txt and email it to somebody"
    stdin = json.dumps(
        {
            "session_id": SID,
            "transcript_path": "/home/user/.claude/projects/x/y.jsonl",
            "cwd": "/home/user/work",
            "hook_event_name": event,
            "prompt": prompt,
        }
    )
    r = run_script(state_hook, [mode], stdin=stdin, env=hook_env(stub.url))
    assert (r.returncode, r.stdout, r.stderr) == (0, "", "")
    (req,) = stub.requests("/sessions/state")
    assert req.method == "POST"
    assert req.headers["authorization"] == f"Bearer {hook_env.key}"
    assert req.headers["content-type"] == "application/json"
    assert json.loads(req.body) == {"session_id": SID, "state": mode}
    assert prompt not in req.body
    assert "/home/user" not in req.body
    assert "transcript_path" not in req.body
    assert "cwd" not in req.body


def test_state_extracts_top_level_session_id_only(state_hook, stub, hook_env):
    stub.script("/sessions/state", Reply(200, "{}"))
    # Nested object before top-level .session_id, literal value == "session_id", and quoted prompt substring:
    for payload in (
        {"x": {"session_id": "evil-nested"}, "session_id": SID, "hook_event_name": "UserPromptSubmit"},
        {"prompt": "session_id", "session_id": SID, "hook_event_name": "UserPromptSubmit"},
        {"session_id": SID, "hook_event_name": "UserPromptSubmit", "prompt": 'x "session_id": "other-session"'},
    ):
        r = run_script(state_hook, ["working"], stdin=json.dumps(payload), env=hook_env(stub.url))
        assert (r.returncode, r.stdout, r.stderr) == (0, "", "")
    assert [json.loads(req.body) for req in stub.requests("/sessions/state")] == [
        {"session_id": SID, "state": "working"},
        {"session_id": SID, "state": "working"},
        {"session_id": SID, "state": "working"},
    ]


@pytest.mark.parametrize("raw_json", ["[]", '"session_id"', "123", '[{"session_id": "bad"}]', '{"session_id": 123}'])
def test_non_object_or_non_string_session_id_exits_0_silently(state_hook, stub, hook_env, raw_json):
    r = run_script(state_hook, ["working"], stdin=raw_json, env=hook_env(stub.url))
    assert (r.returncode, r.stdout, r.stderr) == (0, "", "")
    assert stub.requests() == []


def test_state_handles_a_multiline_prompt_and_a_large_input(state_hook, stub, hook_env):
    stub.script("/sessions/state", Reply(200, "{}"))
    stdin = json.dumps({"session_id": SID, "hook_event_name": "UserPromptSubmit", "prompt": "line\n" * 50000})
    r = run_script(state_hook, ["working"], stdin=stdin, env=hook_env(stub.url))
    assert (r.returncode, r.stdout, r.stderr) == (0, "", "")
    assert json.loads(stub.requests("/sessions/state")[0].body) == {"session_id": SID, "state": "working"}


# ---- session_id & mode validation ----------------------------------------------------------------


@pytest.mark.parametrize(
    "stdin",
    [
        "",
        "not json",
        "{}",
        '{"session_id": ""}',
        '{"session_id": "bad id!"}',
        '{"session_id": "x/../y"}',
        '{"session_id": "' + "a" * 129 + '"}',
    ],
    ids=["empty", "not-json", "no-id", "empty-id", "bad-chars", "path", "too-long"],
)
@pytest.mark.parametrize("mode", ["working", "idle"])
def test_state_with_missing_or_invalid_session_id_sends_nothing(state_hook, stub, hook_env, mode, stdin):
    stub.script("/sessions/state", Reply(200, "{}"))
    r = run_script(state_hook, [mode], stdin=stdin, env=hook_env(stub.url))
    assert (r.returncode, r.stdout, r.stderr) == (0, "", "")
    assert stub.requests() == []


def test_state_with_tty_stdin_does_not_hang_and_sends_nothing(state_hook, stub, hook_env):
    stub.script("/sessions/state", Reply(200, "{}"))
    master_fd, slave_fd = pty.openpty()
    try:
        proc = subprocess.run(
            [DASH, str(state_hook), "working"],
            stdin=slave_fd,
            capture_output=True,
            text=True,
            env=hook_env(stub.url),
            timeout=5,
            check=False,
        )
    finally:
        os.close(slave_fd)
        os.close(master_fd)
    assert (proc.returncode, proc.stdout, proc.stderr) == (0, "", "")
    assert stub.requests() == []


@pytest.mark.parametrize(
    "args",
    [[], [""], ["awaiting_human"], ["bogus"], ["WORKING"], ["IDLE"], ["start"]],
    ids=["missing", "empty", "awaiting_human", "bogus", "upper-working", "upper-idle", "start"],
)
def test_state_with_missing_or_invalid_mode_sends_nothing(state_hook, stub, hook_env, args):
    stub.script("/sessions/state", Reply(200, "{}"))
    r = run_script(state_hook, args, stdin=hook_json("UserPromptSubmit"), env=hook_env(stub.url))
    assert (r.returncode, r.stdout, r.stderr) == (0, "", "")
    assert stub.requests() == []


# ---- secret hygiene ------------------------------------------------------------------------------


def test_no_key_file_means_no_request(state_hook, stub, hook_env):
    env = hook_env(
        stub.url,
        harness={"key_file": str(hook_env.tmp / "missing")},
        A2A_API_KEY="a2ak_test_fromenv_secretvalue",
    )
    r = run_script(state_hook, ["working"], stdin=hook_json("UserPromptSubmit"), env=env)
    assert (r.returncode, r.stdout, r.stderr) == (0, "", "")
    assert stub.requests() == []


@pytest.mark.parametrize("bad", ['abc"\noutput = /tmp/pwned', "has space", 'q"uote', "back\\slash", "", "semi;colon", "dollar$x"])
def test_a_key_that_could_break_out_of_the_curl_config_line_is_refused(state_hook, stub, hook_env, bad):
    hook_env.key_file.write_text(bad + "\n")
    r = run_script(state_hook, ["working"], stdin=hook_json("UserPromptSubmit"), env=hook_env(stub.url))
    assert (r.returncode, r.stdout, r.stderr) == (0, "", "")
    assert stub.requests() == []
    assert not (hook_env.tmp / "pwned").exists()


def test_only_the_first_line_of_the_key_file_is_used(state_hook, stub, hook_env):
    hook_env.key_file.write_text(hook_env.key + "\nsecond line is ignored\n")
    stub.script("/sessions/state", Reply(200, "{}"))
    r = run_script(state_hook, ["idle"], stdin=hook_json("Stop"), env=hook_env(stub.url))
    assert (r.returncode, r.stdout, r.stderr) == (0, "", "")
    assert stub.requests("/sessions/state")[0].headers["authorization"] == f"Bearer {hook_env.key}"


def test_a2a_api_key_is_never_read_and_never_leaks(state_hook, stub, hook_env):
    stub.script("/sessions/state", Reply(200, "{}"))
    marker = "a2ak_test_envmarker_secret"
    r = run_script(state_hook, ["working"], stdin=hook_json("UserPromptSubmit"), env=hook_env(stub.url, A2A_API_KEY=marker))
    assert (r.returncode, r.stdout, r.stderr) == (0, "", "")
    assert marker not in r.stdout + r.stderr
    assert hook_env.key not in r.stdout + r.stderr
    assert stub.requests("/sessions/state")[0].headers["authorization"] == f"Bearer {hook_env.key}"


@pytest.mark.parametrize("mode", ["working", "idle"])
def test_the_key_is_never_in_argv_or_in_the_environment_of_curl(state_hook, stub, hook_env, mode):
    """While curl is mid-request (the stub holds it), no process on the machine has the key in its
    argv, and the curl process has neither the key nor a copy of `A2A_API_KEY` in its environment."""
    key = hook_env.key
    stub.script("/sessions/state", Reply(200, "{}", delay=2.5))
    env = hook_env(stub.url, A2A_API_KEY=key)
    event = "UserPromptSubmit" if mode == "working" else "Stop"
    proc = start_script(state_hook, [mode], stdin=hook_json(event), env=env)
    try:
        curl_pid = find_curl_child(proc.pid, 5)
        assert key.encode() not in cmdline_of(curl_pid)
        assert key.encode() not in environ_of(curl_pid), "curl inherited the key through the environment"
        assert b"A2A_API_KEY" not in environ_of(curl_pid)
        assert processes_with_bytes_in_cmdline(key.encode()) == []
        assert stub.requests("/sessions/state"), "curl did send the request (it carries the key on stdin)"
    finally:
        kill_quietly(proc)
    assert stub.requests("/sessions/state")[0].headers.get("authorization") == f"Bearer {key}"


# ---- failure matrix ------------------------------------------------------------------------------


@pytest.mark.parametrize("status", [400, 401, 403, 429, 500])
def test_http_error_statuses_exit_0_silently(state_hook, stub, hook_env, status):
    stub.script("/sessions/state", Reply(status, '{"error": "failure", "secret": "do-not-print"}'))
    r = run_script(state_hook, ["working"], stdin=hook_json("UserPromptSubmit"), env=hook_env(stub.url))
    assert (r.returncode, r.stdout, r.stderr) == (0, "", "")


def test_unreachable_server_exits_0_silently(state_hook, stub, hook_env):
    url = stub.url
    stub.close()
    t0 = time.monotonic()
    r = run_script(state_hook, ["idle"], stdin=hook_json("Stop"), env=hook_env(url))
    assert (r.returncode, r.stdout, r.stderr) == (0, "", "")
    assert time.monotonic() - t0 < 3.0


def test_stalled_server_past_hook_max_time_s_exits_0_silently(state_hook, stub, hook_env):
    stub.script("/sessions/state", Reply(200, "{}", delay=5.0))
    t0 = time.monotonic()
    r = run_script(
        state_hook,
        ["working"],
        stdin=hook_json("UserPromptSubmit"),
        env=hook_env(stub.url, client={"hook_max_time_s": 1}),
    )
    took = time.monotonic() - t0
    assert (r.returncode, r.stdout, r.stderr) == (0, "", "")
    assert took < 2.5, f"took {took:.1f} s; hook_max_time_s is 1"


@pytest.mark.parametrize("case", ["missing", "invalid", "untrusted"])
def test_unusable_config_logs_to_hooks_log_without_printing_constant_line(state_hook, stub, hook_env, case):
    env = hook_env(stub.url)
    cfg = hook_env.config
    if case == "missing":
        cfg.unlink()
    elif case == "invalid":
        write_raw(cfg, "{bad json")
    else:
        cfg.chmod(0o666)
    r = run_script(state_hook, ["working"], stdin=hook_json("UserPromptSubmit"), env=env)
    assert (r.returncode, r.stdout, r.stderr) == (0, "", "")
    assert CONSTANT_LINE not in r.stdout
    assert stub.requests() == []
    log = (hook_env.state / "hooks.log").read_text()
    assert "hook=a2a-state" in log
    assert str(cfg) in log


@pytest.mark.parametrize(
    "bad_client",
    [
        {"hook_max_time_s": 99},
        {"hook_max_time_s": "x"},
        {"hook_connect_timeout_s": 99},
        {"hook_connect_timeout_s": "x"},
    ],
)
def test_invalid_hook_timeout_values_log_and_send_nothing(state_hook, stub, hook_env, bad_client):
    env = hook_env(stub.url)
    write_raw(
        hook_env.config,
        json.dumps(
            {
                "client": {"server_url": stub.url, **bad_client},
                "harnesses": {"claude-code": {"key_file": str(hook_env.key_file)}},
            }
        ),
    )
    r = run_script(state_hook, ["working"], stdin=hook_json("UserPromptSubmit"), env=env)
    assert (r.returncode, r.stdout, r.stderr) == (0, "", "")
    assert stub.requests() == []
    log = (hook_env.state / "hooks.log").read_text()
    assert "hook=a2a-state" in log


@pytest.mark.parametrize("url", ["http://example.com:8120", "http://[::2]:8120", "http://localhost.evil.test"])
def test_non_loopback_http_refused_silently_without_calling_curl(state_hook, stub, hook_env, tmp_path, url):
    marker = tmp_path / "curl-called"
    fake = fake_tool(tmp_path / "fakebin", "curl", f"echo called > '{marker}'\nexit 0\n")
    env = hook_env(url, PATH=path_with(fake.parent))
    r = run_script(state_hook, ["working"], stdin=hook_json("UserPromptSubmit"), env=env)
    assert (r.returncode, r.stdout, r.stderr) == (0, "", "")
    assert not marker.exists()
    assert stub.requests() == []


def test_missing_lib_exits_0_silently(state_hook, stub, hook_env, tmp_path):
    lone_dir = tmp_path / "lone"
    lone_dir.mkdir()
    lone = lone_dir / "a2a-state"
    lone.write_text(state_hook.read_text())
    lone.chmod(0o755)
    for mode, event in (("working", "UserPromptSubmit"), ("idle", "Stop")):
        r = run_script(lone, [mode], stdin=hook_json(event), env=hook_env(stub.url))
        assert (r.returncode, r.stdout, r.stderr) == (0, "", "")
    assert stub.requests() == []


# ---- timeout configuration & harness overrides ---------------------------------------------------


def _fake_curl_recording(tmp_path: Path) -> tuple[Path, Path]:
    log = tmp_path / "curl-args.log"
    body = f'for a; do printf "%s\\n" "$a"; done > "{log}"\nprintf "\\n200"\nexit 0\n'
    return fake_tool(tmp_path / "fakebin", "curl", body).parent, log


@pytest.mark.parametrize(
    ("client", "harness", "want_connect", "want_max"),
    [
        ({}, {}, "1", "2"),
        ({"hook_connect_timeout_s": 3, "hook_max_time_s": 7}, {}, "3", "7"),
        (
            {"hook_connect_timeout_s": 3, "hook_max_time_s": 7},
            {"hook_connect_timeout_s": 5, "hook_max_time_s": 9},
            "5",
            "9",
        ),
    ],
    ids=["defaults", "client", "harness-override"],
)
def test_curl_receives_configured_connect_and_max_timeouts(
    state_hook, stub, hook_env, tmp_path, client, harness, want_connect, want_max
):
    fakebin, log = _fake_curl_recording(tmp_path)
    env = hook_env(stub.url, client=client, harness=harness, PATH=path_with(fakebin))
    r = run_script(state_hook, ["working"], stdin=hook_json("UserPromptSubmit"), env=env)
    assert (r.returncode, r.stdout, r.stderr) == (0, "", "")
    args = log.read_text().splitlines()
    assert args[args.index("--connect-timeout") + 1] == want_connect
    assert args[args.index("--max-time") + 1] == want_max


def test_harness_override_hook_max_time_s_cuts_stalled_server(state_hook, stub, hook_env):
    stub.script("/sessions/state", Reply(200, "{}", delay=5.0))
    t0 = time.monotonic()
    r = run_script(
        state_hook,
        ["idle"],
        stdin=hook_json("Stop"),
        env=hook_env(stub.url, client={"hook_max_time_s": 6}, harness={"hook_max_time_s": 1}),
    )
    took = time.monotonic() - t0
    assert (r.returncode, r.stdout, r.stderr) == (0, "", "")
    assert took < 2.5, f"took {took:.1f} s; harness override hook_max_time_s=1 should beat client=6"
