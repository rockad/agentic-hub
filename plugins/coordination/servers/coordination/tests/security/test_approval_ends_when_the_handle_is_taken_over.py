"""Security invariant (M-1, R-M1, spec 12.4): handle takeover, idle-expiry, restart, or reconnect ends approval."""

from __future__ import annotations

import pytest
import sqlalchemy as sa
from conftest import run
from coordination.admin.review import ReviewAdmin
from coordination.service.errors import ApprovalRefused
from coordination.store.tables import sessions
from mcp_helpers import H_AGY, H_CLAUDE, H_CLAUDE2, make_env


def _setup_approved(pg_db):
    env = make_env(pg_db)
    env.add_session(H_CLAUDE, harness_session_id="sid-target")
    env.add_session(H_CLAUDE2, harness_session_id="sid-sender")
    app = env.app()
    env.service.bind_is_connected(app.state.mcp.sessions.has_bound_session)

    c_target = env.client(app)
    c_target.initialize(env.keys.claude)
    assert not c_target.call(env.keys.claude, "a2a_hello", {"handle": H_CLAUDE}).is_error

    c_sender = env.client(app)
    c_sender.initialize(env.keys.claude)
    assert not c_sender.call(env.keys.claude, "a2a_hello", {"handle": H_CLAUDE2}).is_error

    tid = c_sender.call(env.keys.claude, "a2a_send", {"to": H_CLAUDE, "text": "fix lint"}).data["task_id"]
    assert not c_target.call(
        env.keys.claude, "a2a_respond", {"task_id": tid, "state": "input_required", "text": "confirm?"}
    ).is_error

    review = ReviewAdmin(env.service, env.store)
    shown = run(review.show({"task_id": tid, "page": 1}))
    run(
        review.approve(
            {"task_id": tid, "scope": "edit", "phrase": f"approve {tid[-6:]} edit {shown['nonce']}"},
            "admin:uid1000",
        )
    )
    return env, app, c_target, c_sender, tid


def _approval_row(env, tid: str):
    async def go():
        from coordination.store.tables import task_approvals

        async with env.engine.connect() as conn:
            return (await conn.execute(sa.select(task_approvals).where(task_approvals.c.task_id == tid))).one()

    return run(go())


def test_takeover_via_hello_ends_approval_with_rebound_and_keeps_alias(pg_db):
    env, app, _c_target, _c_sender, tid = _setup_approved(pg_db)
    from coordination.identity import AliasRegistry

    aliases = AliasRegistry(env.engine, env.clock, audit=env.audit_log)
    run(aliases.set_alias("builder", H_CLAUDE, actor="admin:uid1000"))

    env.clock.advance(seconds=5)
    c_sib = env.client(app)
    c_sib.initialize(env.keys.claude_other)
    assert not c_sib.call(env.keys.claude_other, "a2a_hello", {"handle": H_CLAUDE}).is_error

    inbox = c_sib.call(env.keys.claude_other, "a2a_inbox")
    task = next(t for t in inbox.tasks if t["task_id"] == tid)
    assert "approval" not in task
    assert _approval_row(env, tid).end_reason == "rebound"
    assert run(aliases.resolve("builder")) == H_CLAUDE


def test_rm1_idle_expiry_restart_reconnect_and_same_session_repeat(pg_db):
    # (a) First session's McpSessions entry idled past _idle_ttl_s, then sibling calls a2a_hello
    env, app, _c_target, _c_sender, tid = _setup_approved(pg_db)
    env.clock.advance(hours=env.config.session_idle_ttl_h + 1)
    # Keep session alive in DB while McpSessions entry expired
    async def touch_db():
        async with env.engine.begin() as conn:
            await conn.execute(sa.update(sessions).where(sessions.c.handle == H_CLAUDE).values(last_seen_at=env.clock.now()))

    run(touch_db())
    c_sib = env.client(app)
    c_sib.initialize(env.keys.claude)
    assert not c_sib.call(env.keys.claude, "a2a_hello", {"handle": H_CLAUDE}).is_error
    assert "approval" not in c_sib.call(env.keys.claude, "a2a_inbox").tasks[0]
    assert _approval_row(env, tid).end_reason == "rebound"

    # (b) Server restart (new McpSessions map), then any a2a_hello(handle=H_CLAUDE)
    env2, _app2, _ct2, _cs2, tid2 = _setup_approved(pg_db)
    env2.clock.advance(seconds=5)
    restarted_app = env2.app()
    env2.service.bind_is_connected(restarted_app.state.mcp.sessions.has_bound_session)
    c_re = env2.client(restarted_app)
    c_re.initialize(env2.keys.claude)
    assert not c_re.call(env2.keys.claude, "a2a_hello", {"handle": H_CLAUDE}).is_error
    assert "approval" not in c_re.call(env2.keys.claude, "a2a_inbox").tasks[0]
    assert _approval_row(env2, tid2).end_reason == "rebound"

    # (c) Same client re-initialises (new Mcp-Session-Id) and calls a2a_hello(handle=H_CLAUDE)
    env3, app3, _ct3, _cs3, tid3 = _setup_approved(pg_db)
    env3.clock.advance(seconds=5)
    c_new_sid = env3.client(app3)
    c_new_sid.initialize(env3.keys.claude)
    assert not c_new_sid.call(env3.keys.claude, "a2a_hello", {"handle": H_CLAUDE}).is_error
    assert "approval" not in c_new_sid.call(env3.keys.claude, "a2a_inbox").tasks[0]
    assert _approval_row(env3, tid3).end_reason == "rebound"

    # (e) Same session calling a2a_hello(handle=H_CLAUDE) twice does NOT end the approval
    env4, _app4, c_t4, _cs4, tid4 = _setup_approved(pg_db)
    env4.clock.advance(seconds=5)
    assert not c_t4.call(env4.keys.claude, "a2a_hello", {"handle": H_CLAUDE}).is_error
    task4 = next(t for t in c_t4.call(env4.keys.claude, "a2a_inbox").tasks if t["task_id"] == tid4)
    assert task4["approval"]["scope"] == "edit"
    assert _approval_row(env4, tid4).ended_at is None


def test_stamp_binder_rule_refuses_unbound_handle_fallback_and_null_binder_and_agy(pg_db):
    env, app, _c_target, _c_sender, _tid = _setup_approved(pg_db)
    # Unbound sibling calling a2a_inbox(handle=H_CLAUDE) without a2a_hello gets no approval block
    c_unbound = env.client(app)
    c_unbound.initialize(env.keys.claude_other)
    inb = c_unbound.call(env.keys.claude_other, "a2a_inbox", {"handle": H_CLAUDE})
    assert not inb.is_error and "approval" not in inb.tasks[0]

    # (d) Handle with NULL bound_mcp_sid_sha256 (pre-migration-8) is refused by approve (`not_bound_since_upgrade`)
    env2 = make_env(pg_db)
    env2.add_session(H_CLAUDE, harness_session_id="sid-old")
    env2.add_session(H_CLAUDE2, harness_session_id="sid-s")
    app2 = env2.app()
    env2.service.bind_is_connected(app2.state.mcp.sessions.has_bound_session)
    c_s = env2.client(app2)
    c_s.initialize(env2.keys.claude)
    assert not c_s.call(env2.keys.claude, "a2a_hello", {"handle": H_CLAUDE2}).is_error
    tid2 = c_s.call(env2.keys.claude, "a2a_send", {"to": H_CLAUDE, "text": "hi"}).data["task_id"]
    c_r = env2.client(app2)
    c_r.initialize(env2.keys.claude)
    assert not c_r.call(env2.keys.claude, "a2a_respond", {"task_id": tid2, "state": "input_required", "handle": H_CLAUDE}).is_error
    review2 = ReviewAdmin(env2.service, env2.store)
    shown2 = run(review2.show({"task_id": tid2, "page": 1}))
    assert shown2["approve_blocker"] == "bound session has no persisted Mcp-Session-Id"
    with pytest.raises(ApprovalRefused) as exc:
        run(
            review2.approve(
                {"task_id": tid2, "scope": "read", "phrase": f"approve {tid2[-6:]} read {shown2['nonce']}"},
                "admin:uid1000",
            )
        )
    assert exc.value.code == "not_bound_since_upgrade"

    # agy handle is refused by approve (`unsupported_harness`)
    env3 = make_env(pg_db)
    env3.add_session(H_AGY, harness_session_id="conv-agy-1")
    env3.add_session(H_CLAUDE2, harness_session_id="sid-s3")
    app3 = env3.app()
    env3.service.bind_is_connected(app3.state.mcp.sessions.has_bound_session)
    c_s3 = env3.client(app3)
    c_s3.initialize(env3.keys.claude)
    assert not c_s3.call(env3.keys.claude, "a2a_hello", {"handle": H_CLAUDE2}).is_error
    tid3 = c_s3.call(env3.keys.claude, "a2a_send", {"to": H_AGY, "text": "hi agy"}).data["task_id"]
    c_agy = env3.client(app3)
    c_agy.initialize(env3.keys.agy)
    assert not c_agy.call(
        env3.keys.agy,
        "a2a_respond",
        {"task_id": tid3, "state": "input_required"},
        meta={"antigravity.google/conversation_id": "conv-agy-1"},
    ).is_error
    review3 = ReviewAdmin(env3.service, env3.store)
    shown3 = run(review3.show({"task_id": tid3, "page": 1}))
    assert shown3["approve_blocker"] == "antigravity sessions cannot be approved yet"
    with pytest.raises(ApprovalRefused) as exc3:
        run(
            review3.approve(
                {"task_id": tid3, "scope": "read", "phrase": f"approve {tid3[-6:]} read {shown3['nonce']}"},
                "admin:uid1000",
            )
        )
    assert exc3.value.code == "unsupported_harness"
