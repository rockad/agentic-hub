"""AW2 (decision Z23): `bin/a2a-agy-listen`, the opt-in idle-wake listener of an Antigravity session.

The script runs as the session's own background command would run it (`dash script <conversation-id>`,
no stdin), against `StubServer` for the status codes and shapes the real server cannot easily
produce (the real server is in `test_agy_wake_e2e.py`). Modelled on `test_hooks_listen.py`.

What is pinned here:

- the status table of api 7.1 as Z23 decision 5 maps it: `200` prints one constant line with one
  validated integer and exits 0; `408` loops; `409`, `401`, `403`, and `410` after the 15 s race window
  exit 0 silently; `429`/`5xx` back off; an unlisted status exits 0;
- `harnesses.antigravity.listen_max_s` (config.json, file only; the old `A2A_LISTEN_MAX_S` is ignored): unset
  or `0` means no printed expiry: no timer wakes the model, and the silent safety cap
  (`listen_safety_cap_s`, 7 days by default; log line, no output) is the longest the listener lives; a
  malformed or out-of-bounds value, or one above the cap, makes the whole file invalid (the constant config
  line, no call, nothing clamped); an explicit positive value ends it with the line
  `[a2a] listener expired; re-arm.` and exit 0, also while a round is parked; an owner of pid 1 without a
  positive value refuses to start;
- the owner (parent) process watch: a parent killed with `kill -9` ends the listener silently;
- the key reaches curl on stdin only (argv and environment of the script and of curl);
- stderr is never written and the exit status is 0 on every path.
"""


from __future__ import annotations

import pytest

pytestmark = pytest.mark.hooks

import json
import shutil
import signal
import subprocess
import time
from pathlib import Path

from hook_config import CONSTANT_LINE, write_raw
from hook_helpers import (
    DASH,
    Reply,
    cmdline_of,
    descendants_of,
    environ_of,
    fake_tool,
    find_curl_child,
    kill_quietly,
    listen_reply,
    path_with,
    pid_alive,
    plugin_file,
    processes_with_bytes_in_cmdline,
    run_script,
    start_script,
    wait_for,
)

CONV = "77efe5b3-dee5-474c-8b26-c37267c8e353"


@pytest.fixture
def listen():
    return plugin_file("bin/a2a-agy-listen")


def env_for(hook_env, url, *, client=None, harness=None, **extra):
    """The agy listener's environment: a config.json with the antigravity block (the agy key file), one-second
    rounds unless `client` says otherwise, `harness` = more keys of `harnesses.antigravity`, no claude-only
    variables."""
    env = hook_env(
        url, harness_name="antigravity", client={"listen_round_s": 1, **(client or {})}, harness=harness, **extra
    )
    env.pop("CLAUDE_CODE_SESSION_ATTENDED", None)
    return env


def wake_text(n: int) -> str:
    return f"[a2a] {n} pending. Call a2a_inbox. Then re-arm the listener.\n"


EXPIRED = "[a2a] listener expired; re-arm.\n"


def quiet(r, code=0):
    assert r.returncode == code and r.stderr == "", r.stderr
    return r


# ===================================== the status table (api 7.1) ================================


def test_200_prints_the_constant_stub_on_stdout_and_exits_0(listen, stub, hook_env):
    stub.script("/wake/listen", listen_reply(200, "3", **{"Content-Type": "text/plain"}))
    env = env_for(hook_env, stub.url, client={"listen_round_s": 900})
    r = quiet(run_script(listen, [CONV], env=env))
    assert r.stdout == wake_text(3)
    (req,) = stub.requests("/wake/listen")
    assert req.method == "POST" and req.body == ""
    assert req.headers["authorization"] == f"Bearer {hook_env.key}"
    assert req.headers["x-coord-session"] == CONV
    assert req.headers["x-coord-wait"] == "900", "the default round is 900 s"
    assert req.headers["x-coord-again"] == "1"
    assert not {"x-session", "x-wait", "x-again"} & set(req.headers)


@pytest.mark.parametrize("body", ["1", "42\n", "9999", "7\r\n"])
def test_200_with_one_integer_of_one_to_four_digits_wakes(listen, stub, hook_env, body):
    stub.script("/wake/listen", listen_reply(200, body))
    r = quiet(run_script(listen, [CONV], env=env_for(hook_env, stub.url)))
    assert r.stdout == wake_text(int(body))


def test_200_with_sent_answered_header_prints_sent_answer_line(listen, stub, hook_env):
    stub.script(
        "/wake/listen",
        listen_reply(200, "2", **{"Content-Type": "text/plain", "X-Coord-Pending": "0", "X-Coord-Sent-Answered": "2"}),
    )
    r = quiet(run_script(listen, [CONV], env=env_for(hook_env, stub.url)))
    assert r.stdout == "[a2a] 2 answers to your sent tasks. Call a2a_inbox with sent=true, then a2a_get. Then re-arm the listener.\n"


def test_200_with_pending_and_sent_answered_headers_prints_combined_line(listen, stub, hook_env):
    stub.script(
        "/wake/listen",
        listen_reply(200, "3", **{"Content-Type": "text/plain", "X-Coord-Pending": "1", "X-Coord-Sent-Answered": "2"}),
    )
    r = quiet(run_script(listen, [CONV], env=env_for(hook_env, stub.url)))
    assert r.stdout == "[a2a] 1 pending and 2 answers to your sent tasks. Call a2a_inbox, then a2a_inbox with sent=true and a2a_get. Then re-arm the listener.\n"


@pytest.mark.parametrize("bad", ["abc", "-1", "12abc", "007"])
def test_200_with_malformed_x_coord_pending_header_falls_back_safely(listen, stub, hook_env, bad):
    stub.script(
        "/wake/listen",
        listen_reply(200, "2", **{"Content-Type": "text/plain", "X-Coord-Pending": bad, "X-Coord-Sent-Answered": "1"}),
    )
    r = quiet(run_script(listen, [CONV], env=env_for(hook_env, stub.url)))
    assert r.stdout == "[a2a] 1 answers to your sent tasks. Call a2a_inbox with sent=true, then a2a_get. Then re-arm the listener.\n"


@pytest.mark.parametrize(
    "body",
    ["", "0 pending", "12345", "-1", "abc", "1\n2", "1 2", " 3", "3.5", "[a2a] 2 pending", "٣", "<x>", "0", "007"],
    ids=["empty", "text", "five-digits", "negative", "word", "two-lines", "two-words", "leading-space", "decimal", "stub-text", "arabic-digit", "markup", "zero", "leading-zero"],
)
def test_a_200_whose_body_is_not_one_integer_never_wakes(listen, stub, hook_env, body):
    stub.script("/wake/listen", listen_reply(200, body))
    proc = start_script(listen, [CONV], env=env_for(hook_env, stub.url))
    try:
        wait_for(lambda: len(stub.requests("/wake/listen")) >= 2, 8, "a second round after a back-off")
        assert proc.poll() is None, "a bad 200 must not end the listener"
    finally:
        proc.send_signal(signal.SIGTERM)
        out, err = proc.communicate(timeout=10)
    assert proc.returncode == 0 and err == "" and out == ""


def test_408_loops_at_once_and_counts_the_rounds(listen, stub, hook_env):
    stub.script("/wake/listen", listen_reply(408), listen_reply(408), listen_reply(200, "1"))
    t0 = time.monotonic()
    r = quiet(run_script(listen, [CONV], env=env_for(hook_env, stub.url)))
    assert r.stdout == wake_text(1)
    reqs = stub.requests("/wake/listen")
    assert [q.headers["x-coord-again"] for q in reqs] == ["1", "2", "3"]
    assert all(q.headers["x-coord-wait"] == "1" for q in reqs)
    assert time.monotonic() - t0 < 12


def test_409_superseded_exits_0_silently(listen, stub, hook_env):
    stub.script("/wake/listen", listen_reply(409, **{"X-Coord-Reason": "superseded"}))
    r = quiet(run_script(listen, [CONV], env=env_for(hook_env, stub.url)))
    assert r.stdout == ""
    assert len(stub.requests("/wake/listen")) == 1


@pytest.mark.parametrize(
    "status,headers",
    [(401, {"WWW-Authenticate": "Bearer"}), (403, {}), (410, {"X-Coord-Reason": "ended"}), (410, {"X-Coord-Reason": "unregistered"})],
    ids=["401", "403", "410-ended", "410-unregistered"],
)
def test_401_403_410_exit_0_silently_and_every_time(listen, stub, hook_env, status, headers):
    stub.script("/wake/listen", listen_reply(status, "", **headers))
    env = env_for(hook_env, stub.url, client={"listen_retry_410_s": 0})
    for _ in range(2):  # no marker file: the second occurrence is as silent as the first
        r = quiet(run_script(listen, [CONV], env=env))
        assert r.stdout == ""
    assert len(stub.requests("/wake/listen")) == 2


def test_410_inside_the_race_window_is_retried_then_wakes(listen, stub, hook_env):
    stub.script(
        "/wake/listen",
        listen_reply(410, "", **{"X-Coord-Reason": "unregistered"}),
        listen_reply(410, "", **{"X-Coord-Reason": "ended"}),
        listen_reply(200, "2"),
    )
    t0 = time.monotonic()
    r = quiet(run_script(listen, [CONV], env=env_for(hook_env, stub.url)))
    assert r.stdout == wake_text(2)
    assert len(stub.requests("/wake/listen")) == 3
    assert time.monotonic() - t0 < 10


def test_x_coord_again_counts_parked_rounds_not_attempts(listen, stub, hook_env):
    """The server opts a session in on `X-Coord-Again` 1 only. A refused or failed attempt (410 inside the
    start window, 429, 5xx) is not a parked round, so the header stays 1 until a round ends 408."""
    stub.script(
        "/wake/listen",
        listen_reply(410, "", **{"X-Coord-Reason": "unregistered"}),
        listen_reply(429, "", **{"Retry-After": "1"}),
        listen_reply(503, "", **{"Retry-After": "1"}),
        listen_reply(408),
        listen_reply(408),
        listen_reply(200, "1"),
    )
    r = quiet(run_script(listen, [CONV], env=env_for(hook_env, stub.url)))
    assert r.stdout == wake_text(1)
    reqs = stub.requests("/wake/listen")
    assert [q.headers["x-coord-again"] for q in reqs] == ["1", "1", "1", "1", "2", "3"]


def test_a_5xx_after_a_parked_round_counts_and_an_immediate_failure_does_not(listen, stub, hook_env):
    """A parked round that a server restart cut short (a 503 after at least `client.listen_retry_410_s`) is a round: its
    successor must not send 1 again and re-opt-in a session that `a2a_wake_off` cleared. A 503 or a 410 that came
    back at once never parked and leaves the counter alone.

    The window is 4 s, not 2 s: the listener polls its curl child every `listen_poll_s` (1 s, the minimum) and measures
    a round with whole-second `date +%s`, so a reply that came back at once is seen as a round of 1 s, or 2 s when
    the poll crosses two second boundaries. With a 2 s window that made the test fail about one run in 30."""
    stub.script(
        "/wake/listen",
        listen_reply(410, "", **{"X-Coord-Reason": "unregistered"}),  # at once, inside the start window
        Reply(503, headers={"Retry-After": "1"}),  # at once
        Reply(503, headers={"Retry-After": "1"}, delay=5),  # held 5 s >= 4 s: it had been parked
        listen_reply(408),
        listen_reply(200, "1"),
    )
    r = quiet(run_script(listen, [CONV], env=env_for(hook_env, stub.url, client={"listen_retry_410_s": 4})))
    assert r.stdout == wake_text(1)
    reqs = stub.requests("/wake/listen")
    assert [q.headers["x-coord-again"] for q in reqs] == ["1", "1", "1", "2", "3"]


def test_410_stays_final_after_the_race_window(listen, stub, hook_env):
    stub.script("/wake/listen", listen_reply(410, "", **{"X-Coord-Reason": "unregistered"}))
    r = quiet(run_script(listen, [CONV], env=env_for(hook_env, stub.url, client={"listen_retry_410_s": 3}), timeout=30))
    assert r.stdout == ""
    reqs = stub.requests("/wake/listen")
    assert len(reqs) >= 2, "retried inside the window, final after it"
    assert len(reqs) <= 5


@pytest.mark.parametrize("status", [400, 404, 413])
def test_an_unlisted_client_error_exits_0_without_looping(listen, stub, hook_env, status):
    stub.script("/wake/listen", listen_reply(status))
    r = quiet(run_script(listen, [CONV], env=env_for(hook_env, stub.url)))
    assert r.stdout == ""
    assert len(stub.requests("/wake/listen")) == 1


# ---- 429, 5xx, no answer: back off, never wake ---------------------------------------------------


def gaps(reqs):
    return [b.at - a.at for a, b in zip(reqs, reqs[1:])]


def test_5xx_backs_off_with_doubling_delays_and_a_later_200_still_wakes(listen, stub, hook_env):
    stub.script("/wake/listen", listen_reply(503), listen_reply(500), listen_reply(502), listen_reply(200, "1"))
    r = quiet(run_script(listen, [CONV], env=env_for(hook_env, stub.url), timeout=40))
    assert r.stdout == wake_text(1)
    g = gaps(stub.requests("/wake/listen"))
    assert len(g) == 3
    assert 0.9 <= g[0] < 2.2 and 1.9 <= g[1] < 3.5 and 3.9 <= g[2] < 5.5, g


def test_a_retry_after_longer_than_the_backoff_is_honoured(listen, stub, hook_env):
    stub.script("/wake/listen", listen_reply(429, "", **{"Retry-After": "3"}), listen_reply(200, "1"))
    r = quiet(run_script(listen, [CONV], env=env_for(hook_env, stub.url)))
    assert r.stdout == wake_text(1)
    assert gaps(stub.requests("/wake/listen"))[0] >= 2.9


def test_the_backoff_is_capped(listen, stub, hook_env):
    stub.script("/wake/listen", *[listen_reply(500)] * 4, listen_reply(200, "1"))
    r = quiet(run_script(listen, [CONV], env=env_for(hook_env, stub.url, client={"listen_backoff_max_s": 2}), timeout=40))
    assert r.stdout == wake_text(1)
    assert all(g < 3.6 for g in gaps(stub.requests("/wake/listen")))


# ---- lifetime ------------------------------------------------------------------------------------


def test_the_lifetime_ends_with_the_expiry_line_and_exit_0(listen, stub, hook_env):
    stub.script("/wake/listen", listen_reply(408))
    t0 = time.monotonic()
    r = quiet(run_script(listen, [CONV], env=env_for(hook_env, stub.url, harness={"listen_max_s": 3}), timeout=30))
    assert r.stdout == EXPIRED
    # The script counts whole seconds (`date +%s`), so a lifetime of 3 s can end just over 2 s after the start.
    assert 1.9 <= time.monotonic() - t0 < 10


def test_the_lifetime_also_ends_a_round_that_is_parked(listen, stub, hook_env):
    stub.script("/wake/listen", Reply(408, delay=20))
    t0 = time.monotonic()
    r = quiet(run_script(listen, [CONV], env=env_for(hook_env, stub.url, client={"listen_round_s": 60}, harness={"listen_max_s": 2}), timeout=30))
    assert r.stdout == EXPIRED
    assert time.monotonic() - t0 < 10, "the round of 60 s must not outlive the lifetime"


def log_text(hook_env) -> str:
    path = hook_env.tmp / "state" / "agy-listen.log"
    return path.read_text() if path.exists() else ""


DEFAULT_START = "max=0s safety=604800s"


def started(hook_env) -> bool:
    return "start owner=" in log_text(hook_env)


@pytest.mark.parametrize("harness", [None, {"listen_max_s": 0}], ids=["default", "zero"])
def test_without_a_positive_lifetime_only_the_silent_safety_cap_applies(listen, stub, hook_env, harness):
    """No `listen_max_s` and `listen_max_s` 0 both mean no printed expiry: the log shows the 7 day silent cap.
    The old default logged max=43200s."""
    stub.script("/wake/listen", listen_reply(408))
    proc = start_script(listen, [CONV], env=env_for(hook_env, stub.url, harness=harness))
    try:
        wait_for(lambda: len(stub.requests("/wake/listen")) >= 2, 20, "empty rounds")
        assert DEFAULT_START in log_text(hook_env)
        assert proc.poll() is None, "the listener ended on its own with nothing pending"
    finally:
        kill_quietly(proc)


# Before WS-C `A2A_LISTEN_MAX_S` was an environment variable: an unusable value was logged and treated as unset,
# one above 7 days was clamped. It is `harnesses.antigravity.listen_max_s` of config.json now (file only, a
# security key, 0..604800, never above `listen_safety_cap_s`): any value outside that makes the whole file
# invalid, so the listener prints the one constant line and does nothing. Nothing is clamped or defaulted.

BAD_LIFETIMES = [
    pytest.param("abc", id="not-a-number"),
    pytest.param("12h", id="suffix"),
    pytest.param("5", id="a-string"),
    pytest.param(-5, id="negative"),
    pytest.param(1.5, id="fractional"),
    pytest.param(True, id="boolean"),
    pytest.param(None, id="null"),
    pytest.param(604801, id="over-the-hard-maximum"),
]


@pytest.mark.parametrize("value", BAD_LIFETIMES)
def test_an_unusable_lifetime_makes_the_file_invalid_and_the_listener_does_nothing(listen, stub, hook_env, value):
    env = env_for(hook_env, stub.url)
    write_raw(hook_env.config, json.dumps({"harnesses": {"antigravity": {"key_file": str(hook_env.key_file), "listen_max_s": value}}}))
    r = quiet(run_script(listen, [CONV], env=env))
    assert r.stdout == CONSTANT_LINE + "\n"
    assert stub.requests() == []
    assert "config.json is invalid" in log_text(hook_env)


def test_a_rejected_lifetime_is_never_echoed_into_the_log_or_the_output(listen, stub, hook_env):
    env = env_for(hook_env, stub.url)
    write_raw(hook_env.config, json.dumps({"harnesses": {"antigravity": {"key_file": str(hook_env.key_file), "listen_max_s": "zq-marker-7"}}}))
    r = quiet(run_script(listen, [CONV], env=env))
    assert "zq-marker-7" not in r.stdout and "zq-marker-7" not in log_text(hook_env)
    assert log_text(hook_env) != "", "the refusal is logged (the reason, the file and the fix)"


@pytest.mark.parametrize("value", [604801, 700000, 2592000], ids=["just-over", "over", "far-over"])
def test_a_lifetime_above_the_safety_cap_is_invalid_not_clamped(listen, stub, hook_env, value):
    """7 days (604800) is the maximum of the lifetime and of the cap: a longer one is outside the bounds.
    The old env reader clamped it to 604800 and logged it; the file is refused whole now."""
    env = env_for(hook_env, stub.url)
    write_raw(hook_env.config, json.dumps({"harnesses": {"antigravity": {"key_file": str(hook_env.key_file), "listen_max_s": value}}}))
    r = quiet(run_script(listen, [CONV], env=env))
    assert r.stdout == CONSTANT_LINE + "\n" and stub.requests() == []
    assert "clamped" not in log_text(hook_env)


def test_a_lifetime_below_the_cap_works_and_the_cap_is_at_most_7_days(listen, stub, hook_env):
    stub.script("/wake/listen", listen_reply(408))
    env = env_for(hook_env, stub.url, harness={"listen_max_s": 500000, "listen_safety_cap_s": 604800})
    proc = start_script(listen, [CONV], env=env)
    try:
        wait_for(lambda: started(hook_env), 20, "the start line")
        assert "max=500000s safety=604800s" in log_text(hook_env)
        assert proc.poll() is None
    finally:
        kill_quietly(proc)


def test_the_unmarked_env_variable_is_not_a_source_of_the_lifetime(listen, stub, hook_env):
    """A2A_LISTEN_MAX_S in the environment is ignored (a positive value lifts the pid-1 refusal, so it is a
    file-only security key): the log shows the default cap, and a run owned by pid 1 still refuses to start."""
    stub.script("/wake/listen", listen_reply(408))
    proc = start_script(listen, [CONV], env=env_for(hook_env, stub.url, A2A_LISTEN_MAX_S="2"))
    try:
        wait_for(lambda: started(hook_env), 20, "the start line")
        assert DEFAULT_START in log_text(hook_env)
        assert proc.poll() is None, "no expiry came from the variable"
    finally:
        kill_quietly(proc)
    r = quiet(run_script(listen, [CONV], env=env_for(hook_env, stub.url, A2A_LISTEN_MAX_S="2", A2A_OWNER_PID="1")))
    assert r.stdout == "" and "owner is pid 1" in log_text(hook_env)


def jumping_date(tmp: Path, jump: int):
    """A `date` whose `+%s` answers are real time on the first call (the script's start) and `jump` seconds later
    on every other call, so a lifetime of 60 s or more (the least the safety cap may be set to) runs out at the
    first check. Every other use of `date` (the log's time stamp) is the real command."""
    real = shutil.which("date")
    counter = tmp / "date-calls"
    body = (
        f'if [ "$1" = "+%s" ]; then\n'
        f'  n=$(cat "{counter}" 2>/dev/null || echo 0); echo $((n + 1)) > "{counter}"\n'
        f'  if [ "$n" = 0 ]; then exec {real} +%s; fi\n'
        f'  echo $(( $({real} +%s) + {jump} )); exit 0\n'
        f"fi\n"
        f'exec {real} "$@"\n'
    )
    return fake_tool(tmp / "datebin", "date", body).parent


def test_the_silent_safety_cap_ends_the_listener_with_no_output(listen, stub, hook_env):
    """Without a requested lifetime the listener still ends, but with nothing on stdout: no model wake. The
    least cap the schema allows is 60 s, so the clock is moved (a fake `date`) instead of waited for."""
    stub.script("/wake/listen", listen_reply(408))
    env = env_for(hook_env, stub.url, harness={"listen_safety_cap_s": 60}, PATH=path_with(jumping_date(hook_env.tmp, 100)))
    r = quiet(run_script(listen, [CONV], env=env, timeout=30))
    assert r.stdout == ""
    assert "safety cap of 60s reached, silent exit 0" in log_text(hook_env)


def test_the_silent_safety_cap_also_ends_a_round_that_is_parked(listen, stub, hook_env):
    stub.script("/wake/listen", Reply(408, delay=20))
    t0 = time.monotonic()
    env = env_for(hook_env, stub.url, client={"listen_round_s": 60}, harness={"listen_safety_cap_s": 60}, PATH=path_with(jumping_date(hook_env.tmp, 100)))
    r = quiet(run_script(listen, [CONV], env=env, timeout=30))
    assert r.stdout == ""
    assert time.monotonic() - t0 < 10


@pytest.mark.parametrize("cap", [0, 59, 604801, "7d", None, 1.5])
def test_a_safety_cap_outside_its_bounds_makes_the_file_invalid(listen, stub, hook_env, cap):
    env = env_for(hook_env, stub.url)
    write_raw(hook_env.config, json.dumps({"harnesses": {"antigravity": {"key_file": str(hook_env.key_file), "listen_safety_cap_s": cap}}}))
    r = quiet(run_script(listen, [CONV], env=env))
    assert r.stdout == CONSTANT_LINE + "\n" and stub.requests() == []


def test_an_explicit_lifetime_still_prints_the_line_whatever_the_safety_cap(listen, stub, hook_env):
    stub.script("/wake/listen", listen_reply(408))
    env = env_for(hook_env, stub.url, harness={"listen_max_s": 2, "listen_safety_cap_s": 1000})
    r = quiet(run_script(listen, [CONV], env=env, timeout=30))
    assert r.stdout == EXPIRED


def test_an_owner_of_pid_1_without_a_positive_lifetime_refuses_to_start(listen, stub, hook_env):
    """A reparented run has owner pid 1, which is always alive: nothing but the cap could end it."""
    r = quiet(run_script(listen, [CONV], env=env_for(hook_env, stub.url, A2A_OWNER_PID="1")))
    assert r.stdout == "" and stub.requests() == []
    assert "owner is pid 1" in log_text(hook_env)


def test_every_log_line_carries_the_conversation_tag_so_a_model_can_tell_its_own_lines(listen, stub, hook_env):
    """The log is shared by every listener on the machine; the skill tells the model to read only lines tagged
    with its own conversation id, so the refusal of another conversation's listener never reads as its own."""
    run_script(listen, [CONV], env=env_for(hook_env, stub.url, A2A_OWNER_PID="1"))
    lines = [line for line in log_text(hook_env).splitlines() if line]
    assert lines and all(f" conv={CONV} " in line for line in lines)
    refusal = [line for line in lines if "owner is pid 1" in line]
    assert len(refusal) == 1 and f"conv={CONV} owner is pid 1" in refusal[0]


def test_an_immediate_408_does_not_spin_hot_regression_guard(listen, stub, hook_env):
    """A regression guard, not a proof of the pause: a proxy that ignores X-Coord-Wait answers 408 at once, and
    the owner-watch `sleep` of the parked loop already paces the rounds. The one-second pause after a 408 that
    came back within the same second only closes the race where curl finishes before that loop's first check.
    This test fails if the loop ever spins."""
    stub.script("/wake/listen", listen_reply(408))
    r = quiet(run_script(listen, [CONV], env=env_for(hook_env, stub.url, harness={"listen_max_s": 3}), timeout=30))
    assert r.stdout == EXPIRED
    assert len(stub.requests("/wake/listen")) <= 6


def test_an_unlimited_listener_still_wakes_on_a_pending_task(listen, stub, hook_env):
    stub.script("/wake/listen", listen_reply(408), listen_reply(408), listen_reply(200, "2"))
    r = quiet(run_script(listen, [CONV], env=env_for(hook_env, stub.url, harness={"listen_max_s": 0}), timeout=30))
    assert r.stdout == wake_text(2)


# ---- input: the conversation id, the key, the URL -----------------------------------------------


@pytest.mark.parametrize(
    "args",
    [[], [""], ["-x"], ["bad id"], ["a" * 129], ["a/b"], ["$(id)"], [".hidden"], ["x;y"]],
    ids=["none", "empty", "dash", "space", "long", "slash", "subst", "dot-first", "semicolon"],
)
def test_a_missing_or_invalid_conversation_id_makes_no_call(listen, stub, hook_env, args):
    r = quiet(run_script(listen, args, env=env_for(hook_env, stub.url)))
    assert r.stdout == ""
    assert stub.requests() == []


def test_no_usable_key_makes_no_call(listen, stub, hook_env):
    hook_env.key_file.write_text("not a key\n")
    r = quiet(run_script(listen, [CONV], env=env_for(hook_env, stub.url)))
    assert r.stdout == "" and stub.requests() == []


def test_the_key_is_read_out_of_an_mcp_config_style_file(listen, stub, hook_env):
    cfg = hook_env.tmp / "mcp_config.json"
    cfg.write_text(f'{{"mcpServers": {{"a2a-coord": {{"headers": {{"Authorization": "Bearer {hook_env.key}"}}}}}}}}\n')
    cfg.chmod(0o600)
    stub.script("/wake/listen", listen_reply(200, "5"))
    env = env_for(hook_env, stub.url, harness={"key_file": str(cfg)})
    r = quiet(run_script(listen, [CONV], env=env))
    assert r.stdout == wake_text(5)
    assert stub.requests("/wake/listen")[0].headers["authorization"] == f"Bearer {hook_env.key}"


@pytest.mark.parametrize("url", ["ftp://127.0.0.1:1", "file:///etc/passwd", "http://x --config /etc/passwd", "127.0.0.1:8120"])
def test_a_url_that_is_not_plain_http_makes_the_file_invalid_and_no_call(listen, stub, hook_env, url):
    env = env_for(hook_env, stub.url)
    write_raw(hook_env.config, json.dumps({"client": {"server_url": url}, "harnesses": {"antigravity": {"key_file": str(hook_env.key_file)}}}))
    r = quiet(run_script(listen, [CONV], env=env))
    assert r.stdout == CONSTANT_LINE + "\n"
    assert stub.requests() == []


def test_the_script_reads_nothing_from_stdin_and_runs_with_a_closed_one(listen, stub, hook_env):
    stub.script("/wake/listen", listen_reply(200, "1"))
    r = subprocess.run(
        [DASH, str(listen), CONV], stdin=subprocess.DEVNULL, capture_output=True, text=True, env=env_for(hook_env, stub.url), timeout=30
    )
    assert r.returncode == 0 and r.stdout == wake_text(1) and r.stderr == ""


# ---- the key stays off argv and out of the environment ------------------------------------------


def test_the_key_reaches_curl_on_stdin_only(listen, stub, hook_env):
    stub.script("/wake/listen", Reply(408, delay=3))
    env = env_for(hook_env, stub.url, client={"listen_round_s": 5})
    env["A2A_API_KEY"] = hook_env.key  # a leaked variable must not reach curl either
    proc = start_script(listen, [CONV], env=env)
    try:
        curl = find_curl_child(proc.pid)
        needle = hook_env.key.encode()
        assert needle not in cmdline_of(proc.pid) and needle not in cmdline_of(curl)
        assert needle not in environ_of(curl)  # the script unsets the variable, so curl never gets it
        assert b"A2A_API_KEY" not in environ_of(curl)
        assert processes_with_bytes_in_cmdline(needle) == []
    finally:
        kill_quietly(proc)


# ---- the owner process --------------------------------------------------------------------------


@pytest.mark.parametrize("max_s", ["0", "3600"], ids=["unlimited", "long-bound"])
def test_the_listener_ends_silently_when_its_parent_is_killed(listen, stub, hook_env, max_s):
    """The owner watch is what ends an unlimited listener: with `listen_max_s` 0 it is the only exit."""
    stub.script("/wake/listen", Reply(408, delay=25))
    env = env_for(hook_env, stub.url, client={"listen_round_s": 60}, harness={"listen_max_s": int(max_s)})
    parent = subprocess.Popen(
        ["sh", "-c", f'"$0" "$1" "$2" & wait', DASH, str(listen), CONV],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        env=env,
    )
    try:
        wait_for(lambda: len(stub.requests("/wake/listen")) >= 1, 10, "the listener's first request")
        scripts = [p for p in descendants_of(parent.pid) if b"a2a-agy-listen" in cmdline_of(p)]
        assert scripts, "the listener is a child of the scratch parent"
        parent.send_signal(signal.SIGKILL)
        wait_for(lambda: not any(pid_alive(p) for p in scripts), 15, "the listener to notice its parent is gone")
    finally:
        kill_quietly(parent)


def test_the_listener_does_not_start_when_its_owner_is_not_alive(listen, stub, hook_env):
    dead = subprocess.Popen(["true"])
    dead.wait()
    r = quiet(run_script(listen, [CONV], env=env_for(hook_env, stub.url, A2A_OWNER_PID=str(dead.pid))))
    assert r.stdout == "" and stub.requests() == []


def test_a_sigterm_ends_the_listener_with_exit_0_and_no_output(listen, stub, hook_env):
    stub.script("/wake/listen", Reply(408, delay=20))
    proc = start_script(listen, [CONV], env=env_for(hook_env, stub.url, client={"listen_round_s": 60}))
    try:
        wait_for(lambda: len(stub.requests("/wake/listen")) >= 1, 10, "the first request")
        proc.send_signal(signal.SIGTERM)
        out, err = proc.communicate(timeout=10)
    finally:
        kill_quietly(proc)
    assert proc.returncode == 0 and out == "" and err == ""


# ---- the pid record the /clear cleanup of a2a-agy-session reads ----------------------------------


def listen_record(hook_env) -> Path:
    return hook_env.tmp / "state" / "agy-listen" / CONV


def test_the_listener_records_its_pid_while_it_runs_and_removes_it_on_sigterm(listen, stub, hook_env):
    """`$A2A_STATE_DIR/agy-listen/<conversation-id>` holds the listener's own pid: the SessionStart hook of
    the next conversation of the same agy process uses it to stop this one after a `/clear`."""
    stub.script("/wake/listen", Reply(408, delay=20))
    proc = start_script(listen, [CONV], env=env_for(hook_env, stub.url, client={"listen_round_s": 60}))
    try:
        wait_for(lambda: listen_record(hook_env).exists(), 10, "the pid record")
        assert listen_record(hook_env).read_text().strip() == str(proc.pid)
        assert oct(listen_record(hook_env).stat().st_mode & 0o777) == "0o600"
        proc.send_signal(signal.SIGTERM)
        out, err = proc.communicate(timeout=10)
    finally:
        kill_quietly(proc)
    assert (proc.returncode, out, err) == (0, "", "")
    assert not listen_record(hook_env).exists()


@pytest.mark.parametrize("status", [409, 401, 410])
def test_the_pid_record_is_removed_on_every_ordinary_exit(listen, stub, hook_env, status):
    stub.script("/wake/listen", listen_reply(status))
    r = quiet(run_script(listen, [CONV], env=env_for(hook_env, stub.url, client={"listen_retry_410_s": 1})))
    assert r.stdout == ""
    assert not listen_record(hook_env).exists()


def test_the_pid_record_is_removed_after_a_wake(listen, stub, hook_env):
    stub.script("/wake/listen", listen_reply(200, "2", **{"Content-Type": "text/plain"}))
    assert quiet(run_script(listen, [CONV], env=env_for(hook_env, stub.url))).stdout == wake_text(2)
    assert not listen_record(hook_env).exists()


def test_an_exiting_listener_leaves_the_record_of_a_newer_listener_alone(listen, stub, hook_env):
    """A superseded listener (409) must not delete the record its successor wrote for the same conversation."""
    stub.script("/wake/listen", Reply(408, delay=20))
    old = start_script(listen, [CONV], env=env_for(hook_env, stub.url, client={"listen_round_s": 60}))
    try:
        wait_for(lambda: listen_record(hook_env).exists(), 10, "the pid record")
        listen_record(hook_env).write_text("4242\n")  # the successor's pid, as it would have written it
        old.send_signal(signal.SIGTERM)
        old.communicate(timeout=10)
    finally:
        kill_quietly(old)
    assert listen_record(hook_env).read_text().strip() == "4242"
