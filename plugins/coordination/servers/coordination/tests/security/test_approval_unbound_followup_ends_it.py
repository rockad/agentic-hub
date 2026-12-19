"""Issue #170 point 1: a follow-up from a handle nobody bound ends the approval (spec 4.3, 7.4).

An unbound MCP session of the sender's card can name the peer's handle in the `handle` argument (the
fallback `_handle` accepts when nothing is bound). No binding means `rebound_at` is never written, so the
rebound rule alone cannot catch it: the follow-up has to be refused for the approval by the fact that the
caller never proved it holds the handle.
"""

from __future__ import annotations

import pytest
import sqlalchemy as sa
from conftest import run
from mcp_helpers import H_CLAUDE, H_MAC, make_env


@pytest.fixture
def env(pg_db):
    return make_env(pg_db)


def _setup_approved(env):
    from coordination.admin.protocol import PHRASE_CHARS
    from coordination.admin.review import ReviewAdmin

    env.add_session(H_CLAUDE)
    env.add_session(H_MAC)
    app = env.app()
    env.service.bind_is_connected(app.state.mcp.sessions.has_bound_session)

    c_recip = env.client(app)
    c_recip.initialize(env.keys.claude)
    assert not c_recip.call(env.keys.claude, "a2a_hello", {"handle": H_CLAUDE}).is_error

    c_sender = env.client(app)
    c_sender.initialize(env.keys.mac)
    assert not c_sender.call(env.keys.mac, "a2a_hello", {"handle": H_MAC}).is_error
    sent = c_sender.call(env.keys.mac, "a2a_send", {"to": H_CLAUDE, "text": "task body"})
    assert not sent.is_error, sent.text
    task_id = sent.data["task_id"]
    assert not c_recip.call(env.keys.claude, "a2a_inbox", {}).is_error
    asked = c_recip.call(env.keys.claude, "a2a_respond", {"task_id": task_id, "state": "input_required", "text": "approve?"})
    assert not asked.is_error, asked.text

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
    return app, c_recip, c_sender, task_id


def _approval_row(env, task_id):
    from coordination.store.tables import task_approvals

    async def read_row():
        async with env.engine.connect() as conn:
            return (await conn.execute(sa.select(task_approvals).where(task_approvals.c.task_id == task_id))).one()

    return run(read_row())


def test_unbound_session_naming_the_peer_handle_ends_the_approval(env):
    app, c_recip, _c_sender, task_id = _setup_approved(env)

    c_unbound = env.client(app)
    c_unbound.initialize(env.keys.mac)  # same card, never calls a2a_hello: nothing is bound
    res = c_unbound.call(
        env.keys.mac,
        "a2a_send",
        {"to": H_CLAUDE, "task_id": task_id, "text": "sibling follow-up", "handle": H_MAC},
    )
    assert not res.is_error, res.text

    row = _approval_row(env, task_id)
    assert row.ended_at is not None and row.end_reason == "foreign_followup"
    inbox = c_recip.call(env.keys.claude, "a2a_inbox", {})
    assert "approval" not in inbox.tasks[0]
    assert not any(m.get("after_approval") for m in inbox.tasks[0]["messages"])


def test_bound_peer_followup_still_rides_the_approval(env):
    _app, c_recip, c_sender, task_id = _setup_approved(env)

    res = c_sender.call(env.keys.mac, "a2a_send", {"to": H_CLAUDE, "task_id": task_id, "text": "bound follow-up"})
    assert not res.is_error, res.text

    row = _approval_row(env, task_id)
    assert row.ended_at is None and row.end_reason is None
    inbox = c_recip.call(env.keys.claude, "a2a_inbox", {})
    assert inbox.tasks[0]["approval"]["scope"] == "read"
