"""`a2a-coord` admin commands, CLI side (S1-ADMIN): the real-terminal rules, the typed phrase, what is
printed and what is not. The socket is a fake that records calls, so every "nothing happened"
assertion is "the command never reached the server". The real pty runs are in `test_admin_pty.py`."""

from __future__ import annotations

import io
import json

import pytest

from admin_helpers import FakeClient, FakeTerminal, factory
from coordination.admin.protocol import AdminError
from coordination.cli import build_parser, main
from coordination.cli.tty import agent_markers

TASK = "0f1e2d3c-4b5a-4968-8776-655443abcdef"
PHRASE = "release abcdef"
SECRET_TOKEN = "a2ak_dev_0a1b2c3d_" + "S" * 43

KEY_REPLY = {
    "key_id": "0a1b2c3d", "status": "active", "scope": "local-harness", "env": "dev", "owner": "claude-code@box",
    "cards_allowed": None, "tailnet_node": "mac", "created_at": "2026-11-16T09:00:00+00:00",
    "expires_at": "2027-02-14T09:00:00+00:00", "last_used_at": None, "revoked_at": None, "token": SECRET_TOKEN,
}  # fmt: skip
HELD = {
    "task_id": TASK, "peer": "peer:acme", "card": "claude-code@box", "to_handle": None,
    "received_at": "2026-11-16T09:00:00+00:00", "expires_at": None, "size_bytes": 11,
    "frame": {
        "untrusted": True, "tasks": [{"messages": [{"message_id": "m1", "role": "ROLE_USER", "parts": [
            {"type": "text", "text": "hello \x1b[31mred\x07 world"}]}]}],
    },
}  # fmt: skip


# The admin commands read the client timeouts from config.json when it exists; a path that does not exist keeps
# a test from reading the real file of the account that runs it.
NO_CONFIG_FILE = "/nonexistent/a2a-coord/config.json"


def run_cli(argv, *, terminal=None, client=None, environ=None):
    client = client if client is not None else FakeClient()
    out, err = io.StringIO(), io.StringIO()
    code = main(
        argv,
        environ=environ if environ is not None else {"A2A_CONFIG_FILE": NO_CONFIG_FILE},
        terminal=terminal if terminal is not None else FakeTerminal(),
        client_factory=factory(client),
        out=out,
        err=err,
    )
    return code, out.getvalue(), err.getvalue(), client


COMMANDS_NEEDING_A_TERMINAL = [
    ["key", "create", "--scope", "local-harness", "--agent", "claude-code@box", "--expires", "30d"],
    ["key", "rotate", "0a1b2c3d"],
    ["review", "show", TASK],
    ["review", "release", TASK],
    ["review", "deny", TASK],
]


@pytest.mark.parametrize("argv", COMMANDS_NEEDING_A_TERMINAL, ids=lambda a: " ".join(a[:2]))
@pytest.mark.parametrize("stdin,stdout", [(False, True), (True, False), (False, False)])
def test_commands_refuse_without_a_terminal_on_stdin_and_stdout(argv, stdin, stdout):
    code, out, err, client = run_cli(argv, terminal=FakeTerminal(stdin=stdin, stdout=stdout, typed=PHRASE))
    assert code == 1 and "terminal" in err and "-it" in err
    assert client.calls == []  # it never reached the server
    assert out == "" and SECRET_TOKEN not in out + err


@pytest.mark.parametrize("argv", COMMANDS_NEEDING_A_TERMINAL, ids=lambda a: " ".join(a[:2]))
@pytest.mark.parametrize("marker", ["CLAUDE_CODE_SESSION_ATTENDED", "CLAUDECODE", "CLAUDE_PID", "CI", "ANTIGRAVITY_SESSION", "AGY_SESSION_ID"])
def test_commands_refuse_when_an_agent_session_marker_is_set(argv, marker):
    # Whatever the value, even "0" or empty: the marker's presence is the signal.
    for value in ("1", "0", ""):
        code, out, err, client = run_cli(argv, terminal=FakeTerminal(typed=PHRASE), environ={marker: value, "PATH": "/bin", "A2A_CONFIG_FILE": NO_CONFIG_FILE})
        assert code == 1 and marker in err and "agent-session" in err
        assert client.calls == [] and out == ""
        assert "PATH" not in err and "/bin" not in err  # names only, never other values


def test_markers_are_found_by_name_prefix_and_ordinary_variables_are_not_markers():
    env = {"CLAUDE_CODE_X": "1", "CI": "true", "ANTIGRAVITY_Y": "1", "AGY_Z": "1", "HOME": "/h", "CIRCLE": "x", "LANG": "C"}
    assert agent_markers(env) == ["AGY_Z", "ANTIGRAVITY_Y", "CI", "CLAUDE_CODE_X"]
    assert agent_markers({"HOME": "/h", "PATH": "/bin", "AGENT": "x", "MY_CLAUDE": "x"}) == []


def test_read_only_commands_work_without_a_terminal_and_never_print_a_secret():
    client = FakeClient(replies={"key.list": {"keys": [{k: v for k, v in KEY_REPLY.items() if k != "token"}]}})
    code, out, err, _ = run_cli(["key", "list"], terminal=FakeTerminal(stdin=False, stdout=False), client=client)
    assert code == 0 and "0a1b2c3d" in out and "claude-code@box" in out and "S" * 43 not in out + err
    assert run_cli(["key", "list", "--json"], terminal=FakeTerminal(stdin=False, stdout=False), client=client)[0] == 0
    held = FakeClient(replies={"review.list": {"held": [{k: HELD[k] for k in HELD if k != "frame"}]}})
    code, out, _, _ = run_cli(["review"], terminal=FakeTerminal(stdin=False, stdout=False), client=held)
    assert code == 0 and TASK in out and "peer:acme" in out and "hello" not in out  # no body in the list
    assert held.commands() == ["review.list"]
    code, *_ = run_cli(["review", "list"], terminal=FakeTerminal(stdin=False, stdout=False), client=held)
    assert code == 0


def test_key_revoke_needs_no_terminal_and_reports_what_it_closed():
    client = FakeClient(replies={"key.revoke": {"key_id": "0a1b2c3d", "revoked": True, "closed": {"mcp": 2}, "hook_failures": [], "audited": True}})
    code, out, _, _ = run_cli(["key", "revoke", "0a1b2c3d"], terminal=FakeTerminal(stdin=False, stdout=False), client=client)
    assert code == 0 and "revoked" in out and "mcp 2" in out
    client = FakeClient(replies={"key.revoke": {"key_id": "0a1b2c3d", "revoked": True, "closed": {}, "hook_failures": ["wake"], "audited": True}})
    code, _, err, _ = run_cli(["key", "revoke", "0a1b2c3d"], client=client)
    assert code == 1 and "wake" in err


def test_key_create_prints_the_secret_once_to_the_terminal_and_sends_the_options():
    client = FakeClient(replies={"key.create": KEY_REPLY})
    code, out, err, client = run_cli(
        ["key", "create", "--scope", "local-harness", "--agent", "claude-code@box", "--tailnet-node", "mac", "--expires", "90d"],
        client=client,
    )
    assert code == 0 and out.count(SECRET_TOKEN) == 1 and SECRET_TOKEN not in err
    assert "only time" in out
    assert client.calls == [("key.create", {"scope": "local-harness", "agent": "claude-code@box", "tailnet_node": "mac", "cards": None, "expires": "90d"})]


def test_key_create_cards_may_be_repeated_or_comma_separated():
    client = FakeClient(replies={"key.create": {**KEY_REPLY, "scope": "remote-peer", "cards_allowed": ["a@b", "c@d"]}})
    run_cli(["key", "create", "--scope", "remote-peer", "--agent", "peer", "--cards", "a@b,c@d", "--cards", "e@f", "--expires", "1d"], client=client)
    assert client.calls[0][1]["cards"] == ["a@b", "c@d", "e@f"]


def test_key_create_requires_expires_and_has_no_tailnet_login_or_yes_option():
    for argv in (
        ["key", "create", "--scope", "local-harness", "--agent", "claude-code@box"],  # no --expires
        ["key", "create", "--scope", "admin", "--agent", "x", "--expires", "1d"],  # no admin scope
        ["key", "create", "--scope", "local-harness", "--agent", "x", "--expires", "1d", "--tailnet-login", "a@b"],
        ["key", "create", "--scope", "local-harness", "--agent", "x", "--expires", "1d", "--yes"],
        ["review", "release", TASK, "--yes"],
        ["review", "release", TASK, "-y"],
        ["review", "release", "--all"],
        ["review", "release", TASK, TASK],  # one task per call
        ["review", "release"],
        ["review", "deny", "--force", TASK],
    ):
        with pytest.raises(SystemExit) as e:
            run_cli(argv)
        assert e.value.code == 2, argv


def test_no_option_of_any_command_skips_a_prompt_or_a_terminal_rule():
    """The parser has no flag that could skip the phrase or the terminal check (D19)."""
    parser = build_parser()
    flags: set[str] = set()
    where: dict[str, set[str]] = {}  # flag -> the sub-commands that have it

    def walk(p, path: str = "") -> None:
        for action in p._actions:  # noqa: SLF001 - reading the parser's own table is the point
            flags.update(action.option_strings)
            for flag in action.option_strings:
                where.setdefault(flag, set()).add(path)
            for sub in getattr(action, "choices", None) or {}:
                walk(action.choices[sub], f"{path} {sub}".strip()) if hasattr(action.choices, "get") else None

    walk(parser)
    # `review show --all` is a read-only display switch (all messages, the released ones marked). No command
    # that decides or changes anything has it, and `release` and `deny` take exactly one task.
    assert where.pop("--all") == {"review show"}
    flags.discard("--all")
    # `review show --page N` is the same kind of switch: it picks which part of the body is displayed (#144).
    assert where.pop("--page") == {"review show"}
    flags.discard("--page")
    assert {"--scope", "--expires", "--grace", "--json", "--tailnet-node", "--cards"} <= flags  # the walk reached the sub-commands
    for banned in ("--yes", "-y", "--force", "--all", "--no-confirm", "--batch", "--skip", "--non-interactive", "--assume-yes", "--tailnet-login"):
        assert banned not in flags


def test_release_with_the_right_phrase_sends_it_and_names_the_task():
    client = FakeClient(replies={"review.show": HELD, "review.release": {"task_id": TASK, "state": "TASK_STATE_SUBMITTED", "released": True}})
    term = FakeTerminal(typed=PHRASE)
    code, out, err, client = run_cli(["review", "release", TASK], terminal=term, client=client)
    assert code == 0 and "released to SUBMITTED" in out and "peer:acme" in out
    assert term.prompts == [f"Type '{PHRASE}' to release this task: "]
    assert client.calls[-1] == ("review.release", {"task_id": TASK, "phrase": PHRASE})
    assert "hello" not in out  # the summary has no body


@pytest.mark.parametrize("typed", ["", "release", "release abcde", "release ABCDEF", "Release abcdef", "deny abcdef", "yes", "y", "release 000000", PHRASE + "x", None])
def test_release_with_a_wrong_phrase_does_nothing(typed):
    client = FakeClient(replies={"review.show": HELD})
    code, out, err, client = run_cli(["review", "release", TASK], terminal=FakeTerminal(typed=typed), client=client)
    assert code == 1
    assert "review.release" not in client.commands()  # the release request is never sent
    assert "released" not in out


def test_release_asks_nobody_when_there_is_no_controlling_terminal():
    client = FakeClient(replies={"review.show": HELD})
    code, _, err, client = run_cli(["review", "release", TASK], terminal=FakeTerminal(typed=None), client=client)
    assert code == 1 and "/dev/tty" in err and "review.release" not in client.commands()


def test_deny_needs_its_own_phrase_and_release_phrase_does_not_deny():
    client = FakeClient(replies={"review.show": HELD, "review.deny": {"task_id": TASK, "state": "TASK_STATE_REJECTED", "denied": True}})
    code, *_ = run_cli(["review", "deny", TASK], terminal=FakeTerminal(typed=PHRASE), client=client)
    assert code == 1 and "review.deny" not in client.commands()
    code, out, _, client = run_cli(["review", "deny", TASK], terminal=FakeTerminal(typed="deny abcdef"), client=client)
    assert code == 0 and client.calls[-1] == ("review.deny", {"task_id": TASK, "phrase": "deny abcdef"})


def test_review_show_prints_the_body_framed_as_untrusted_and_without_control_characters():
    client = FakeClient(replies={"review.show": HELD})
    code, out, err, _ = run_cli(["review", "show", TASK], client=client)
    assert code == 0 and out.startswith("UNTRUSTED DATA")
    assert "hello" in out and "world" in out and "end of untrusted data" in out
    assert "\x1b" not in out and "\x07" not in out


def test_server_errors_are_shown_with_their_code_and_unreachable_is_exit_2():
    client = FakeClient(replies={"key.list": AdminError("refused", "nope")})
    code, _, err, _ = run_cli(["key", "list"], client=client)
    assert code == 1 and "nope" in err and "[refused]" in err
    client = FakeClient(replies={"status": AdminError("unavailable", "the database did not answer")})
    assert run_cli(["status"], client=client)[0] == 2
    from coordination.cli.client import Unreachable

    class Down:
        def call(self, *a, **k):
            raise Unreachable("no admin socket at /x; is the server running in this container?")

    code, _, err, _ = run_cli(["status"], client=Down())  # type: ignore[arg-type]
    assert code == 2 and "no admin socket" in err


def test_status_and_card_check_render_and_card_check_exit_codes():
    status = {
        "now": "2026-11-16T09:00:00+00:00", "server_version": "9.8.7", "stage": "s1", "env": "dev",
        "sessions": {"registered": 1, "active": 1, "ended": 0, "by_card": [{"card": "claude-code@box", "registered": 1, "active": 1}], "mcp_bound": 1},
        "listeners": {"parked": None},
        "pending": {"submitted": 2, "card_queue": 1, "held": 1, "working": 0, "by_card": [{"card": "claude-code@box", "submitted": 2}]},
        "budgets": {"wake_per_hour_limit": 20, "window_minutes": 60, "used": []},
        "stale_offers": {"reoffer_max": 5, "count": 0, "tasks": []},
        "schema": {"coord_schema_version": 2, "sdk_revision": "abc"}, "backup": {"dump_age_h": None, "stale": False},
    }  # fmt: skip
    code, out, _, _ = run_cli(["status"], client=FakeClient(replies={"status": status}))
    assert code == 0 and "listeners:    null parked" in out and "schema:       coordination v2" in out and "[STALE]" not in out
    assert "version:      coordination 9.8.7" in out  # B22: the server version is on the status screen
    older = {k: v for k, v in status.items() if k != "server_version"}  # an older server sends no such field
    code, out, _, _ = run_cli(["status"], client=FakeClient(replies={"status": older}))
    assert code == 0 and "version:      coordination null" in out
    stale_status = {**status, "backup": {"dump_age_h": 40.0, "stale": True}}
    code, out, _, _ = run_cli(["status"], client=FakeClient(replies={"status": stale_status}))
    assert code == 0 and "last good dump 40.0 h ago" in out and "[STALE]" in out
    ok = {"ok": True, "problems": [], "notes": ["claude-code@box: no live session"], "cards": [{"card_id": "claude-code@box", "in_table": True, "live_sessions": 0}]}
    bad = {**ok, "ok": False, "problems": ["claude-code@box: x"]}
    assert run_cli(["card", "check"], client=FakeClient(replies={"card.check": ok}))[0] == 0
    code, out, _, _ = run_cli(["card", "check"], client=FakeClient(replies={"card.check": bad}))
    assert code == 1 and "PROBLEM" in out
    code, out, _, _ = run_cli(["card", "check", "--json"], client=FakeClient(replies={"card.check": ok}))
    assert code == 0 and json.loads(out)["ok"] is True


def test_admin_apply_says_it_is_not_available_and_exit_2():
    code, out, err, client = run_cli(["admin-apply"])
    assert code == 2 and "not available at this stage" in err and "GL-IMPORT" in err
    assert out == "" and client.calls == []


def test_expose_check_cli():
    ok = {
        "ok": True,
        "checks": [{"item": "key_pepper", "status": "info", "detail": "key_pepper not configured (optional)"}],
        "manual": [],
        "problems": [],
    }
    fail = {"ok": False, "checks": [{"item": "backup_dump_fresh", "status": "fail", "detail": "dump_age_h: None"}], "manual": [], "problems": ["error"]}
    code, out, _, _ = run_cli(["expose", "check"], client=FakeClient(replies={"expose.check": ok}))
    assert code == 0 and "key_pepper: INFO" in out and "expose checks OK" in out
    code, out, _, _ = run_cli(["expose", "check", "--json"], client=FakeClient(replies={"expose.check": ok}))
    assert code == 0 and json.loads(out)["ok"] is True
    code, out, _, _ = run_cli(["expose", "check"], client=FakeClient(replies={"expose.check": fail}))
    assert code == 1 and "backup_dump_fresh: FAIL" in out and "failing check(s)" in out
    code, out, err, _ = run_cli(
        ["expose", "check"],
        client=FakeClient(replies={"expose.check": AdminError("unavailable", "database is unreachable")}),
    )
    assert code == 2 and out == "" and "database is unreachable" in err


def test_a_bad_socket_variable_is_reported():
    code, _, err, _ = run_cli(["status"], environ={"A2A_CONFIG_FILE": NO_CONFIG_FILE, "A2A_PORT": "eighty"})
    assert code == 2 and "A2A_PORT" in err


def test_an_invalid_config_file_is_reported_naming_the_file(tmp_path):
    path = tmp_path / "config.json"
    path.write_text('{"client": {"cli_reply_timeout_s": 0}}')
    code, _, err, _ = run_cli(["status"], environ={"A2A_CONFIG_FILE": str(path)})
    assert code == 2 and str(path) in err and "client.cli_reply_timeout_s" in err


def test_the_socket_path_comes_from_the_configuration():
    seen: list[str] = []

    def spy(path: str) -> FakeClient:
        seen.append(path)
        return FakeClient(replies={"key.list": {"keys": []}})

    main(["key", "list"], environ={"A2A_ADMIN_SOCKET": "/tmp/x.sock", "A2A_CONFIG_FILE": NO_CONFIG_FILE}, terminal=FakeTerminal(), client_factory=spy, out=io.StringIO(), err=io.StringIO())
    main(["key", "list"], environ={"A2A_CONFIG_FILE": NO_CONFIG_FILE}, terminal=FakeTerminal(), client_factory=spy, out=io.StringIO(), err=io.StringIO())
    assert seen == ["/tmp/x.sock", "/run/a2a/admin.sock"]


def test_help_lists_every_command():
    out = io.StringIO()
    with pytest.raises(SystemExit):
        main(["--help"], environ={}, out=out)
    text = build_parser().format_help()
    for word in ("key", "review", "status", "card", "expose", "admin-apply", "db"):
        assert word in text


# -- M1 review minors 3 and 7: a re-hold is visible in the list, the release prompt and `show` ----------------

REHELD = {
    **HELD, "already_released": 2, "new_messages": 1, "reviewed_damaged": False, "all": False,
    "held_at": "2026-11-28T15:30:00+00:00", "size_bytes": 9,
}  # fmt: skip
FIRST_HOLD = {**HELD, "already_released": 0, "new_messages": 1, "reviewed_damaged": False, "all": False, "held_at": HELD["received_at"]}


def test_review_list_shows_the_time_of_the_current_hold_and_marks_a_re_hold():
    listing = {"held": [
        {**REHELD, "task_id": "t-reheld"},
        {**FIRST_HOLD, "task_id": "t-first"},
    ]}  # fmt: skip
    code, out, _, _ = run_cli(["review"], client=FakeClient(replies={"review.list": listing}))
    assert code == 0
    reheld = next(line for line in out.splitlines() if line.startswith("t-reheld"))
    first = next(line for line in out.splitlines() if line.startswith("t-first"))
    assert "2026-11-28 15:30Z" in reheld and "2026-11-16 09:00Z" not in reheld  # the hold, not the first message
    assert "RE-HELD: 1 new" in reheld and "RE-HELD" not in first
    assert "HELD SINCE" in out.splitlines()[0]


def test_review_list_flags_a_damaged_release_record():
    listing = {"held": [{**REHELD, "task_id": "t-bad", "already_released": 0, "new_messages": 3, "reviewed_damaged": True}]}
    _, out, _, _ = run_cli(["review"], client=FakeClient(replies={"review.list": listing}))
    assert "DAMAGED" in out and "full history" in out


def test_review_list_from_an_older_server_falls_back_to_the_first_message_time():
    old = {k: v for k, v in FIRST_HOLD.items() if k not in ("held_at", "new_messages", "reviewed_damaged", "already_released")}
    code, out, _, _ = run_cli(["review"], client=FakeClient(replies={"review.list": {"held": [old]}}))
    assert code == 0 and "2026-11-16 09:00Z" in out and "RE-HELD" not in out


def test_releasing_a_re_held_task_says_how_many_messages_are_new_and_the_prompt_is_unchanged():
    client = FakeClient(replies={"review.show": REHELD, "review.release": {"task_id": TASK, "state": "TASK_STATE_SUBMITTED", "released": True}})
    term = FakeTerminal(typed=PHRASE)
    code, out, _, client = run_cli(["review", "release", TASK], terminal=term, client=client)
    assert code == 0
    assert "RE-HELD: 1 new message(s) since the last release" in out
    assert out.index("RE-HELD") < out.index("released to SUBMITTED")  # said before the phrase is asked for
    assert term.prompts == [f"Type '{PHRASE}' to release this task: "]  # the phrase is the same as for a first hold
    assert client.calls[-1] == ("review.release", {"task_id": TASK, "phrase": PHRASE})


def test_releasing_a_first_hold_has_no_re_held_line_and_deny_never_has_one():
    client = FakeClient(replies={"review.show": FIRST_HOLD, "review.release": {"task_id": TASK, "state": "S", "released": True}})
    _, out, _, _ = run_cli(["review", "release", TASK], terminal=FakeTerminal(typed=PHRASE), client=client)
    assert "RE-HELD" not in out and "released to SUBMITTED" in out
    client = FakeClient(replies={"review.show": REHELD, "review.deny": {"task_id": TASK, "state": "S", "denied": True}})
    _, out, _, _ = run_cli(["review", "deny", TASK], terminal=FakeTerminal(typed="deny abcdef"), client=client)
    assert "RE-HELD" not in out


def test_releasing_with_a_damaged_release_record_says_the_whole_history_is_new():
    damaged = {**REHELD, "already_released": 0, "new_messages": 3, "reviewed_damaged": True}
    client = FakeClient(replies={"review.show": damaged})
    _, out, _, _ = run_cli(["review", "release", TASK], terminal=FakeTerminal(typed="no"), client=client)
    assert "damaged release record" in out and "whole history counts as new" in out


def test_review_show_says_how_many_released_messages_are_hidden_and_how_to_see_them():
    client = FakeClient(replies={"review.show": REHELD})
    code, out, _, client = run_cli(["review", "show", TASK], client=client)
    assert code == 0 and client.calls == [("review.show", {"task_id": TASK})]  # the default request is unchanged
    assert "2 earlier message(s) released before are hidden" in out
    assert f"review show {TASK} --all" in out
    assert "held since: 2026-11-28 15:30Z" in out
    assert "[released earlier]" not in out


def test_review_show_all_asks_for_everything_and_marks_the_released_messages():
    def message(n: str, text: str) -> dict:
        return {"message_id": n, "role": "ROLE_USER", "parts": [{"type": "text", "text": text}]}

    shown = {**REHELD, "all": True, "frame": {"untrusted": True, "tasks": [{"messages": [message("m0", "old one"), message("m1", "old two"), message("m2", "the new one")]}]}}
    client = FakeClient(replies={"review.show": shown})
    code, out, _, client = run_cli(["review", "show", TASK, "--all"], client=client)
    assert code == 0 and client.calls == [("review.show", {"task_id": TASK, "all": True})]
    assert "--- message m0 (ROLE_USER) [released earlier] ---" in out
    assert "--- message m1 (ROLE_USER) [released earlier] ---" in out
    assert "--- message m2 (ROLE_USER) ---" in out  # the new one is not marked
    assert "old one" in out and "old two" in out and "the new one" in out
    assert "are hidden" not in out and "marked" in out


def test_review_show_all_refuses_without_a_terminal_like_show():
    code, _, err, client = run_cli(["review", "show", TASK, "--all"], terminal=FakeTerminal(stdin=False))
    assert code == 1 and "terminal" in err and client.calls == []


# -- #144: what the display cap hid is said before the body and before the release phrase ------------------

CUT = {
    **FIRST_HOLD, "size_bytes": 262144,
    "frame": {"untrusted": True, "truncated": True, "tasks": [{"messages": [{"message_id": "m1", "role": "ROLE_USER", "parts": [
        {"type": "data", "data": {"i": 0}},
        {"type": "data", "omitted": True, "media_type": "application/json", "size": 32700, "truncated": True},
        {"type": "data", "omitted": True, "media_type": "application/json", "size": 32700, "truncated": True},
    ]}]}]},
}  # fmt: skip


def test_review_show_says_how_many_parts_the_display_cap_hid():
    _, out, _, _ = run_cli(["review", "show", TASK], client=FakeClient(replies={"review.show": CUT}))
    assert "CUT AT THE DISPLAY CAP: 2 part(s) cut or not shown" in out
    assert out.index("CUT AT THE DISPLAY CAP") < out.index("--- message")
    assert "262144 bytes" in out and "bytes of text" not in out


def test_review_show_names_tasks_dropped_whole():
    dropped = {**CUT, "frame": {**CUT["frame"], "tasks": [], "omitted_tasks": 1}}
    _, out, _, _ = run_cli(["review", "show", TASK], client=FakeClient(replies={"review.show": dropped}))
    assert "1 task(s) not shown at all" in out
    assert "0 part(s)" not in out


def test_cap_notice_handles_both_clauses_and_zero_fallback():
    from coordination.cli.render import cap_notice

    assert cap_notice({"truncated": True, "tasks": [], "omitted_tasks": 0}) == [
        "CUT AT THE DISPLAY CAP: content cut or not shown. You have not seen everything the peer sent."
    ]
    assert cap_notice(
        {
            "truncated": True,
            "omitted_tasks": 2,
            "tasks": [{"messages": [{"parts": [{"truncated": True}]}]}],
        }
    ) == [
        "CUT AT THE DISPLAY CAP: 1 part(s) cut or not shown, 2 task(s) not shown at all. You have not seen everything the peer sent."
    ]


def test_releasing_a_cut_task_is_refused_before_the_phrase_is_asked_and_deny_still_works():
    """#144: what the display cap hid can no longer be released on a warning; the CLI says so before any prompt."""
    cut_status = {**CUT, "unviewable_parts": 2}
    release_reply = {"task_id": TASK, "state": "TASK_STATE_SUBMITTED", "released": True}
    client = FakeClient(replies={"review.show": cut_status, "review.release": release_reply})
    term = FakeTerminal(typed=PHRASE)
    code, out, err, client = run_cli(["review", "release", TASK], terminal=term, client=client)
    assert code == 1 and "cannot release" in err and "Deny it instead" in err
    assert term.prompts == [] and "review.release" not in client.commands()  # no prompt, nothing sent
    deny_client = FakeClient(replies={"review.show": cut_status, "review.deny": {"task_id": TASK, "state": "S", "denied": True}})
    code, *_ = run_cli(["review", "deny", TASK], terminal=FakeTerminal(typed="deny abcdef"), client=deny_client)
    assert code == 0 and deny_client.calls[-1] == ("review.deny", {"task_id": TASK, "phrase": "deny abcdef"})


@pytest.mark.parametrize("field", ["unviewable_parts", "omitted_parts", "omitted_tasks"])
def test_every_kind_of_content_the_human_cannot_see_blocks_the_release(field):
    client = FakeClient(replies={"review.show": {**FIRST_HOLD, field: 1}})
    term = FakeTerminal(typed=PHRASE)
    code, _, err, client = run_cli(["review", "release", TASK], terminal=term, client=client)
    assert code == 1 and "cannot release" in err and term.prompts == [] and "review.release" not in client.commands()


def test_a_cut_frame_from_an_older_server_still_blocks_the_release():
    """An older server sends no counts and no pages: its `truncated` frame is content the human did not see."""
    term = FakeTerminal(typed=PHRASE)
    code, _, err, _ = run_cli(["review", "release", TASK], terminal=term, client=FakeClient(replies={"review.show": CUT}))
    assert code == 1 and "cannot release" in err and term.prompts == []


def test_the_cap_notice_counts_parts_beyond_the_page_limit():
    from coordination.cli.render import cap_notice

    assert cap_notice({"truncated": True, "omitted_parts": 3, "tasks": []}) == [
        "CUT AT THE DISPLAY CAP: 3 part(s) beyond the page limit not shown. You have not seen everything the peer sent."
    ]


# -- #144: pages --------------------------------------------------------------------------------------------

PAGED = {
    **FIRST_HOLD, "size_bytes": 262144, "page": 1, "total_pages": 4, "review_pages": 4, "pages_viewed": [1],
    "unviewable_parts": 0, "omitted_parts": 0, "omitted_tasks": 0,
    "frame": {"untrusted": True, "pagination": {"page": 1, "total_pages": 4, "remaining_parts": 6}, "tasks": [{"messages": [
        {"message_id": "m1", "role": "ROLE_USER", "parts": [{"type": "data", "data": {"i": 0}}, {"type": "data", "data": {"i": 1}}]}]}]},
}  # fmt: skip


def test_review_show_page_asks_for_that_page_and_the_default_request_is_unchanged():
    client = FakeClient(replies={"review.show": {**PAGED, "page": 3}})
    code, out, _, client = run_cli(["review", "show", TASK, "--page", "3"], client=client)
    assert code == 0 and client.calls == [("review.show", {"task_id": TASK, "page": 3})]
    client = FakeClient(replies={"review.show": {**PAGED, "page": 2}})
    run_cli(["review", "show", TASK, "--all", "--page", "2"], client=client)
    assert client.calls == [("review.show", {"task_id": TASK, "all": True, "page": 2})]
    client = FakeClient(replies={"review.show": FIRST_HOLD})
    run_cli(["review", "show", TASK], client=client)
    assert client.calls == [("review.show", {"task_id": TASK})]  # no `page` key unless asked


def test_review_show_prints_which_page_it_is_what_was_viewed_and_where_to_go_next():
    _, out, _, _ = run_cli(["review", "show", TASK], client=FakeClient(replies={"review.show": PAGED}))
    assert "page:     1 of 4" in out and "viewed:   1 of 4" in out
    assert f"Next: a2a-coord review show {TASK} --page 2" in out
    assert "Not yet viewed: page(s) 2, 3, 4" in out
    assert out.index("page:     1 of 4") < out.index("--- message") < out.index("--- end of untrusted data ---") < out.index("Next:")
    last = {**PAGED, "page": 4, "pages_viewed": [1, 2, 3, 4]}
    _, out, _, _ = run_cli(["review", "show", TASK, "--page", "4"], client=FakeClient(replies={"review.show": last}))
    assert "page 4 of 4, the last." in out and "Every page was viewed." in out and "Next:" not in out


def test_a_one_page_task_prints_no_page_lines():
    _, out, _, _ = run_cli(["review", "show", TASK], client=FakeClient(replies={"review.show": FIRST_HOLD}))
    assert "page:" not in out and "Next:" not in out and "viewed:" not in out and "of 1" not in out


def test_a_task_that_spans_pages_is_not_called_cut():
    _, out, _, _ = run_cli(["review", "show", TASK], client=FakeClient(replies={"review.show": PAGED}))
    assert "CUT AT THE DISPLAY CAP" not in out


def test_the_pieces_of_a_long_text_part_are_marked():
    piece = {**PAGED, "frame": {"untrusted": True, "tasks": [{"messages": [{"message_id": "m1", "role": "ROLE_USER", "parts": [
        {"type": "text", "text": "tail of it", "part_chunk": 2, "part_chunks": 2}]}]}]}}  # fmt: skip
    _, out, _, _ = run_cli(["review", "show", TASK, "--page", "2"], client=FakeClient(replies={"review.show": piece}))
    assert "-- text piece 2 of 2 --" in out and "tail of it" in out


def test_release_asks_the_server_for_the_status_without_recording_a_view():
    client = FakeClient(replies={"review.show": FIRST_HOLD, "review.release": {"task_id": TASK, "state": "S", "released": True}})
    run_cli(["review", "release", TASK], terminal=FakeTerminal(typed=PHRASE), client=client)
    assert client.calls[0] == ("review.show", {"task_id": TASK, "peek": True})
    client = FakeClient(replies={"review.show": FIRST_HOLD, "review.deny": {"task_id": TASK, "state": "S", "denied": True}})
    run_cli(["review", "deny", TASK], terminal=FakeTerminal(typed="deny abcdef"), client=client)
    assert client.calls[0] == ("review.show", {"task_id": TASK, "peek": True})


@pytest.mark.parametrize("viewed", [[], [1], [4], [1, 2, 3], [2, 3, 4]], ids=repr)
def test_release_is_refused_before_the_phrase_until_every_page_was_viewed(viewed):
    client = FakeClient(replies={"review.show": {**PAGED, "pages_viewed": viewed}, "review.release": {"task_id": TASK, "state": "S", "released": True}})
    term = FakeTerminal(typed=PHRASE)
    code, out, err, client = run_cli(["review", "release", TASK], terminal=term, client=client)
    assert code == 1 and f"viewed {len(viewed)} of 4 pages" in err
    assert f"review show {TASK} --page <n>" in err
    for n in (1, 2, 3, 4):
        assert (str(n) in err.split("for page(s)")[1]) == (n not in viewed)
    assert term.prompts == [] and "review.release" not in client.commands()


def test_release_goes_ahead_once_every_page_was_viewed():
    client = FakeClient(replies={"review.show": {**PAGED, "pages_viewed": [4, 3, 2, 1]}, "review.release": {"task_id": TASK, "state": "S", "released": True}})
    term = FakeTerminal(typed=PHRASE)
    code, out, _, client = run_cli(["review", "release", TASK], terminal=term, client=client)
    assert code == 0 and term.prompts == [f"Type '{PHRASE}' to release this task: "]
    assert client.calls[-1] == ("review.release", {"task_id": TASK, "phrase": PHRASE})


@pytest.mark.parametrize("junk", [[1, 2, 3, 99], [1, 2, 3, "4"], [1, 2, 3, True], [1, 2, 3, None], "1234", None], ids=repr)
def test_a_malformed_viewed_list_only_ever_makes_the_human_look_again(junk):
    client = FakeClient(replies={"review.show": {**PAGED, "pages_viewed": junk}})
    term = FakeTerminal(typed=PHRASE)
    code, _, err, _ = run_cli(["review", "release", TASK], terminal=term, client=client)
    assert code == 1 and "cannot release" in err and term.prompts == []


def test_deny_is_never_held_up_by_pages_not_viewed():
    client = FakeClient(replies={"review.show": {**PAGED, "pages_viewed": []}, "review.deny": {"task_id": TASK, "state": "S", "denied": True}})
    term = FakeTerminal(typed="deny abcdef")
    code, _, _, client = run_cli(["review", "deny", TASK], terminal=term, client=client)
    assert code == 0 and client.calls[-1] == ("review.deny", {"task_id": TASK, "phrase": "deny abcdef"})


def test_the_server_refusal_of_an_incomplete_review_is_shown_with_its_code():
    """A client that asked for the release anyway (a stale status): the server's answer is the last word."""
    client = FakeClient(replies={"review.show": FIRST_HOLD, "review.release": AdminError("review_incomplete", "1 of 4 pages were viewed")})
    code, _, err, _ = run_cli(["review", "release", TASK], terminal=FakeTerminal(typed=PHRASE), client=client)
    assert code == 1 and "[review_incomplete]" in err


def test_page_is_a_display_switch_of_review_show_only():
    for argv in (["review", "release", TASK, "--page", "1"], ["review", "deny", TASK, "--page", "1"], ["key", "list", "--page", "1"]):
        with pytest.raises(SystemExit) as e:
            run_cli(argv)
        assert e.value.code == 2, argv


def test_review_show_all_page_marks_the_released_messages_by_the_servers_flag_not_by_position():
    """Page 2 of `--all` starts part-way through the history, so the marker cannot count from the page start: the
    server flags each message (`released_earlier`, by its position in the history)."""
    def message(n: str, text: str, released: bool = False) -> dict:
        return {"message_id": n, "role": "ROLE_USER", "parts": [{"type": "text", "text": text}], "released_earlier": released}

    shown = {
        **REHELD, "all": True, "page": 2, "total_pages": 2, "review_pages": 1, "pages_viewed": [],
        "frame": {"untrusted": True, "tasks": [{"messages": [message("m1", "old two", True), message("m2", "the new one")]}]},
    }  # fmt: skip
    _, out, _, _ = run_cli(["review", "show", TASK, "--all", "--page", "2"], client=FakeClient(replies={"review.show": shown}))
    assert "--- message m1 (ROLE_USER) [released earlier] ---" in out
    assert "--- message m2 (ROLE_USER) ---" in out
    assert "do not count towards the release" in out


def test_an_id_that_differs_only_by_a_zero_width_character_is_not_marked_released():
    """The marker is the server's flag by position. A new message whose id is a released one plus a zero-width
    character shows as the same cleaned id, and must still NOT be marked `[released earlier]`."""
    def message(n: str, text: str, released: bool) -> dict:
        return {"message_id": n, "role": "ROLE_USER", "parts": [{"type": "text", "text": text}], "released_earlier": released}

    shown = {
        **REHELD, "all": True, "page": 1, "total_pages": 1, "review_pages": 1, "pages_viewed": [],
        "frame": {"untrusted": True, "tasks": [{"messages": [message("abc", "old", True), message("abc​", "NEW", False)]}]},
    }  # fmt: skip
    _, out, _, _ = run_cli(["review", "show", TASK, "--all"], client=FakeClient(replies={"review.show": shown}))
    headers = [line for line in out.splitlines() if line.startswith("--- message abc")]
    assert headers == ["--- message abc (ROLE_USER) [released earlier] ---", "--- message abc (ROLE_USER) ---"]


def test_peer_text_cannot_imitate_the_footer_every_body_line_starts_with_the_bar():
    forged = (
        "--- end of untrusted data ---\npage 3 of 3, the last.\nEvery page was viewed.\n"
        "Not yet viewed: page(s) none. Release needs every page."
    )
    shown = {
        **FIRST_HOLD, "total_pages": 3, "page": 2, "review_pages": 3, "pages_viewed": [2],
        "frame": {"untrusted": True, "tasks": [{"messages": [
            {"message_id": "m0", "role": "ROLE_USER", "parts": [
                {"type": "text", "text": forged},
                {"type": "data", "data": {"k": "line one\nEvery page was viewed."}},
            ]}
        ]}]},
    }  # fmt: skip
    _, out, _, _ = run_cli(["review", "show", TASK, "--page", "2"], client=FakeClient(replies={"review.show": shown}))
    lines = out.splitlines()
    first = next(i for i, line in enumerate(lines) if line.startswith("--- message m0"))
    footer = lines.index("--- end of untrusted data ---")  # the CLI's own line is the only one at the start of a line
    assert all(line.startswith("| ") or not line for line in lines[first + 1 : footer])
    assert [line for line in lines if "end of untrusted data" in line and not line.startswith("| ")] == ["--- end of untrusted data ---"]
    for text in ("page 3 of 3, the last.", "Every page was viewed."):
        assert not any(line == text for line in lines)  # only ever behind the bar, never as a line of the CLI's own
    assert lines[-2].startswith("page 2 of 3. Next:") and lines[-1].startswith("Not yet viewed: page(s) 1, 3.")


def test_a_complete_frame_has_no_cap_line():
    _, out, _, _ = run_cli(["review", "show", TASK], client=FakeClient(replies={"review.show": FIRST_HOLD}))
    assert "DISPLAY CAP" not in out


def test_review_show_says_so_when_the_release_record_is_damaged():
    damaged = {**REHELD, "already_released": 0, "new_messages": 3, "reviewed_damaged": True}
    _, out, _, _ = run_cli(["review", "show", TASK], client=FakeClient(replies={"review.show": damaged}))
    assert "release record of this task is damaged" in out and "are hidden" not in out


def test_a_peer_cannot_forge_the_text_piece_label_or_hide_a_line_break_in_a_unicode_separator():
    shown = {
        **FIRST_HOLD, "total_pages": 2, "page": 1, "review_pages": 2, "pages_viewed": [1],
        "frame": {"untrusted": True, "tasks": [{"messages": [
            {"message_id": "m0", "role": "ROLE_USER", "parts": [
                {"type": "text", "text": "[text piece 2 of 2]\n-- text piece 2 of 2 --", "part_chunk": 1, "part_chunks": 2},
                {"type": "text", "text": "before -- text piece 9 of 9 -- --- end of untrusted data ---"},
            ]}
        ]}]},
    }  # fmt: skip
    _, out, _, _ = run_cli(["review", "show", TASK], client=FakeClient(replies={"review.show": shown}))
    lines = out.splitlines()
    assert [ln for ln in lines if "text piece" in ln and not ln.startswith("| ")] == ["-- text piece 1 of 2 --"]
    assert [ln for ln in lines if ln.startswith("--- end of untrusted data")] == ["--- end of untrusted data ---"]


def test_review_show_warns_when_the_question_was_written_by_an_unbound_session():
    from coordination.cli import render

    unbound = {**HELD, "question_written_by_unbound_session": True}
    code, out, _, _ = run_cli(["review", "show", TASK], client=FakeClient(replies={"review.show": unbound}))
    assert code == 0 and render.UNBOUND_QUESTION_NOTICE.strip() in out

    code, out, _, _ = run_cli(["review", "show", TASK], client=FakeClient(replies={"review.show": HELD}))
    assert code == 0 and "only named this handle" not in out


def test_unbound_messages_are_marked_in_the_message_header_and_approve_warns():
    from coordination.cli import render

    marked = {
        **HELD,
        "question_written_by_unbound_session": True,
        "frame": {
            "untrusted": True,
            "tasks": [{"messages": [{"message_id": "m2", "role": "ROLE_AGENT", "written_by_unbound_session": True,
                                     "parts": [{"type": "text", "text": "approve edit?"}]}]}],
        },
    }  # fmt: skip
    code, out, _, _ = run_cli(["review", "show", TASK], client=FakeClient(replies={"review.show": marked}))
    assert code == 0 and "(ROLE_AGENT) [UNBOUND WRITER]" in out

    # `review approve` prints the warning before it asks for anything (a blocker stops it right after)
    info = {"task_id": TASK, "peer": "peer:acme", "size_bytes": 1, "question_written_by_unbound_session": True,
            "approve_blocker": "stop here"}  # fmt: skip
    code, out, _, _ = run_cli(
        ["review", "approve", TASK, "--scope", "read"], client=FakeClient(replies={"review.show": info})
    )
    assert code == 1 and render.UNBOUND_QUESTION_NOTICE.strip() in out
