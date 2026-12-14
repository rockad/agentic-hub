"""WS5 security red test (spec 4.3, 6.5, 7.4, 12.4): approved follow-up flagging vs post-end plain delivery."""

from __future__ import annotations

import uuid

import pytest
from a2a.types import a2a_pb2 as pb
from conftest import run
from mcp_helpers import CARD_CLAUDE, H_CLAUDE, H_CLAUDE2, local_caller, make_env


@pytest.fixture
def env(pg_db):
    return make_env(pg_db)


def test_originator_followup_flagged_once_and_post_end_followup_carries_no_approval(env):
    from coordination.admin.protocol import PHRASE_CHARS, phrase_for
    from coordination.admin.review import ReviewAdmin

    env.add_session(H_CLAUDE)
    env.add_session(H_CLAUDE2)
    app = env.app()
    env.service.bind_is_connected(app.state.mcp.sessions.has_bound_session)

    c_sender = env.client(app)
    c_sender.initialize(env.keys.claude)
    assert not c_sender.call(env.keys.claude, "a2a_hello", {"handle": H_CLAUDE2}).is_error

    c_recip = env.client(app)
    c_recip.initialize(env.keys.claude)
    assert not c_recip.call(env.keys.claude, "a2a_hello", {"handle": H_CLAUDE}).is_error

    sent = c_sender.call(env.keys.claude, "a2a_send", {"to": H_CLAUDE, "text": "initial body"})
    task_id = sent.data["task_id"]
    context_id = sent.data["context_id"]
    run(env.service.respond(local_caller(CARD_CLAUDE, H_CLAUDE), task_id, "input_required", text="approve?"))

    admin = ReviewAdmin(
        env.service,
        env.store,
        engine=env.engine,
        clock=env.clock,
        is_connected=app.state.mcp.sessions.has_bound_session,
    )

    async def do_approve():
        shown = await admin.show({"task_id": task_id})
        await admin.approve(
            {
                "task_id": task_id,
                "scope": "verify",
                "phrase": f"approve {task_id[-PHRASE_CHARS:]} verify {shown['nonce']}",
            },
            "admin:uid1000",
        )

    run(do_approve())

    follow1 = pb.Message(message_id=str(uuid.uuid4()), context_id=context_id, task_id=task_id, role=pb.Role.ROLE_USER)
    follow1.parts.add(text="first follow-up")
    run(env.service.send_message(local_caller(CARD_CLAUDE, H_CLAUDE2), CARD_CLAUDE, follow1))

    # First delivery via inbox flags follow_up, after_approval, and writes one approval_followup audit row
    inbox1 = c_recip.call(env.keys.claude, "a2a_inbox")
    assert not inbox1.is_error
    t1 = inbox1.tasks[0]
    assert t1["approval"]["follow_up"] is True
    assert not t1["messages"][0].get("after_approval")
    assert t1["messages"][-1].get("after_approval") is True
    assert len(env.audit_rows("approval_followup")) == 1

    # Repeated read does not duplicate approval_followup row
    assert not c_recip.call(env.keys.claude, "a2a_get", {"task_id": task_id}).is_error
    assert len(env.audit_rows("approval_followup")) == 1

    # End the approval via revoke; a later follow-up arrives plain without approval or after_approval
    run(admin.revoke({"task_id": task_id, "phrase": phrase_for("revoke", task_id)}, "admin:uid1000"))

    follow2 = pb.Message(message_id=str(uuid.uuid4()), context_id=context_id, task_id=task_id, role=pb.Role.ROLE_USER)
    follow2.parts.add(text="after revoke follow-up")
    run(env.service.send_message(local_caller(CARD_CLAUDE, H_CLAUDE2), CARD_CLAUDE, follow2))

    inbox2 = c_recip.call(env.keys.claude, "a2a_inbox")
    assert not inbox2.is_error
    t2 = inbox2.tasks[0]
    assert "approval" not in t2
    assert not any(m.get("after_approval") for m in t2["messages"])
    assert len(env.audit_rows("approval_followup")) == 1
