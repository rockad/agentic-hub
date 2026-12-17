"""WS5 security red test (spec 4.2, 5.1, 12.4 M-1): admin alias rebind never displaces live holder; takeover carries alias."""

from __future__ import annotations

import asyncio

import pytest
import sqlalchemy as sa
from conftest import run
from coordination.store.tables import sessions
from mcp_helpers import CARD_CLAUDE, H_CLAUDE, H_CLAUDE2, make_env
from service_helpers import FakeListeners


@pytest.fixture
def env(pg_db):
    return make_env(pg_db)


def test_admin_paths_cannot_displace_live_holder_and_concurrent_rebinds_serialize(env):
    from coordination.identity.aliases import (
        ERR_EXISTS,
        ERR_HOLDER_LIVE,
        AliasError,
        AliasRegistry,
    )

    h3 = f"{CARD_CLAUDE}/three~aaaaaaa3"
    env.add_session(H_CLAUDE)
    env.add_session(H_CLAUDE2)
    env.add_session(h3)

    listeners = FakeListeners()
    reg = AliasRegistry(env.engine, env.clock, audit=env.audit_log, listeners=listeners)

    run(reg.set_alias("pm", H_CLAUDE, actor="admin:uid1000"))

    # set_alias over existing alias -> exists
    with pytest.raises(AliasError) as exc:
        run(reg.set_alias("pm", H_CLAUDE2, actor="admin:uid1000"))
    assert exc.value.code == ERR_EXISTS
    assert run(reg.resolve("pm")) == H_CLAUDE

    # rebind_alias while active -> holder_live
    with pytest.raises(AliasError) as exc:
        run(reg.rebind_alias("pm", H_CLAUDE2, actor="admin:uid1000"))
    assert exc.value.code == ERR_HOLDER_LIVE

    # rebind_alias while listening even past stale_after_s -> holder_live
    listeners.park(H_CLAUDE)
    env.clock.advance(seconds=1200)
    with pytest.raises(AliasError) as exc:
        run(reg.rebind_alias("pm", H_CLAUDE2, actor="admin:uid1000"))
    assert exc.value.code == ERR_HOLDER_LIVE

    # Unpark -> stale -> refresh candidate sessions so both are live, then two concurrent rebinds race:
    # only one wins, and the live winner cannot be displaced.
    listeners.unpark_all()

    async def refresh_live():
        async with env.engine.begin() as conn:
            await conn.execute(
                sa.update(sessions).where(sessions.c.handle.in_([H_CLAUDE2, h3])).values(last_seen_at=env.clock.now())
            )

    run(refresh_live())

    async def race():
        return await asyncio.gather(
            reg.rebind_alias("pm", H_CLAUDE2, actor="admin:uid1000"),
            reg.rebind_alias("pm", h3, actor="admin:uid1000"),
            return_exceptions=True,
        )

    outcomes = run(race())
    winners = [o for o in outcomes if isinstance(o, dict)]
    losers = [o for o in outcomes if isinstance(o, AliasError)]
    assert len(winners) == 1, outcomes
    assert len(losers) == 1 and losers[0].code == ERR_HOLDER_LIVE, outcomes
    holder = run(reg.resolve("pm"))
    assert holder in (H_CLAUDE2, h3)

    # Newly bound holder is live -> cannot be displaced by rebind_alias
    other = h3 if holder == H_CLAUDE2 else H_CLAUDE2
    with pytest.raises(AliasError) as exc:
        run(reg.rebind_alias("pm", other, actor="admin:uid1000"))
    assert exc.value.code == ERR_HOLDER_LIVE


def test_hello_takeover_keeps_alias_on_handle(env):
    from coordination.identity.aliases import AliasRegistry

    env.add_session(H_CLAUDE)
    reg = AliasRegistry(env.engine, env.clock, audit=env.audit_log)
    run(reg.set_alias("pm", H_CLAUDE, actor="admin:uid1000"))

    app = env.app()
    c1 = env.client(app)
    c1.initialize(env.keys.claude)
    r1 = c1.call(env.keys.claude, "a2a_hello", {"handle": H_CLAUDE})
    assert not r1.is_error and r1.data["alias"] == "pm"

    # Sibling takes over handle H_CLAUDE -> alias follows the handle (M-1)
    c2 = env.client(app)
    c2.initialize(env.keys.claude)
    r2 = c2.call(env.keys.claude, "a2a_hello", {"handle": H_CLAUDE})
    assert not r2.is_error and r2.data["alias"] == "pm"
    assert run(reg.resolve("pm")) == H_CLAUDE
