"""Security invariant (R-m1, spec 12.4): rebounding `peer_handle` ends carry-over (`peer_rebound`)."""

from __future__ import annotations

import sqlalchemy as sa
from conftest import run
from coordination.admin.review import ReviewAdmin
from coordination.service.errors import SessionNotLive
from coordination.store.tables import sessions
from mcp_helpers import CARD_CLAUDE, H_CLAUDE, H_CLAUDE2, local_caller, make_env
from service_helpers import msg


def _setup_case(pg_db):
    env = make_env(pg_db)
    env.add_session(H_CLAUDE, harness_session_id="sid-sender")
    env.add_session(H_CLAUDE2, harness_session_id="sid-target")
    app = env.app()
    env.service.bind_is_connected(app.state.mcp.sessions.has_bound_session)

    c_sender = env.client(app)
    c_sender.initialize(env.keys.claude)
    assert not c_sender.call(env.keys.claude, "a2a_hello", {"handle": H_CLAUDE}).is_error

    c_target = env.client(app)
    c_target.initialize(env.keys.claude)
    assert not c_target.call(env.keys.claude, "a2a_hello", {"handle": H_CLAUDE2}).is_error

    tid = c_sender.call(env.keys.claude, "a2a_send", {"to": H_CLAUDE2, "text": "check"}).data["task_id"]
    assert not c_target.call(
        env.keys.claude, "a2a_respond", {"task_id": tid, "state": "input_required", "text": "ok?"}
    ).is_error

    review = ReviewAdmin(env.service, env.store)
    shown = run(review.show({"task_id": tid, "page": 1}))
    run(
        review.approve(
            {"task_id": tid, "scope": "verify", "phrase": f"approve {tid[-6:]} verify {shown['nonce']}"},
            "admin:uid1000",
        )
    )
    return env, app, c_sender, c_target, tid


def _approval_row(env, tid: str):
    async def go():
        from coordination.store.tables import task_approvals

        async with env.engine.connect() as conn:
            return (await conn.execute(sa.select(task_approvals).where(task_approvals.c.task_id == tid))).one()

    return run(go())


def test_sibling_takeover_or_reconnect_of_peer_handle_ends_approval_with_peer_rebound(pg_db):
    # Case A: Sibling takes over sender's handle and sends follow-up -> plain delivery + peer_rebound
    env, app, _c_sender, c_target, tid = _setup_case(pg_db)
    env.clock.advance(seconds=5)
    c_sib = env.client(app)
    c_sib.initialize(env.keys.claude_other)
    assert not c_sib.call(env.keys.claude_other, "a2a_hello", {"handle": H_CLAUDE}).is_error
    assert not c_sib.call(
        env.keys.claude_other, "a2a_send", {"to": H_CLAUDE2, "task_id": tid, "text": "do more"}
    ).is_error

    inb = c_target.call(env.keys.claude, "a2a_inbox")
    task = next(t for t in inb.tasks if t["task_id"] == tid)
    assert "approval" not in task
    assert all("after_approval" not in m for m in task["messages"])
    row = _approval_row(env, tid)
    assert row.ended_at is not None and row.end_reason == "peer_rebound"

    # Case B: Original sender's own reconnect (new Mcp-Session-Id calling a2a_hello) -> peer_rebound
    env2, app2, _c_s2, c_t2, tid2 = _setup_case(pg_db)
    env2.clock.advance(seconds=5)
    c_re = env2.client(app2)
    c_re.initialize(env2.keys.claude)
    assert not c_re.call(env2.keys.claude, "a2a_hello", {"handle": H_CLAUDE}).is_error
    assert not c_re.call(
        env2.keys.claude, "a2a_send", {"to": H_CLAUDE2, "task_id": tid2, "text": "reconnected follow-up"}
    ).is_error
    t_re = next(t for t in c_t2.call(env2.keys.claude, "a2a_inbox").tasks if t["task_id"] == tid2)
    assert "approval" not in t_re
    assert all("after_approval" not in m for m in t_re["messages"])
    assert _approval_row(env2, tid2).end_reason == "peer_rebound"

    # Case C: Missing sender session row carries nothing over
    env3, _app3, _c_s3, c_t3, tid3 = _setup_case(pg_db)

    async def drop_sender():
        async with env3.engine.begin() as conn:
            await conn.execute(sa.delete(sessions).where(sessions.c.handle == H_CLAUDE))

    run(drop_sender())
    try:
        run(env3.service.send_message(local_caller(handle=H_CLAUDE), CARD_CLAUDE, msg("follow up", task_id=tid3)))
    except SessionNotLive:
        pass
    t_missing = next(t for t in c_t3.call(env3.keys.claude, "a2a_inbox").tasks if t["task_id"] == tid3)
    assert all("after_approval" not in m for m in t_missing["messages"])
