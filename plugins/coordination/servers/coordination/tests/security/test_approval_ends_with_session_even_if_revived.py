"""WS5 security red test (spec 4.3, 7.1, 12.4 F14): ending a session permanently ends approvals even if revived."""

from __future__ import annotations

import pytest
import sqlalchemy as sa
from conftest import run
from coordination.store.tables import task_approvals
from mcp_helpers import CARD_CLAUDE, H_CLAUDE, H_CLAUDE2, local_caller, make_env


@pytest.fixture
def env(pg_db):
    return make_env(pg_db)


def _grant(env, app, task_id: str) -> None:
    from coordination.admin.protocol import PHRASE_CHARS
    from coordination.admin.review import ReviewAdmin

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


def test_explicit_end_then_revive_leaves_approval_permanently_ended(env):
    hsid = "3f2a9c1d-1111-4222-8333-444455556666"
    app = env.app()
    env.service.bind_is_connected(app.state.mcp.sessions.has_bound_session)
    c = env.client(app)
    reg = c.http.post(
        "/sessions",
        json={"card": CARD_CLAUDE, "harness_session_id": hsid, "name_hint": "one"},
        headers={"Authorization": f"Bearer {env.keys.claude}"},
    )
    handle = reg.json()["handle"]
    env.add_session(H_CLAUDE2)

    c.initialize(env.keys.claude)
    assert not c.call(env.keys.claude, "a2a_hello", {"handle": handle}).is_error

    task = env.send(local_caller(CARD_CLAUDE, H_CLAUDE2), handle, "work")
    run(env.service.respond(local_caller(CARD_CLAUDE, handle), task.id, "input_required", text="approve?"))

    _grant(env, app, task.id)
    assert "approval" in c.call(env.keys.claude, "a2a_get", {"task_id": task.id}).tasks[0]

    # Explicit end -> approval ends
    end_resp = c.http.post("/sessions/end", json={"handle": handle}, headers={"Authorization": f"Bearer {env.keys.claude}"})
    assert end_resp.status_code == 200

    # Revive same handle via POST /sessions + a2a_hello -> revived_at > approved_at -> still NO approval
    env.clock.advance(minutes=5)
    revive_resp = c.http.post(
        "/sessions",
        json={"card": CARD_CLAUDE, "harness_session_id": hsid, "name_hint": "one"},
        headers={"Authorization": f"Bearer {env.keys.claude}"},
    )
    assert revive_resp.status_code == 200 and revive_resp.json()["handle"] == handle
    assert not c.call(env.keys.claude, "a2a_hello", {"handle": handle}).is_error

    got = c.call(env.keys.claude, "a2a_get", {"task_id": task.id})
    assert not got.is_error and "approval" not in got.tasks[0]


def test_idle_ttl_and_directory_fallback_end_approval_even_after_revive(env):
    env.add_session(H_CLAUDE)
    env.add_session(H_CLAUDE2)
    app = env.app()
    env.service.bind_is_connected(app.state.mcp.sessions.has_bound_session)
    c = env.client(app)
    c.initialize(env.keys.claude)
    assert not c.call(env.keys.claude, "a2a_hello", {"handle": H_CLAUDE}).is_error

    task = env.send(local_caller(CARD_CLAUDE, H_CLAUDE2), H_CLAUDE, "work")
    run(env.service.respond(local_caller(CARD_CLAUDE, H_CLAUDE), task.id, "input_required", text="approve?"))
    _grant(env, app, task.id)

    # Idle TTL sweep ends the session via Directory.end_idle fallback
    env.clock.advance(hours=13)
    run(env.service.sweep())

    sess = run(env.service._dir.session(H_CLAUDE))
    assert sess is not None and sess.ended
    stored = run(env.store.get(task.id))
    index = run(env.store.get_index(task.id))
    assert stored is not None and index is not None
    stamp, _ = run(env.service.approval_stamp(stored.task, index, viewer_handle=H_CLAUDE, is_bound_session=True))
    assert stamp is None

    async def approval_row():
        async with env.engine.connect() as conn:
            return (await conn.execute(sa.select(task_approvals).where(task_approvals.c.task_id == task.id))).one()

    row = run(approval_row())
    assert row.ended_at is not None and row.end_reason == "session_ended"

    # Revive via re-initialize + a2a_hello(handle) -> approval stays dead (revived_at > approved_at)
    c.initialize(env.keys.claude)
    assert not c.call(env.keys.claude, "a2a_hello", {"handle": H_CLAUDE}).is_error
    got = c.call(env.keys.claude, "a2a_get", {"task_id": task.id})
    assert not got.is_error and "approval" not in got.tasks[0]
