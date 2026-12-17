"""Security invariant (R-m5, spec 12.4): `max_followups` is snapshotted at grant time."""

from __future__ import annotations

import dataclasses

import sqlalchemy as sa
from conftest import run
from coordination import tunables
from coordination.admin.review import ReviewAdmin
from mcp_helpers import H_CLAUDE, H_CLAUDE2, make_env


def test_max_followups_is_snapshotted_at_grant_and_ignores_later_config_changes(pg_db):
    env = make_env(pg_db, approval_max_followups=2)
    tunables.install(env.config)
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

    t1 = c_sender.call(env.keys.claude, "a2a_send", {"to": H_CLAUDE2, "text": "task 1"}).data["task_id"]
    assert not c_target.call(
        env.keys.claude, "a2a_respond", {"task_id": t1, "state": "input_required", "text": "q?"}
    ).is_error

    review = ReviewAdmin(env.service, env.store)
    shown1 = run(review.show({"task_id": t1, "page": 1}))
    run(
        review.approve(
            {"task_id": t1, "scope": "read", "phrase": f"approve {t1[-6:]} read {shown1['nonce']}"},
            "admin:uid1000",
        )
    )

    from coordination.store.tables import task_approvals

    async def get_row(tid: str):
        async with env.engine.connect() as conn:
            return (await conn.execute(sa.select(task_approvals).where(task_approvals.c.task_id == tid))).one()

    assert run(get_row(t1)).max_followups == 2

    # Raise config limit to 5 and then drop to 0: t1 must still allow exactly 2 follow-ups
    tunables.install(dataclasses.replace(env.config, approval_max_followups=5))
    assert not c_sender.call(env.keys.claude, "a2a_send", {"to": H_CLAUDE2, "task_id": t1, "text": "f1"}).is_error
    assert "approval" in c_target.call(env.keys.claude, "a2a_get", {"task_id": t1}).tasks[0]

    tunables.install(dataclasses.replace(env.config, approval_max_followups=0))
    assert not c_sender.call(env.keys.claude, "a2a_send", {"to": H_CLAUDE2, "task_id": t1, "text": "f2"}).is_error
    assert "approval" in c_target.call(env.keys.claude, "a2a_get", {"task_id": t1}).tasks[0]

    # 3rd follow-up exceeds snapshotted 2 -> ends with followup_limit
    assert not c_sender.call(env.keys.claude, "a2a_send", {"to": H_CLAUDE2, "task_id": t1, "text": "f3"}).is_error
    assert "approval" not in c_target.call(env.keys.claude, "a2a_get", {"task_id": t1}).tasks[0]
    assert run(get_row(t1)).end_reason == "followup_limit"

    # New approval under config=0 snapshots 0 -> 1st follow-up ends it
    t2 = c_sender.call(env.keys.claude, "a2a_send", {"to": H_CLAUDE2, "text": "task 2"}).data["task_id"]
    assert not c_target.call(
        env.keys.claude, "a2a_respond", {"task_id": t2, "state": "input_required", "text": "q2?"}
    ).is_error
    shown2 = run(review.show({"task_id": t2, "page": 1}))
    run(
        review.approve(
            {"task_id": t2, "scope": "read", "phrase": f"approve {t2[-6:]} read {shown2['nonce']}"},
            "admin:uid1000",
        )
    )
    assert run(get_row(t2)).max_followups == 0
    assert not c_sender.call(env.keys.claude, "a2a_send", {"to": H_CLAUDE2, "task_id": t2, "text": "f1"}).is_error
    assert run(get_row(t2)).end_reason == "followup_limit"
