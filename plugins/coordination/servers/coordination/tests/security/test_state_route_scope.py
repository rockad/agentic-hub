"""Security tests for `POST /sessions/state`: scope gating, no session oracle, strict body."""

from __future__ import annotations

import uuid

import pytest
import sqlalchemy as sa
from conftest import run
from coordination.store.tables import sessions
from mcp_helpers import CARD_CLAUDE, make_env


@pytest.fixture
def env(pg_db):
    return make_env(pg_db)


def test_only_local_harness_reaches_sessions_state(env):
    c = env.client()
    body = {"session_id": "3f2a9c1d-1111-4222-8333-444455556666", "state": "working"}

    # Missing / invalid key -> 401
    assert c.http.post("/sessions/state", json=body).status_code == 401
    assert c.http.post("/sessions/state", json=body, headers={"Authorization": "Bearer a2ak_dev_00000000_invalid"}).status_code == 401

    # remote-peer and status-client -> 403
    for token in (env.keys.peer, env.keys.status):
        r = c.http.post("/sessions/state", json=body, headers={"Authorization": f"Bearer {token}"})
        assert r.status_code == 403


def test_unknown_and_ended_sessions_reveal_nothing(env):
    c = env.client()
    hsid = "3f2a9c1d-1111-4222-8333-444455556666"
    reg = c.http.post(
        "/sessions",
        json={"card": CARD_CLAUDE, "harness_session_id": hsid, "name_hint": "s"},
        headers={"Authorization": f"Bearer {env.keys.claude}"},
    )
    handle = reg.json()["handle"]
    env.end_session(handle)

    r_unknown = c.http.post(
        "/sessions/state",
        json={"session_id": str(uuid.uuid4()), "state": "working"},
        headers={"Authorization": f"Bearer {env.keys.claude}"},
    )
    r_ended = c.http.post(
        "/sessions/state",
        json={"session_id": hsid, "state": "working"},
        headers={"Authorization": f"Bearer {env.keys.claude}"},
    )
    assert r_unknown.status_code == 200 and r_unknown.json() == {}
    assert r_ended.status_code == 200 and r_ended.json() == {}


@pytest.mark.parametrize("bad_state", ["awaiting_human", "ended", "unknown", "bogus", ""])
def test_non_hook_states_return_400_and_write_nothing(env, bad_state):
    c = env.client()
    hsid = "3f2a9c1d-1111-4222-8333-444455556666"
    reg = c.http.post(
        "/sessions",
        json={"card": CARD_CLAUDE, "harness_session_id": hsid, "name_hint": "s"},
        headers={"Authorization": f"Bearer {env.keys.claude}"},
    )
    handle = reg.json()["handle"]

    r = c.http.post(
        "/sessions/state",
        json={"session_id": hsid, "state": bad_state},
        headers={"Authorization": f"Bearer {env.keys.claude}"},
    )
    assert r.status_code == 400 and r.json()["code"] == "invalid_request"

    async def read_state():
        async with env.engine.connect() as conn:
            return (await conn.execute(sa.select(sessions.c.state).where(sessions.c.handle == handle))).scalar_one()

    assert run(read_state()) is None
