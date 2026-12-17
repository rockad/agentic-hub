"""WS5 security red test (spec 4.3, 6.5, 7.4, 12.4 M-2): only originator ROLE_USER messages count."""

from __future__ import annotations

import uuid

import pytest
from a2a.types import a2a_pb2 as pb
from conftest import run
from mcp_helpers import CARD_CLAUDE, H_CLAUDE, H_CLAUDE2, local_caller, make_env


@pytest.fixture
def env(pg_db):
    return make_env(pg_db)


def test_recipient_replies_and_artifacts_never_set_after_approval_or_follow_up(env):
    from coordination.admin.protocol import PHRASE_CHARS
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

    sent = c_sender.call(env.keys.claude, "a2a_send", {"to": H_CLAUDE, "text": "please inspect"})
    assert not sent.is_error
    task_id = sent.data["task_id"]

    # Recipient moves task to INPUT_REQUIRED so it can be approved
    recip = local_caller(CARD_CLAUDE, H_CLAUDE)
    run(env.service.respond(recip, task_id, "input_required", text="need approval to read"))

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
                "scope": "read",
                "phrase": f"approve {task_id[-PHRASE_CHARS:]} read {shown['nonce']}",
            },
            "admin:uid1000",
        )

    run(do_approve())

    # Recipient sends progress + artifact (ROLE_AGENT)
    assert not c_recip.call(env.keys.claude, "a2a_respond", {"task_id": task_id, "state": "working", "text": "checking"}).is_error
    assert not c_recip.call(
        env.keys.claude,
        "a2a_respond",
        {"task_id": task_id, "state": "input_required", "text": "status", "artifacts": [{"name": "log", "text": "ok"}]},
    ).is_error

    got = c_recip.call(env.keys.claude, "a2a_get", {"task_id": task_id})
    assert not got.is_error
    task = got.tasks[0]
    assert task["approval"]["follow_up"] is False
    assert not any(m.get("after_approval") for m in task["messages"])
    assert env.audit_rows("approval_followup") == []

    # Originator follow-up (ROLE_USER) IS counted and flagged
    follow = pb.Message(
        message_id=str(uuid.uuid4()),
        context_id=task["context_id"],
        task_id=task_id,
        role=pb.Role.ROLE_USER,
    )
    follow.parts.add(text="continue")
    run(env.service.send_message(local_caller(CARD_CLAUDE, H_CLAUDE2), CARD_CLAUDE, follow))

    inbox = c_recip.call(env.keys.claude, "a2a_inbox")
    assert not inbox.is_error
    itask = inbox.tasks[0]
    assert itask["approval"]["follow_up"] is True
    flagged = [m for m in itask["messages"] if m.get("after_approval")]
    assert len(flagged) == 1 and flagged[0]["role"] == "ROLE_USER"
    assert len(env.audit_rows("approval_followup")) == 1
