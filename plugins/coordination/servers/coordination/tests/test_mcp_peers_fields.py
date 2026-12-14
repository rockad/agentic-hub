"""WS1: `a2a_peers` (`alias`, `state`, `state_at`, `PEERS_NOTICE`), `a2a_hello` (`alias`), and `_bind` ordering."""

from __future__ import annotations

import hashlib
from datetime import timedelta

import pytest
import sqlalchemy as sa
from conftest import run
from mcp_helpers import CARD_AGY, CARD_CLAUDE, H_AGY, H_CLAUDE, H_CLAUDE2, make_env

from coordination import tunables
from coordination.identity import AliasRegistry
from coordination.mcp.tools import PEERS_NOTICE, McpTools
from coordination.store.tables import sessions


@pytest.fixture
def env(pg_db):
    return make_env(pg_db)


def _bound(env, handle=H_CLAUDE):
    env.add_session(handle)
    c = env.client()
    c.initialize(env.keys.claude)
    hello = c.call(env.keys.claude, "a2a_hello", {"handle": handle})
    assert not hello.is_error, hello.text
    return c


def _post_state(client, token: str, session_id: str, state: str):
    return client.http.post(
        "/sessions/state",
        json={"session_id": session_id, "state": state},
        headers={"Authorization": f"Bearer {token}"},
    )


def test_peers_returns_alias_state_and_state_at_and_keeps_self_unchanged(env):
    c = _bound(env, H_CLAUDE)
    aliases = AliasRegistry(env.engine, env.clock, audit=env.audit_log)

    # Register two Claude siblings via /sessions so we can drive POST /sessions/state, plus an agy session.
    r_idle = c.http.post(
        "/sessions",
        json={"card": CARD_CLAUDE, "harness_session_id": "sid-idle-1111", "name_hint": "idle-one"},
        headers={"Authorization": f"Bearer {env.keys.claude}"},
    )
    assert r_idle.status_code == 201
    h_idle = r_idle.json()["handle"]

    r_work = c.http.post(
        "/sessions",
        json={"card": CARD_CLAUDE, "harness_session_id": "sid-work-2222", "name_hint": "work-one"},
        headers={"Authorization": f"Bearer {env.keys.claude}"},
    )
    assert r_work.status_code == 201
    h_work = r_work.json()["handle"]

    env.add_session(H_CLAUDE2)  # NULL state
    env.add_session(H_AGY)
    ended_h = f"{CARD_CLAUDE}/ended~eeee0001"
    env.add_session(ended_h, ended=True)

    assert _post_state(c, env.keys.claude, "sid-idle-1111", "idle").status_code == 200
    assert _post_state(c, env.keys.claude, "sid-work-2222", "working").status_code == 200
    state_time = env.clock.now().isoformat()

    # Set awaiting_human directly on H_AGY via set_respond_state
    run(env.service._dir.set_respond_state(H_AGY, "awaiting_human", env.clock.now()))
    run(aliases.set_alias("worker", h_work, actor="admin:uid1000"))

    res = c.call(env.keys.claude, "a2a_peers")
    assert not res.is_error
    assert set(res.data["self"]) == {"handle", "card", "liveness", "listener_parked"}
    assert "alias" not in res.data["self"]
    assert "state" not in res.data["self"]
    assert "state_at" not in res.data["self"]

    by_handle = {
        s["handle"]: s
        for card in res.data["cards"]
        for s in card["sessions"]
    }
    assert ended_h not in by_handle
    assert by_handle[h_idle]["state"] == "idle"
    assert by_handle[h_idle]["state_at"] == state_time
    assert by_handle[h_idle]["alias"] is None

    assert by_handle[h_work]["state"] == "working"
    assert by_handle[h_work]["state_at"] == state_time
    assert by_handle[h_work]["alias"] == "worker"

    assert by_handle[H_CLAUDE2]["state"] == "unknown"
    assert by_handle[H_CLAUDE2]["state_at"] is None
    assert by_handle[H_CLAUDE2]["alias"] is None

    assert by_handle[H_AGY]["state"] == "awaiting_human"
    assert by_handle[H_AGY]["state_at"] == state_time
    assert by_handle[H_AGY]["alias"] is None


def test_peers_derives_unknown_when_working_exceeds_state_working_max_s(pg_db):
    env = make_env(pg_db, state_working_max_s=120)
    tunables.install(env.config)
    c = _bound(env, H_CLAUDE)

    r_work = c.http.post(
        "/sessions",
        json={"card": CARD_CLAUDE, "harness_session_id": "sid-work-9999", "name_hint": "stale-work"},
        headers={"Authorization": f"Bearer {env.keys.claude}"},
    )
    h_work = r_work.json()["handle"]
    assert _post_state(c, env.keys.claude, "sid-work-9999", "working").status_code == 200
    started_at = env.clock.now().isoformat()

    # Exactly at limit (120 s): still working
    env.clock.advance(seconds=120)
    by_h = {s["handle"]: s for card in c.call(env.keys.claude, "a2a_peers").data["cards"] for s in card["sessions"]}
    assert by_h[h_work]["state"] == "working"
    assert by_h[h_work]["state_at"] == started_at

    # Past limit (121 s): derived as unknown, state_at still preserved
    env.clock.advance(seconds=1)
    by_h = {s["handle"]: s for card in c.call(env.keys.claude, "a2a_peers").data["cards"] for s in card["sessions"]}
    assert by_h[h_work]["state"] == "unknown"
    assert by_h[h_work]["state_at"] == started_at


def test_peers_notice_mentions_aliases_and_states_as_unproven_labels():
    assert PEERS_NOTICE.isascii() and "\n" not in PEERS_NOTICE
    assert "Aliases and states are labels" in PEERS_NOTICE
    assert "reported by the session or its harness" in PEERS_NOTICE
    assert "not proof of anything" in PEERS_NOTICE


def test_a2a_hello_includes_alias_none_or_registered_name(env):
    env.add_session(H_CLAUDE)
    c = env.client()
    c.initialize(env.keys.claude)
    first = c.call(env.keys.claude, "a2a_hello", {"handle": H_CLAUDE})
    assert not first.is_error
    assert first.data["alias"] is None

    aliases = AliasRegistry(env.engine, env.clock, audit=env.audit_log)
    run(aliases.set_alias("pm", H_CLAUDE, actor="admin:uid1000"))

    second = c.call(env.keys.claude, "a2a_hello", {"handle": H_CLAUDE})
    assert not second.is_error
    assert second.data["alias"] == "pm"


def test_bind_updates_persisted_binder_resets_state_on_rebind_and_orders_before_unbind_others(env, monkeypatch):
    env.add_session(H_CLAUDE, harness_session_id="sid-bind-1")
    app = env.app()
    c1 = env.client(app)
    c1.initialize(env.keys.claude)
    assert not c1.call(env.keys.claude, "a2a_hello", {"handle": H_CLAUDE}).is_error

    sid1_sha = hashlib.sha256(c1.session_id.encode()).hexdigest()
    (row1,) = env.session_rows()
    assert row1.bound_mcp_sid_sha256 == sid1_sha
    assert row1.rebound_at == env.clock.now()
    first_rebound_at = row1.rebound_at

    # Set state to idle via POST /sessions/state, then re-hello with same Mcp-Session-Id:
    # rebound_at and state must NOT change.
    assert _post_state(c1, env.keys.claude, "sid-bind-1", "idle").status_code == 200
    env.clock.advance(seconds=30)
    assert not c1.call(env.keys.claude, "a2a_hello", {"handle": H_CLAUDE}).is_error
    (row_same,) = env.session_rows()
    assert row_same.bound_mcp_sid_sha256 == sid1_sha
    assert row_same.rebound_at == first_rebound_at
    assert row_same.state == "idle"

    # Now bind with a different Mcp-Session-Id and verify ordering: bind_mcp_session runs BEFORE unbind_others,
    # while holding bind_lock(H_CLAUDE).
    events: list[str] = []
    from coordination.identity.registry import SessionRegistry
    from coordination.mcp.sessions import McpSessions

    orig_bind_mcp = SessionRegistry.bind_mcp_session
    orig_unbind = McpSessions.unbind_others

    async def tracked_bind_mcp(self, handle, sid_sha256):
        assert self.bind_lock(handle).locked(), "bind_lock must be held across bind_mcp_session"
        events.append("bind_mcp_session")
        return await orig_bind_mcp(self, handle, sid_sha256)

    def tracked_unbind(self, handle, card_id, session_id):
        events.append("unbind_others")
        return orig_unbind(self, handle, card_id, session_id)

    monkeypatch.setattr(SessionRegistry, "bind_mcp_session", tracked_bind_mcp)
    monkeypatch.setattr(McpSessions, "unbind_others", tracked_unbind)

    env.clock.advance(seconds=30)
    c2 = env.client(app)
    c2.initialize(env.keys.claude)
    assert not c2.call(env.keys.claude, "a2a_hello", {"handle": H_CLAUDE}).is_error

    assert events == ["bind_mcp_session", "unbind_others"]
    sid2_sha = hashlib.sha256(c2.session_id.encode()).hexdigest()
    (row2,) = env.session_rows()
    assert row2.bound_mcp_sid_sha256 == sid2_sha
    assert row2.rebound_at == env.clock.now()
    assert row2.rebound_at > first_rebound_at
    assert row2.state is None
    assert row2.state_at == env.clock.now()
