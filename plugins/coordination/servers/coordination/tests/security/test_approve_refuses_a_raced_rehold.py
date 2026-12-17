"""Security invariant (X-1, A7, B4, spec 12.4): `approve` refuses raced follow-up, takeover, revive, or hold."""

from __future__ import annotations

import hashlib

import pytest
import sqlalchemy as sa
from a2a.types import a2a_pb2 as pb
from conftest import run
from coordination.admin.protocol import AdminError
from coordination.admin.review import ReviewAdmin
from coordination.service import ApproveGate
from coordination.service import coord as C
from coordination.service.errors import ApprovalRefused, ReviewStale
from mcp_helpers import H_CLAUDE, H_CLAUDE2, make_env


def _setup_awaiting(env, *, handle=H_CLAUDE, sid="sid-target"):
    env.add_session(handle, harness_session_id=sid)
    env.add_session(H_CLAUDE2, harness_session_id="sid-sender")
    app = env.app()
    env.service.bind_is_connected(app.state.mcp.sessions.has_bound_session)
    c_target = env.client(app)
    c_target.initialize(env.keys.claude)
    assert not c_target.call(env.keys.claude, "a2a_hello", {"handle": handle}).is_error

    c_sender = env.client(app)
    c_sender.initialize(env.keys.claude)
    assert not c_sender.call(env.keys.claude, "a2a_hello", {"handle": H_CLAUDE2}).is_error

    task_id = c_sender.call(env.keys.claude, "a2a_send", {"to": handle, "text": "run tests"}).data["task_id"]
    assert not c_target.call(
        env.keys.claude, "a2a_respond", {"task_id": task_id, "state": "input_required", "text": "which suite?"}
    ).is_error
    return app, c_target, c_sender, task_id


def _count_approvals(env) -> int:
    async def go():
        from coordination.store.tables import task_approvals

        async with env.engine.connect() as conn:
            return (await conn.execute(sa.select(sa.func.count()).select_from(task_approvals))).scalar_one()

    return run(go())


def test_approve_refuses_raced_followup_takeover_or_revive_and_rejects_held_task(pg_db):
    env = make_env(pg_db)
    _app1, c_target, c_sender, tid = _setup_awaiting(env)
    review = ReviewAdmin(env.service, env.store)

    # 1. Raced local follow-up between review.show and review.approve -> ReviewStale / AdminError
    shown = run(review.show({"task_id": tid, "page": 1}))
    nonce = shown["nonce"]
    t1_before = run(env.store.get(tid)).task
    sid1_sha = hashlib.sha256(c_target.session_id.encode()).hexdigest()
    assert not c_sender.call(
        env.keys.claude, "a2a_send", {"to": H_CLAUDE, "task_id": tid, "text": "actually run all"}
    ).is_error
    with pytest.raises((AdminError, ReviewStale, ApprovalRefused)):
        run(review.approve({"task_id": tid, "scope": "verify", "phrase": f"approve {tid[-6:]} verify {nonce}"}, "admin:uid1000"))
    # Even if the target re-enters INPUT_REQUIRED / awaiting_human after the follow-up, the old ApproveGate refuses with ReviewStale
    assert not c_target.call(
        env.keys.claude, "a2a_respond", {"task_id": tid, "state": "input_required", "text": "clarified?"}
    ).is_error
    with pytest.raises(ReviewStale):
        run(
            env.service.approve(
                tid,
                scope="verify",
                actor="admin:uid1000",
                gate=ApproveGate(history_len=len(t1_before.history), total_pages=1, bound_mcp_sid_sha256=sid1_sha, revived_at=None),
            )
        )
    assert _count_approvals(env) == 0

    # 2. Raced handle takeover (bound_mcp_sid_sha256 changes) after review.show -> ReviewStale
    env2 = make_env(pg_db)
    app2, c_t2, _c_s2, tid2 = _setup_awaiting(env2)
    review2 = ReviewAdmin(env2.service, env2.store)
    shown2 = run(review2.show({"task_id": tid2, "page": 1}))
    nonce2 = shown2["nonce"]
    t2_before = run(env2.store.get(tid2)).task
    sid2_sha = hashlib.sha256(c_t2.session_id.encode()).hexdigest()

    c_hijack = env2.client(app2)
    c_hijack.initialize(env2.keys.claude)
    assert not c_hijack.call(env2.keys.claude, "a2a_hello", {"handle": H_CLAUDE}).is_error

    with pytest.raises((AdminError, ReviewStale, ApprovalRefused)):
        run(review2.approve({"task_id": tid2, "scope": "verify", "phrase": f"approve {tid2[-6:]} verify {nonce2}"}, "admin:uid1000"))
    run(env2.service._dir.set_respond_state(H_CLAUDE, "awaiting_human", env2.clock.now()))
    with pytest.raises(ReviewStale):
        run(
            env2.service.approve(
                tid2,
                scope="verify",
                actor="admin:uid1000",
                gate=ApproveGate(history_len=len(t2_before.history), total_pages=1, bound_mcp_sid_sha256=sid2_sha, revived_at=None),
            )
        )
    assert _count_approvals(env2) == 0

    # 3. Raced session revive (revived_at changes) after review.show -> ReviewStale
    env3 = make_env(pg_db)
    _app3, c_t3, _c_s3, tid3 = _setup_awaiting(env3)
    review3 = ReviewAdmin(env3.service, env3.store)
    shown3 = run(review3.show({"task_id": tid3, "page": 1}))
    nonce3 = shown3["nonce"]
    t3_before = run(env3.store.get(tid3)).task
    sid3_sha = hashlib.sha256(c_t3.session_id.encode()).hexdigest()

    env3.end_session(H_CLAUDE)
    assert not c_t3.call(env3.keys.claude, "a2a_hello", {"handle": H_CLAUDE}).is_error
    with pytest.raises((AdminError, ReviewStale, ApprovalRefused)):
        run(review3.approve({"task_id": tid3, "scope": "verify", "phrase": f"approve {tid3[-6:]} verify {nonce3}"}, "admin:uid1000"))
    run(env3.service._dir.set_respond_state(H_CLAUDE, "awaiting_human", env3.clock.now()))
    with pytest.raises(ReviewStale):
        run(
            env3.service.approve(
                tid3,
                scope="verify",
                actor="admin:uid1000",
                gate=ApproveGate(history_len=len(t3_before.history), total_pages=1, bound_mcp_sid_sha256=sid3_sha, revived_at=None),
            )
        )
    assert _count_approvals(env3) == 0


def test_approve_refuses_a_held_task_whatever_its_stored_state(pg_db):
    env = make_env(pg_db)
    env.add_session(H_CLAUDE)
    # Force session state to awaiting_human, and send a remote held task addressed to H_CLAUDE
    run(env.service._dir.set_respond_state(H_CLAUDE, "awaiting_human", env.clock.now()))
    from mcp_helpers import peer_caller

    held = env.send(peer_caller(), H_CLAUDE, "remote held message")
    review = ReviewAdmin(env.service, env.store)
    shown = run(review.show({"task_id": held.id, "page": 1}))
    assert "nonce" not in shown and not shown.get("approvable")
    with pytest.raises((AdminError, ApprovalRefused)):
        run(review.approve({"task_id": held.id, "scope": "read", "phrase": f"approve {held.id[-6:]} read xxxxxx"}, "admin:uid1000"))
    assert _count_approvals(env) == 0
    idx = run(env.store.get_index(held.id))
    assert idx is not None and idx.hold == "quarantine"

    # Local task with hold marker (coord.hold) forced on -> refused by review.show, review.approve, and service.approve
    env_local = make_env(pg_db)
    _app_l, c_local_target, _c_local_sender, local_tid = _setup_awaiting(env_local)
    local_before = run(env_local.store.get(local_tid)).task
    local_sid_sha = hashlib.sha256(c_local_target.session_id.encode()).hexdigest()
    run(
        env_local.store.transition(
            local_tid,
            allowed_from={pb.TaskState.TASK_STATE_INPUT_REQUIRED},
            mutate=lambda t: C.coord_set(t, hold="quarantine"),
        )
    )
    review_local = ReviewAdmin(env_local.service, env_local.store)
    try:
        shown_local = run(review_local.show({"task_id": local_tid, "page": 1}))
    except AdminError:
        pass
    else:
        assert "nonce" not in shown_local and not shown_local.get("approvable")
    with pytest.raises((AdminError, ApprovalRefused)):
        run(
            review_local.approve(
                {"task_id": local_tid, "scope": "read", "phrase": f"approve {local_tid[-6:]} read xxxxxx"},
                "admin:uid1000",
            )
        )
    with pytest.raises(ApprovalRefused):
        run(
            env_local.service.approve(
                local_tid,
                scope="read",
                actor="admin:uid1000",
                gate=ApproveGate(
                    history_len=len(local_before.history),
                    total_pages=1,
                    bound_mcp_sid_sha256=local_sid_sha,
                    revived_at=None,
                ),
            )
        )
    assert _count_approvals(env_local) == 0
