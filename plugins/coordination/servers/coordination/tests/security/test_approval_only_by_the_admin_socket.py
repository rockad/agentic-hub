"""Security invariant (M-6, F7, spec 12.4): approvals come only from the admin socket."""

from __future__ import annotations

import re

import pytest
from conftest import PLUGIN_DIR
from coordination.admin.protocol import COMMANDS
from coordination.app import build_server_app
from coordination.service.states import TRANSITIONS, Actor, State

TEN = [
    "a2a_hello",
    "a2a_inbox",
    "a2a_get",
    "a2a_wait",
    "a2a_peers",
    "a2a_runs",
    "a2a_wake_off",
    "a2a_send",
    "a2a_respond",
    "a2a_cancel",
]


def test_no_http_route_or_mcp_tool_grants_an_approval(pg_db):
    from mcp_helpers import make_env

    app = build_server_app(pg_db(allow_writes=True, status_enabled=True))
    paths = [getattr(r, "path", "") for r in app.routes]
    assert len(paths) >= 8
    assert not [p for p in paths if re.search(r"approv|grant|releas|review|admin", p, re.IGNORECASE)], paths

    env = make_env(pg_db)
    c = env.client()
    c.initialize(env.keys.claude)
    assert [t["name"] for t in c.tools(env.keys.claude)] == TEN


def test_admin_socket_command_allowlist_matches_spec_and_omits_release_act():
    expected = {
        "key.create", "key.list", "key.rotate", "key.revoke",
        "alias.set", "alias.list", "alias.release", "alias.rebind",
        "review.list", "review.show", "review.release", "review.deny",
        "review.approve", "review.revoke", "review.approvals",
        "status", "card.check", "expose.check",
    }
    assert set(COMMANDS) == expected
    assert "review.release_act" not in COMMANDS


def test_only_admin_input_required_to_submitted_was_added_to_transitions():
    assert (State.INPUT_REQUIRED, State.SUBMITTED, Actor.ADMIN) in TRANSITIONS
    assert {a for f, t, a in TRANSITIONS if f is State.QUARANTINED and t is State.SUBMITTED} == {Actor.ADMIN}
    assert {a for f, t, a in TRANSITIONS if f is State.INPUT_REQUIRED and t is State.SUBMITTED} == {
        Actor.ORIGINATOR,
        Actor.ADMIN,
    }


def test_server_api_section_9_carries_f7_amendments():
    spec = PLUGIN_DIR / "docs" / "specs" / "server-api.md"
    if not spec.is_file():
        pytest.skip("docs/ is outside the image build context; the CI checkout run covers it")
    text = spec.read_text(encoding="utf-8")
    assert "The server never becomes a second approval path for cognitive-engine" in text
    assert (
        "A task approval is written only by the admin Unix socket after a typed phrase on a terminal (`review approve`)"
        in text
    )
    assert "`review release` does not approve the content; approval comes only from `review approve`." in text
