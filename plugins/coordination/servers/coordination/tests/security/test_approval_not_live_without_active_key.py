"""Security invariant (R-m2, spec 12.4): revoking sender key ends approval even if RevokeHooks raises."""

from __future__ import annotations

import sqlalchemy as sa
from conftest import run
from coordination.admin.hooks import RevokeHooks
from coordination.admin.keyadmin import KeyAdmin
from coordination.admin.keystore import SqlKeyAdminStore
from coordination.admin.review import ReviewAdmin
from mcp_helpers import CARD_CLAUDE, H_CLAUDE, H_MAC, make_env


def test_revoking_sender_key_ends_approval_even_when_revoke_hooks_raise(pg_db):
    env = make_env(pg_db)
    env.add_session(H_CLAUDE, harness_session_id="sid-target")
    env.add_session(H_MAC, harness_session_id="sid-mac")
    app = env.app()
    env.service.bind_is_connected(app.state.mcp.sessions.has_bound_session)

    c_mac = env.client(app)
    c_mac.initialize(env.keys.mac)
    assert not c_mac.call(env.keys.mac, "a2a_hello", {"handle": H_MAC}).is_error

    c_target = env.client(app)
    c_target.initialize(env.keys.claude)
    assert not c_target.call(env.keys.claude, "a2a_hello", {"handle": H_CLAUDE}).is_error

    tid = c_mac.call(env.keys.mac, "a2a_send", {"to": H_CLAUDE, "text": "run check"}).data["task_id"]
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

    hooks = RevokeHooks()

    async def broken_hook(_key_id: str) -> int:
        raise RuntimeError("hook failed")

    hooks.register("broken", broken_hook)
    key_admin = KeyAdmin(
        env.config, env.clock, SqlKeyAdminStore(env.engine), env.audit_log, hooks, lambda _c: True
    )
    mac_key_id = env.keys.ids["mac"]
    run(key_admin.revoke({"key_id": mac_key_id, "phrase": f"revoke {mac_key_id[:6]}"}, "admin:uid1000"))

    # Even though hook raised, live predicate sees no active key for CARD_MAC -> omits approval!
    inb = c_target.call(env.keys.claude, "a2a_inbox")
    task = next(t for t in inb.tasks if t["task_id"] == tid)
    assert "approval" not in task

    from coordination.store.tables import task_approvals

    async def row():
        async with env.engine.connect() as conn:
            return (await conn.execute(sa.select(task_approvals).where(task_approvals.c.task_id == tid))).one()

    assert run(row()).end_reason == "key_revoked"


def test_second_active_key_on_same_card_keeps_approval_live(pg_db):
    env = make_env(pg_db)
    h_sender = f"{CARD_CLAUDE}/sender~cccc0002"
    env.add_session(h_sender, harness_session_id="sid-s")
    env.add_session(H_CLAUDE, harness_session_id="sid-t")
    app = env.app()
    env.service.bind_is_connected(app.state.mcp.sessions.has_bound_session)

    c_sender = env.client(app)
    c_sender.initialize(env.keys.claude)
    assert not c_sender.call(env.keys.claude, "a2a_hello", {"handle": h_sender}).is_error

    c_target = env.client(app)
    c_target.initialize(env.keys.claude_other)
    assert not c_target.call(env.keys.claude_other, "a2a_hello", {"handle": H_CLAUDE}).is_error

    tid = c_sender.call(env.keys.claude, "a2a_send", {"to": H_CLAUDE, "text": "check"}).data["task_id"]
    assert not c_target.call(
        env.keys.claude_other, "a2a_respond", {"task_id": tid, "state": "input_required", "text": "ok?"}
    ).is_error

    review = ReviewAdmin(env.service, env.store)
    shown = run(review.show({"task_id": tid, "page": 1}))
    run(
        review.approve(
            {"task_id": tid, "scope": "verify", "phrase": f"approve {tid[-6:]} verify {shown['nonce']}"},
            "admin:uid1000",
        )
    )

    key_admin = KeyAdmin(
        env.config, env.clock, SqlKeyAdminStore(env.engine), env.audit_log, RevokeHooks(), lambda _c: True
    )
    kid = env.keys.ids["claude"]
    run(key_admin.revoke({"key_id": kid, "phrase": f"revoke {kid[:6]}"}, "admin:uid1000"))

    # claude_other is still active on CARD_CLAUDE -> approval stays live
    inb = c_target.call(env.keys.claude_other, "a2a_inbox")
    task = next(t for t in inb.tasks if t["task_id"] == tid)
    assert task["approval"]["scope"] == "verify"
