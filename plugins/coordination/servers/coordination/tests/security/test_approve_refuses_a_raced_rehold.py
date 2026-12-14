"""Security invariant (X-1, A7, B4, spec 12.4): `approve` refuses raced follow-up, takeover, revive, or hold."""

from __future__ import annotations

import pytest
import sqlalchemy as sa
from conftest import run
from coordination.admin.protocol import AdminError
from coordination.admin.review import ReviewAdmin
from coordination.service.errors import ReviewStale
from mcp_helpers import H_CLAUDE, H_CLAUDE2, make_env


def _setup_awaiting(env, *, handle=H_CLAUDE, sid="sid-target"):
    env.add_session(handle, harness_session_id=sid)
    env.add_session(H_CLAUDE2, harness_session_id="sid-sender")
    c_target = env.client()
    c_target.initialize(env.keys.claude)
    assert not c_target.call(env.keys.claude, "a2a_hello", {"handle": handle}).is_error

    c_sender = env.client()
    c_sender.initialize(env.keys.claude)
    assert not c_sender.call(env.keys.claude, "a2a_hello", {"handle": H_CLAUDE2}).is_error

    task_id = c_sender.call(env.keys.claude, "a2a_send", {"to": handle, "text": "run tests"}).data["task_id"]
    assert not c_target.call(
        env.keys.claude, "a2a_respond", {"task_id": task_id, "state": "input_required", "text": "which suite?"}
    ).is_error
    return c_target, c_sender, task_id


def _count_approvals(env) -> int:
    async def go():
        from coordination.store.tables import task_approvals

        async with env.engine.connect() as conn:
            return (await conn.execute(sa.select(sa.func.count()).select_from(task_approvals))).scalar_one()

    return run(go())


def test_approve_refuses_raced_followup_takeover_or_revive_and_rejects_held_task(pg_db):
    env = make_env(pg_db)
    _c_target, c_sender, tid = _setup_awaiting(env)
    review = ReviewAdmin(env.service, env.store)

    # 1. Raced local follow-up between review.show and review.approve -> ReviewStale
    shown = run(review.show({"task_id": tid, "page": 1}))
    nonce = shown["nonce"]
    assert not c_sender.call(
        env.keys.claude, "a2a_send", {"to": H_CLAUDE, "task_id": tid, "text": "actually run all"}
    ).is_error
    with pytest.raises((AdminError, ReviewStale)):
        run(review.approve({"task_id": tid, "scope": "verify", "phrase": f"approve {tid[-6:]} verify {nonce}"}, "admin:uid1000"))
    assert _count_approvals(env) == 0

    # 2. Raced handle takeover (bound_mcp_sid_sha256 changes) after review.show -> ReviewStale
    env2 = make_env(pg_db)
    _c_t2, _c_s2, tid2 = _setup_awaiting(env2)
    review2 = ReviewAdmin(env2.service, env2.store)
    shown2 = run(review2.show({"task_id": tid2, "page": 1}))
    nonce2 = shown2["nonce"]

    c_hijack = env2.client()
    c_hijack.initialize(env2.keys.claude)
    assert not c_hijack.call(env2.keys.claude, "a2a_hello", {"handle": H_CLAUDE}).is_error

    with pytest.raises((AdminError, ReviewStale)):
        run(review2.approve({"task_id": tid2, "scope": "verify", "phrase": f"approve {tid2[-6:]} verify {nonce2}"}, "admin:uid1000"))
    assert _count_approvals(env2) == 0

    # 3. Raced session revive (revived_at changes) after review.show -> ReviewStale
    env3 = make_env(pg_db)
    c_t3, _c_s3, tid3 = _setup_awaiting(env3)
    review3 = ReviewAdmin(env3.service, env3.store)
    shown3 = run(review3.show({"task_id": tid3, "page": 1}))
    nonce3 = shown3["nonce"]

    env3.end_session(H_CLAUDE)
    assert not c_t3.call(env3.keys.claude, "a2a_hello", {"handle": H_CLAUDE}).is_error
    with pytest.raises((AdminError, ReviewStale)):
        run(review3.approve({"task_id": tid3, "scope": "verify", "phrase": f"approve {tid3[-6:]} verify {nonce3}"}, "admin:uid1000"))
    assert _count_approvals(env3) == 0


def test_approve_refuses_a_held_task_whatever_its_stored_state(pg_db):
    env = make_env(pg_db)
    env.add_session(H_CLAUDE)
    # Force session state to awaiting_human, and send a remote held task addressed to H_CLAUDE
    run(env.service._dir.set_respond_state(H_CLAUDE, "awaiting_human", env.clock.now()))
    from mcp_helpers import peer_caller

    held = env.send(peer_caller(), H_CLAUDE, "remote held message")
    review = ReviewAdmin(env.service, env.store)
    with pytest.raises(AdminError):
        run(review.show({"task_id": held.id, "page": 1}))
    with pytest.raises(AdminError):
        run(review.approve({"task_id": held.id, "scope": "read", "phrase": f"approve {held.id[-6:]} read xxxxxx"}, "admin:uid1000"))
    assert _count_approvals(env) == 0
    idx = run(env.store.get_index(held.id))
    assert idx is not None and idx.hold == "quarantine"
