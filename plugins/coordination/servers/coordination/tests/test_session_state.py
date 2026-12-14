"""WS1 session state register tests (`POST /sessions/state`, F5 guard, revive, bind_mcp_session, display_state)."""

from __future__ import annotations

import gc
import hashlib
import uuid
from datetime import timedelta

import pytest
import sqlalchemy as sa
from a2a.types import a2a_pb2 as pb
from conftest import run
from mcp_helpers import (
    CARD_AGY,
    CARD_CLAUDE,
    H_CLAUDE2,
    local_caller,
    make_env,
    peer_caller,
)

from coordination.identity.state import (
    AWAITING_HUMAN,
    ENDED,
    IDLE,
    UNKNOWN,
    WORKING,
    display_state,
)
from coordination.store.tables import sessions

HSID = "3f2a9c1d-1111-4222-8333-444455556666"
HSID_OTHER = "9b4e7a02-1111-4222-8333-444455556666"


@pytest.fixture
def env(pg_db):
    return make_env(pg_db)


def _auth(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def _register(client, token: str, hsid: str = HSID, card: str = CARD_CLAUDE, name_hint: str = "worker") -> str:
    r = client.http.post(
        "/sessions",
        json={"card": card, "harness_session_id": hsid, "name_hint": name_hint},
        headers=_auth(token),
    )
    assert r.status_code in (200, 201), r.text
    return r.json()["handle"]


def _post_state(client, token: str, body: object):
    return client.http.post("/sessions/state", json=body, headers=_auth(token))


def _row(env, handle: str):
    async def go():
        async with env.engine.connect() as conn:
            return (await conn.execute(sa.select(sessions).where(sessions.c.handle == handle))).one()

    return run(go())


def test_hook_state_transitions_and_noop_preserves_state_at(env):
    c = env.client()
    handle = _register(c, env.keys.claude)
    assert _row(env, handle).state is None

    # NULL -> working
    r = _post_state(c, env.keys.claude, {"session_id": HSID, "state": WORKING})
    assert r.status_code == 200 and r.json() == {}
    row = _row(env, handle)
    t1 = env.clock.now()
    assert row.state == WORKING and row.state_at == t1

    # working -> working (no-op leaves state_at unchanged)
    env.clock.advance(minutes=2)
    r = _post_state(c, env.keys.claude, {"session_id": HSID, "state": WORKING})
    assert r.status_code == 200 and r.json() == {}
    row = _row(env, handle)
    assert row.state == WORKING and row.state_at == t1

    # working -> idle
    env.clock.advance(minutes=1)
    t2 = env.clock.now()
    r = _post_state(c, env.keys.claude, {"session_id": HSID, "state": IDLE})
    assert r.status_code == 200 and r.json() == {}
    row = _row(env, handle)
    assert row.state == IDLE and row.state_at == t2

    # idle -> idle (no-op leaves state_at unchanged)
    env.clock.advance(minutes=3)
    r = _post_state(c, env.keys.claude, {"session_id": HSID, "state": IDLE})
    assert r.status_code == 200 and r.json() == {}
    row = _row(env, handle)
    assert row.state == IDLE and row.state_at == t2

    # idle -> working
    env.clock.advance(minutes=1)
    t3 = env.clock.now()
    r = _post_state(c, env.keys.claude, {"session_id": HSID, "state": WORKING})
    assert r.status_code == 200 and r.json() == {}
    row = _row(env, handle)
    assert row.state == WORKING and row.state_at == t3


def test_f5_guard_preserves_awaiting_human_while_bound_input_required_exists(env):
    c = env.client()
    handle = _register(c, env.keys.claude)
    env.add_session(H_CLAUDE2)
    sender = local_caller(CARD_CLAUDE, H_CLAUDE2)
    recipient = local_caller(CARD_CLAUDE, handle)

    # Create a local task bound to `handle` and move it to INPUT_REQUIRED (hold IS NULL)
    task = env.send(sender, handle, "question?")
    run(env.service.respond(recipient, task.id, "input_required", text="which option?"))

    run(env.service._dir.set_respond_state(handle, AWAITING_HUMAN, env.clock.now()))
    before = _row(env, handle)
    assert before.state == AWAITING_HUMAN

    # Both idle and working must leave awaiting_human and state_at untouched
    env.clock.advance(minutes=5)
    for hook_state in (IDLE, WORKING):
        r = _post_state(c, env.keys.claude, {"session_id": HSID, "state": hook_state})
        assert r.status_code == 200 and r.json() == {}
        after = _row(env, handle)
        assert after.state == AWAITING_HUMAN
        assert after.state_at == before.state_at


def test_f5_guard_allows_transition_when_task_is_held_reassigned_terminal_or_submitted(env):
    c = env.client()
    handle = _register(c, env.keys.claude)
    env.add_session(H_CLAUDE2)
    sender = local_caller(CARD_CLAUDE, H_CLAUDE2)
    recipient = local_caller(CARD_CLAUDE, handle)

    # 1. Held remote task in INPUT_REQUIRED (hold = 'quarantine') does NOT block transition
    held = env.send(peer_caller((CARD_CLAUDE,)), handle, "remote hello")
    assert held.status.state == pb.TaskState.TASK_STATE_INPUT_REQUIRED
    run(env.service._dir.set_respond_state(handle, AWAITING_HUMAN, env.clock.now()))
    env.clock.advance(minutes=1)
    assert _post_state(c, env.keys.claude, {"session_id": HSID, "state": IDLE}).status_code == 200
    assert _row(env, handle).state == IDLE

    # 2. Task bound to ANOTHER handle does NOT block transition
    other_task = env.send(local_caller(CARD_CLAUDE, handle), H_CLAUDE2, "for two")
    run(env.service.respond(local_caller(CARD_CLAUDE, H_CLAUDE2), other_task.id, "input_required", text="?"))
    run(env.service._dir.set_respond_state(handle, AWAITING_HUMAN, env.clock.now()))
    env.clock.advance(minutes=1)
    assert _post_state(c, env.keys.claude, {"session_id": HSID, "state": WORKING}).status_code == 200
    assert _row(env, handle).state == WORKING

    # 3. Local task in SUBMITTED / WORKING does NOT block transition
    submitted = env.send(sender, handle, "submitted task")
    run(env.service._dir.set_respond_state(handle, AWAITING_HUMAN, env.clock.now()))
    env.clock.advance(minutes=1)
    assert _post_state(c, env.keys.claude, {"session_id": HSID, "state": IDLE}).status_code == 200
    assert _row(env, handle).state == IDLE

    run(env.service.respond(recipient, submitted.id, "working"))
    run(env.service._dir.set_respond_state(handle, AWAITING_HUMAN, env.clock.now()))
    env.clock.advance(minutes=1)
    assert _post_state(c, env.keys.claude, {"session_id": HSID, "state": IDLE}).status_code == 200
    assert _row(env, handle).state == IDLE

    # 4. Task moved from INPUT_REQUIRED to terminal (COMPLETED / FAILED / REJECTED / CANCELED) unblocks
    for terminal_state in ("completed", "failed", "rejected"):
        t = env.send(sender, handle, f"to {terminal_state}")
        run(env.service.respond(recipient, t.id, "input_required", text="need info"))
        run(env.service._dir.set_respond_state(handle, AWAITING_HUMAN, env.clock.now()))
        follow = pb.Message(message_id=str(uuid.uuid4()), context_id=t.context_id, task_id=t.id, role=pb.Role.ROLE_USER)
        follow.parts.add(text="here is the answer")
        run(env.service.send_message(sender, CARD_CLAUDE, follow))
        run(env.service.respond(recipient, t.id, terminal_state, text="done"))
        env.clock.advance(minutes=1)
        assert _post_state(c, env.keys.claude, {"session_id": HSID, "state": WORKING}).status_code == 200
        assert _row(env, handle).state == WORKING

    t_cancel = env.send(sender, handle, "to cancel")
    run(env.service.respond(recipient, t_cancel.id, "input_required", text="need info"))
    run(env.service._dir.set_respond_state(handle, AWAITING_HUMAN, env.clock.now()))
    run(env.service.cancel_task(sender, t_cancel.id))
    env.clock.advance(minutes=1)
    assert _post_state(c, env.keys.claude, {"session_id": HSID, "state": IDLE}).status_code == 200
    assert _row(env, handle).state == IDLE


def test_noop_writes_count_toward_rate_limit(pg_db):
    local_env = make_env(pg_db, state_write_limit_per_min=3)
    c = local_env.client()
    handle = _register(c, local_env.keys.claude)
    assert _post_state(c, local_env.keys.claude, {"session_id": HSID, "state": IDLE}).status_code == 200
    t0 = _row(local_env, handle).state_at
    local_env.clock.advance(seconds=10)
    assert _post_state(c, local_env.keys.claude, {"session_id": HSID, "state": IDLE}).status_code == 200
    assert _post_state(c, local_env.keys.claude, {"session_id": HSID, "state": IDLE}).status_code == 200
    assert _row(local_env, handle).state_at == t0

    limited = _post_state(c, local_env.keys.claude, {"session_id": HSID, "state": WORKING})
    assert limited.status_code == 429
    assert int(limited.headers["retry-after"]) >= 1
    assert _row(local_env, handle).state == IDLE  # not applied

    # Window clears after 60s
    local_env.clock.advance(seconds=61)
    assert _post_state(c, local_env.keys.claude, {"session_id": HSID, "state": WORKING}).status_code == 200
    assert _row(local_env, handle).state == WORKING


def test_ended_unknown_and_wrong_card_sessions_fail_open_with_200_empty(env):
    c = env.client()
    handle = _register(c, env.keys.claude)
    assert _post_state(c, env.keys.claude, {"session_id": HSID, "state": WORKING}).status_code == 200
    before = _row(env, handle)

    # Ended session
    env.end_session(handle)
    env.clock.advance(minutes=1)
    r_ended = _post_state(c, env.keys.claude, {"session_id": HSID, "state": IDLE})
    assert r_ended.status_code == 200 and r_ended.json() == {}
    after = _row(env, handle)
    assert after.state == before.state and after.state_at == before.state_at

    # Unknown session_id
    r_unknown = _post_state(c, env.keys.claude, {"session_id": str(uuid.uuid4()), "state": WORKING})
    assert r_unknown.status_code == 200 and r_unknown.json() == {}

    # Session belonging to another card (antigravity@box queried with claude key)
    agy_hsid = "aaaaaaaa-1111-4222-8333-444455556666"
    agy_handle = _register(c, env.keys.agy, hsid=agy_hsid, card=CARD_AGY)
    r_wrong = _post_state(c, env.keys.claude, {"session_id": agy_hsid, "state": WORKING})
    assert r_wrong.status_code == 200 and r_wrong.json() == {}
    assert _row(env, agy_handle).state is None


@pytest.mark.parametrize(
    "body",
    [
        {},
        {"session_id": HSID},
        {"state": WORKING},
        {"session_id": HSID, "state": AWAITING_HUMAN},
        {"session_id": HSID, "state": "invalid"},
        {"session_id": HSID, "state": ""},
        {"session_id": "", "state": WORKING},
        {"session_id": "bad session!", "state": WORKING},
        {"session_id": HSID, "state": WORKING, "prompt": "secret"},
        {"session_id": 123, "state": WORKING},
        {"session_id": HSID, "state": 123},
        [],
        "text",
    ],
)
def test_bad_state_bodies_return_400_invalid_request(env, body):
    c = env.client()
    handle = _register(c, env.keys.claude)
    r = _post_state(c, env.keys.claude, body)
    assert r.status_code == 400
    assert r.headers["content-type"].startswith("application/problem+json")
    assert r.json()["code"] == "invalid_request"
    assert _row(env, handle).state is None


def test_revive_resets_state_and_sets_state_at_and_revived_at(env):
    c = env.client()
    handle = _register(c, env.keys.claude)
    _post_state(c, env.keys.claude, {"session_id": HSID, "state": WORKING})
    assert _row(env, handle).state == WORKING

    env.clock.advance(minutes=10)
    env.end_session(handle)

    env.clock.advance(minutes=5)
    t_revive = env.clock.now()
    reg = c.http._transport.app.state.identity.registry  # type: ignore[union-attr]
    assert run(reg.revive(handle)) is True
    row = _row(env, handle)
    assert row.ended_at is None
    assert row.state is None
    assert row.state_at == t_revive
    assert row.revived_at == t_revive


def test_bind_mcp_session_atomic_persisted_binder_behavior(env):
    c = env.client()
    handle = _register(c, env.keys.claude)
    _post_state(c, env.keys.claude, {"session_id": HSID, "state": WORKING})
    reg = c.http._transport.app.state.identity.registry  # type: ignore[union-attr]

    sid1 = hashlib.sha256(b"mcp-session-1").hexdigest()
    sid2 = hashlib.sha256(b"mcp-session-2").hexdigest()

    # NULL -> sid1 counts as different: sets bound_mcp_sid_sha256, rebound_at = now, resets state = None
    env.clock.advance(minutes=3)
    t1 = env.clock.now()
    assert run(reg.bind_mcp_session(handle, sid1)) is True
    row1 = _row(env, handle)
    assert row1.bound_mcp_sid_sha256 == sid1
    assert row1.rebound_at == t1
    assert row1.state is None
    assert row1.state_at == t1

    # Set state again, then rebind with SAME sid1 -> rebound_at and state untouched
    env.clock.advance(minutes=2)
    _post_state(c, env.keys.claude, {"session_id": HSID, "state": IDLE})
    t_idle = env.clock.now()
    env.clock.advance(minutes=4)
    assert run(reg.bind_mcp_session(handle, sid1)) is False
    row2 = _row(env, handle)
    assert row2.bound_mcp_sid_sha256 == sid1
    assert row2.rebound_at == t1
    assert row2.state == IDLE
    assert row2.state_at == t_idle

    # Different sid2 -> updates bound_mcp_sid_sha256, rebound_at = now, state = None, state_at = now
    env.clock.advance(minutes=1)
    t2 = env.clock.now()
    assert run(reg.bind_mcp_session(handle, sid2)) is True
    row3 = _row(env, handle)
    assert row3.bound_mcp_sid_sha256 == sid2
    assert row3.rebound_at == t2
    assert row3.state is None
    assert row3.state_at == t2


def test_display_state_unit_cases_and_working_max_s_leaves_db_untouched(env):
    now = env.clock.now()
    assert display_state(ended=True, state=WORKING, state_at=now, now=now) == ENDED
    assert display_state(ended=True, state=AWAITING_HUMAN, state_at=now, now=now) == ENDED
    assert display_state(ended=False, state=None, state_at=None, now=now) == UNKNOWN
    assert display_state(ended=False, state=IDLE, state_at=now - timedelta(hours=10), now=now) == IDLE
    assert display_state(ended=False, state=AWAITING_HUMAN, state_at=now - timedelta(hours=10), now=now) == AWAITING_HUMAN
    assert display_state(ended=False, state=WORKING, state_at=now - timedelta(seconds=3600), now=now, working_max_s=3600) == WORKING
    assert display_state(ended=False, state=WORKING, state_at=now - timedelta(seconds=3601), now=now, working_max_s=3600) == UNKNOWN

    # DB state and state_at remain untouched after elapsed state_working_max_s
    c = env.client()
    handle = _register(c, env.keys.claude)
    _post_state(c, env.keys.claude, {"session_id": HSID, "state": WORKING})
    t_work = _row(env, handle).state_at
    env.clock.advance(seconds=3601)
    row = _row(env, handle)
    assert row.state == WORKING and row.state_at == t_work
    assert display_state(ended=False, state=row.state, state_at=row.state_at, now=env.clock.now()) == UNKNOWN


def test_bind_locks_are_shared_while_held_and_reclaimed_when_unreferenced(env):
    reg = env.client().http._transport.app.state.identity.registry  # type: ignore[union-attr]
    assert reg.engine is env.engine
    lock1 = reg.bind_lock("claude-code@box/a~11111111")
    lock2 = reg.bind_lock("claude-code@box/a~11111111")
    assert lock1 is lock2
    assert len(reg._bind_locks) == 1

    del lock1, lock2
    gc.collect()
    assert len(reg._bind_locks) == 0


def test_rate_limited_state_writes_short_circuit_before_querying_db(pg_db, monkeypatch):
    from coordination.identity.registry import SessionRegistry

    local_env = make_env(pg_db, state_write_limit_per_min=2)
    c = local_env.client()
    _register(c, local_env.keys.claude)

    assert _post_state(c, local_env.keys.claude, {"session_id": HSID, "state": WORKING}).status_code == 200
    assert _post_state(c, local_env.keys.claude, {"session_id": HSID, "state": IDLE}).status_code == 200

    calls = 0
    orig = SessionRegistry.by_harness_session

    async def spy_lookup(self, card_id: str, harness_session_id: str):
        nonlocal calls
        calls += 1
        return await orig(self, card_id, harness_session_id)

    monkeypatch.setattr(SessionRegistry, "by_harness_session", spy_lookup)
    limited = _post_state(c, local_env.keys.claude, {"session_id": HSID, "state": WORKING})
    assert limited.status_code == 429
    assert int(limited.headers["retry-after"]) >= 1
    assert calls == 0
