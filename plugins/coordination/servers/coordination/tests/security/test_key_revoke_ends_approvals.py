"""WS5 security red test (spec 4.3, 7.1, 12.4 m-6): key revocation vs active card keys & rotation grace."""

from __future__ import annotations

from datetime import timedelta

import pytest
from a2a.types import a2a_pb2 as pb
from conftest import run
from coordination.a2a.cards import CardDefinition, CardRegistry
from coordination.admin.hooks import RevokeHooks
from coordination.admin.keyadmin import KeyAdmin
from coordination.admin.keystore import SqlKeyAdminStore
from coordination.admin.protocol import PHRASE_CHARS
from coordination.admin.review import ReviewAdmin
from coordination.approval.digest import first_message_digest
from coordination.approval.service import evaluate_live_predicate, has_active_key_for_principal
from coordination.approval.store import ApprovalRow, ApprovalStore
from coordination.auth import parse_key
from mcp_helpers import CARD_CLAUDE, H_CLAUDE, H_CLAUDE2, local_caller, make_env, peer_caller


@pytest.fixture
def env(pg_db):
    return make_env(pg_db)


def _is_live(env, task_id: str) -> tuple[bool, str | None]:
    async def check() -> tuple[bool, str | None]:
        row = await ApprovalStore(env.engine).get(task_id)
        if row is None:
            return (False, "missing")
        if row.ended_at is not None:
            return (False, row.end_reason)
        now = env.clock.now()
        stored = await env.store.get(task_id)
        index = await env.store.get_index(task_id)
        if stored is None or index is None:
            return (False, "missing")
        sess = await env.service._dir.session(row.bound_handle)  # noqa: SLF001
        async with env.engine.connect() as conn:
            active_key = await has_active_key_for_principal(conn, row.peer_principal, now)
        reason = evaluate_live_predicate(
            row,
            task=stored.task,
            index=index,
            session=sess,
            active_key=active_key,
            now=now,
        )
        return (reason is None, reason)

    return run(check())


def test_revoking_last_local_key_ends_approval_while_second_key_or_grace_keeps_it(env):
    env.add_session(H_CLAUDE)
    env.add_session(H_CLAUDE2)
    app = env.app()
    env.service.bind_is_connected(app.state.mcp.sessions.has_bound_session)

    c_recip = env.client(app)
    c_recip.initialize(env.keys.claude)
    assert not c_recip.call(env.keys.claude, "a2a_hello", {"handle": H_CLAUDE}).is_error

    sender = local_caller(CARD_CLAUDE, H_CLAUDE2)
    task = env.send(sender, H_CLAUDE, "read repo")
    run(env.service.respond(local_caller(CARD_CLAUDE, H_CLAUDE), task.id, "input_required", text="ok?"))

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

    keys_store = SqlKeyAdminStore(env.engine)
    cards = CardRegistry({CARD_CLAUDE: CardDefinition(CARD_CLAUDE)})

    async def card_exists(c: str) -> bool:
        return cards.get(c) is not None

    key_admin = KeyAdmin(env.config, env.clock, keys_store, env.audit_log, RevokeHooks(), card_exists)

    # Revoke claude_other while claude is still active -> approval remains live
    run(key_admin.revoke({"key_id": env.keys.ids["claude_other"]}, "admin:uid1000"))
    assert "approval" in c_recip.call(env.keys.claude, "a2a_get", {"task_id": task.id}).tasks[0]

    # Rotate claude with 2h grace -> old key in grace window AND new key keep approval live
    rotated = run(key_admin.rotate({"key_id": env.keys.ids["claude"], "grace": "2h"}, "admin:uid1000"))
    new_key_id = parse_key(rotated["token"]).key_id
    assert "approval" in c_recip.call(env.keys.claude, "a2a_get", {"task_id": task.id}).tasks[0]
    assert _is_live(env, task.id) == (True, None)

    # Revoke new key while old rotated key is still inside 2h grace window -> still active
    run(key_admin.revoke({"key_id": new_key_id}, "admin:uid1000"))
    assert "approval" in c_recip.call(env.keys.claude, "a2a_get", {"task_id": task.id}).tasks[0]

    # Advance past grace window (2h+) so NO active key remains for CARD_CLAUDE -> approval no longer live
    env.clock.advance(hours=3)
    assert _is_live(env, task.id) == (False, "key_revoked")


def test_revoking_remote_peer_key_ends_approvals_for_peer_principal_immediately(env):
    env.add_session(H_CLAUDE)
    task = env.send(peer_caller(), H_CLAUDE, "from peer")
    now = env.clock.now()
    row = ApprovalRow(
        task_id=task.id,
        body_sha256=first_message_digest(task),
        scope="read",
        bound_handle=H_CLAUDE,
        peer_principal="peer:peer1",
        peer_handle=None,
        origin="local",
        mode="approve",
        covered_messages=len(task.history),
        covered_user_messages=sum(1 for m in task.history if m.role == pb.Role.ROLE_USER),
        approved_at=now,
        expires_at=now + timedelta(hours=24),
        max_followups=5,
        approved_by="admin:uid1000",
        ended_at=None,
        end_reason=None,
        bound_epoch=0,
        peer_epoch=None,
    )
    store = ApprovalStore(env.engine)

    async def insert_row() -> None:
        async with env.engine.begin() as conn:
            await store.insert_in(conn, row)

    run(insert_row())
    assert _is_live(env, task.id) == (True, None)

    keys_store = SqlKeyAdminStore(env.engine)

    async def card_exists(_c: str) -> bool:
        return True

    key_admin = KeyAdmin(env.config, env.clock, keys_store, env.audit_log, RevokeHooks(), card_exists)
    run(key_admin.revoke({"key_id": env.keys.ids["peer"]}, "admin:uid1000"))
    assert _is_live(env, task.id) == (False, "key_revoked")
