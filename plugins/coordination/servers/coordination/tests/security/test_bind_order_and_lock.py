"""WS5 security red test (spec 4.1, 12.4 R2-n1): bind lock and DB-before-memory order."""

from __future__ import annotations

import asyncio
import hashlib

import httpx
import pytest
import sqlalchemy as sa
from conftest import run
from coordination.store.tables import sessions
from mcp_helpers import CARD_CLAUDE, HOST, H_CLAUDE, make_env
from wake_helpers import McpAsync


@pytest.fixture
def env(pg_db):
    return make_env(pg_db)


def test_bind_persists_mcp_sid_before_unbind_others_under_per_handle_lock(env, monkeypatch):
    from coordination.mcp.sessions import McpSessions

    env.add_session(H_CLAUDE)
    app = env.app()
    identity = app.state.identity
    registry = identity.registry

    assert hasattr(registry, "bind_lock"), "WS1 must expose per-handle SessionRegistry.bind_lock"
    assert hasattr(registry, "bind_mcp_session"), "WS1 must expose SessionRegistry.bind_mcp_session"

    order: list[str] = []
    orig_bind_db = registry.bind_mcp_session
    orig_unbind = McpSessions.unbind_others

    async def spy_bind_db(handle: str, sid_sha256: str) -> bool:
        assert registry.bind_lock(handle).locked(), "bind_mcp_session must run under per-handle bind_lock"
        order.append("db_update")
        return await orig_bind_db(handle, sid_sha256)

    def spy_unbind(self, handle: str, card: str, session_id: str):
        assert registry.bind_lock(handle).locked(), "unbind_others must run under per-handle bind_lock"
        order.append("unbind_others")
        return orig_unbind(self, handle, card, session_id)

    monkeypatch.setattr(registry, "bind_mcp_session", spy_bind_db)
    monkeypatch.setattr(McpSessions, "unbind_others", spy_unbind)

    c1 = env.client(app)
    c1.initialize(env.keys.claude)
    assert not c1.call(env.keys.claude, "a2a_hello", {"handle": H_CLAUDE}).is_error

    c2 = env.client(app)
    c2.initialize(env.keys.claude)
    assert not c2.call(env.keys.claude, "a2a_hello", {"handle": H_CLAUDE}).is_error

    assert order == ["db_update", "unbind_others", "db_update", "unbind_others"]


def test_concurrent_hellos_leave_in_memory_holder_matching_persisted_binder(env, monkeypatch):
    env.add_session(H_CLAUDE)
    app = env.app()
    mcp = app.state.mcp
    registry = app.state.identity.registry
    orig_bind = registry.bind_mcp_session
    delays = iter((0.05, 0.0))

    async def slow_bind(handle: str, sid_sha256: str) -> bool:
        ok = await orig_bind(handle, sid_sha256)
        await asyncio.sleep(next(delays, 0.0))
        return ok

    monkeypatch.setattr(registry, "bind_mcp_session", slow_bind)

    async def scenario():
        transport = httpx.ASGITransport(app=app, client=("127.0.0.1", 50000))
        async with httpx.AsyncClient(transport=transport, base_url=f"http://{HOST}") as http:
            c1 = McpAsync(http, env.keys.claude)
            c2 = McpAsync(http, env.keys.claude)
            await c1.initialize()
            await c2.initialize()

            await asyncio.gather(
                c1.call("a2a_hello", {"handle": H_CLAUDE}),
                c2.call("a2a_hello", {"handle": H_CLAUDE}),
            )

            async with env.engine.connect() as conn:
                persisted_sha = (
                    await conn.execute(sa.select(sessions.c.bound_mcp_sid_sha256).where(sessions.c.handle == H_CLAUDE))
                ).scalar_one()

            s1 = mcp.sessions.get(c1._sid)
            s2 = mcp.sessions.get(c2._sid)
            holders = [s for s in (s1, s2) if s is not None and s.handle == H_CLAUDE]
            assert len(holders) == 1
            assert hashlib.sha256(holders[0].session_id.encode()).hexdigest() == persisted_sha

            # Subsequent inbox calls succeed only for the session matching persisted bound_mcp_sid_sha256
            winner_client, loser_client = (c1, c2) if holders[0].session_id == c1._sid else (c2, c1)
            assert not (await winner_client.call("a2a_inbox")).get("isError")
            assert (await loser_client.call("a2a_inbox")).get("isError") is True

    run(scenario())
    assert CARD_CLAUDE in H_CLAUDE
