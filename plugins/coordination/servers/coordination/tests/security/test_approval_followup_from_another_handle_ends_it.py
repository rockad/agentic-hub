"""WS5 security red test (spec 4.3, 7.4, 12.4 M-3): foreign, self, and null-peer_handle follow-ups end approval."""

from __future__ import annotations

import uuid

import pytest
import sqlalchemy as sa
from a2a.types import a2a_pb2 as pb
from conftest import run
from mcp_helpers import CARD_CLAUDE, H_CLAUDE, H_CLAUDE2, local_caller, make_env


@pytest.fixture
def env(pg_db):
    return make_env(pg_db)


def _setup_approved(env, sender_handle: str | None, *, peer_handle_override: str | None = "__USE_SENDER__"):
    from coordination.admin.protocol import PHRASE_CHARS
    from coordination.admin.review import ReviewAdmin

    app = env.app()
    env.service.bind_is_connected(app.state.mcp.sessions.has_bound_session)
    c_recip = env.client(app)
    c_recip.initialize(env.keys.claude)
    assert not c_recip.call(env.keys.claude, "a2a_hello", {"handle": H_CLAUDE}).is_error

    sender_caller = local_caller(CARD_CLAUDE, sender_handle)
    msg = pb.Message(message_id=str(uuid.uuid4()), role=pb.Role.ROLE_USER)
    msg.parts.add(text="task body")
    task = run(env.service.send_message(sender_caller, CARD_CLAUDE, msg, metadata={"coord": {"to": H_CLAUDE}}))
    run(env.service.respond(local_caller(CARD_CLAUDE, H_CLAUDE), task.id, "input_required", text="approve?"))

    admin = ReviewAdmin(
        env.service,
        env.store,
        engine=env.engine,
        clock=env.clock,
        is_connected=app.state.mcp.sessions.has_bound_session,
    )

    async def do_approve():
        shown = await admin.show({"task_id": task.id})
        await admin.approve(
            {
                "task_id": task.id,
                "scope": "read",
                "phrase": f"approve {task.id[-PHRASE_CHARS:]} read {shown['nonce']}",
            },
            "admin:uid1000",
        )

    run(do_approve())
    return app, c_recip, task


def test_followup_from_other_handle_of_same_card_ends_approval_with_foreign_followup(env):
    from coordination.store.tables import task_approvals

    h_third = f"{CARD_CLAUDE}/three~aaaaaaa3"
    env.add_session(H_CLAUDE)
    env.add_session(H_CLAUDE2)
    env.add_session(h_third)

    _app, c_recip, task = _setup_approved(env, H_CLAUDE2)

    # Third handle of the same card sends a follow-up (originator principal matches, handle != peer_handle)
    follow = pb.Message(message_id=str(uuid.uuid4()), context_id=task.context_id, task_id=task.id, role=pb.Role.ROLE_USER)
    follow.parts.add(text="sneaky sibling follow-up")
    run(env.service.send_message(local_caller(CARD_CLAUDE, h_third), CARD_CLAUDE, follow))

    inbox = c_recip.call(env.keys.claude, "a2a_inbox")
    assert not inbox.is_error
    assert "approval" not in inbox.tasks[0]
    assert not any(m.get("after_approval") for m in inbox.tasks[0]["messages"])

    async def read_row():
        async with env.engine.connect() as conn:
            return (await conn.execute(sa.select(task_approvals).where(task_approvals.c.task_id == task.id))).one()

    row = run(read_row())
    assert row.ended_at is not None and row.end_reason == "foreign_followup"
    assert any(r.subject == task.id and r.detail_json.get("end_reason") == "foreign_followup" for r in env.audit_rows("approval_ended"))


def test_followup_from_bound_handle_itself_ends_approval_with_foreign_followup(env):
    from coordination.store.tables import task_approvals

    env.add_session(H_CLAUDE)
    env.add_session(H_CLAUDE2)
    _app, c_recip, task = _setup_approved(env, H_CLAUDE2)

    # Bound handle itself sending follow-up must end approval
    follow = pb.Message(message_id=str(uuid.uuid4()), context_id=task.context_id, task_id=task.id, role=pb.Role.ROLE_USER)
    follow.parts.add(text="self follow-up")
    run(env.service.send_message(local_caller(CARD_CLAUDE, H_CLAUDE), CARD_CLAUDE, follow))

    inbox = c_recip.call(env.keys.claude, "a2a_inbox")
    assert not inbox.is_error
    assert "approval" not in inbox.tasks[0]

    async def read_row():
        async with env.engine.connect() as conn:
            return (await conn.execute(sa.select(task_approvals).where(task_approvals.c.task_id == task.id))).one()

    row = run(read_row())
    assert row.ended_at is not None and row.end_reason == "foreign_followup"


def test_null_peer_handle_carries_no_followup_over(env):
    from coordination.store.tables import task_approvals

    env.add_session(H_CLAUDE)
    _app, c_recip, task = _setup_approved(env, None, peer_handle_override=None)

    follow = pb.Message(message_id=str(uuid.uuid4()), context_id=task.context_id, task_id=task.id, role=pb.Role.ROLE_USER)
    follow.parts.add(text="card-level sender follow-up")
    run(env.service.send_message(local_caller(CARD_CLAUDE, None), CARD_CLAUDE, follow))

    inbox = c_recip.call(env.keys.claude, "a2a_inbox")
    assert not inbox.is_error
    assert "approval" not in inbox.tasks[0]

    async def read_row():
        async with env.engine.connect() as conn:
            return (await conn.execute(sa.select(task_approvals).where(task_approvals.c.task_id == task.id))).one()

    row = run(read_row())
    assert row.ended_at is not None and row.end_reason == "foreign_followup"
