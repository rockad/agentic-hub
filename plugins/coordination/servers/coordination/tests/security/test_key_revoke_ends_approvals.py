"""WS5 security red test (spec 4.3, 7.1, 12.4 m-6): key revocation vs active card keys & rotation grace."""

from __future__ import annotations

import pytest
from conftest import run
from coordination.a2a.cards import CardDefinition, CardRegistry
from coordination.admin.hooks import RevokeHooks
from coordination.admin.keyadmin import KeyAdmin
from coordination.admin.keystore import SqlKeyAdminStore
from coordination.auth import parse_key
from mcp_helpers import CARD_CLAUDE, H_CLAUDE, H_CLAUDE2, local_caller, make_env


@pytest.fixture
def env(pg_db):
    return make_env(pg_db)


def test_revoking_last_local_key_ends_approval_while_second_key_or_grace_keeps_it(env):
    from coordination.approval.store import ApprovalStore

    env.add_session(H_CLAUDE)
    env.add_session(H_CLAUDE2)
    app = env.app()

    c_recip = env.client(app)
    c_recip.initialize(env.keys.claude)
    assert not c_recip.call(env.keys.claude, "a2a_hello", {"handle": H_CLAUDE}).is_error

    sender = local_caller(CARD_CLAUDE, H_CLAUDE2)
    task = env.send(sender, H_CLAUDE, "read repo")
    run(env.service.respond(local_caller(CARD_CLAUDE, H_CLAUDE), task.id, "input_required", text="ok?"))

    store = ApprovalStore(env.engine, env.clock)
    run(
        store.grant(
            task_id=task.id,
            scope="read",
            bound_handle=H_CLAUDE,
            peer_principal=CARD_CLAUDE,
            peer_handle=H_CLAUDE2,
            origin="local",
            actor="admin:uid1000",
        )
    )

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
    assert "approval" in c_recip.call(rotated["token"], "a2a_get", {"task_id": task.id}).tasks[0]

    # Revoke new key while old rotated key is still inside 2h grace window -> still active
    run(key_admin.revoke({"key_id": new_key_id}, "admin:uid1000"))
    assert "approval" in c_recip.call(env.keys.claude, "a2a_get", {"task_id": task.id}).tasks[0]

    # Advance past grace window (2h+) so NO active key remains for CARD_CLAUDE -> approval no longer live
    env.clock.advance(hours=3)
    assert run(store.is_live_for_task(task.id)) is False


def test_revoking_remote_peer_key_ends_approvals_for_peer_principal_immediately(env):
    from coordination.approval.store import ApprovalStore

    env.add_session(H_CLAUDE)
    store = ApprovalStore(env.engine, env.clock)
    tid = "00000000-0000-4000-8000-000000000099"
    run(
        store.grant(
            task_id=tid,
            scope="read",
            bound_handle=H_CLAUDE,
            peer_principal="peer:peer1",
            peer_handle=None,
            origin="local",
            actor="admin:uid1000",
        )
    )
    assert run(store.is_live_for_task(tid)) is True

    keys_store = SqlKeyAdminStore(env.engine)

    async def card_exists(_c: str) -> bool:
        return True

    key_admin = KeyAdmin(env.config, env.clock, keys_store, env.audit_log, RevokeHooks(), card_exists)
    run(key_admin.revoke({"key_id": env.keys.ids["peer"]}, "admin:uid1000"))
    assert run(store.is_live_for_task(tid)) is False
