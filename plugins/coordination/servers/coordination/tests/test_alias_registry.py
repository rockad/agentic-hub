"""WS1 AliasRegistry tests (set, rebind, release, list, audit, concurrency, grammar)."""

from __future__ import annotations

import asyncio

import pytest
import sqlalchemy as sa
from conftest import run
from service_helpers import CARD_A, H_A1, H_A2, H_B1, service_env

from coordination.identity.aliases import (
    ERR_ENDED_HANDLE,
    ERR_EXISTS,
    ERR_HAS_ALIAS,
    ERR_HOLDER_LIVE,
    ERR_INVALID_ALIAS,
    ERR_NOT_FOUND,
    ERR_QUOTA,
    ERR_UNKNOWN_HANDLE,
    ERR_WRONG_CARD,
    AliasError,
    AliasRegistry,
)
from coordination.store.tables import alias_registry


def _reg(env) -> AliasRegistry:
    return AliasRegistry(env.engine, env.clock, audit=env.audit_log, listeners=env.listeners)


def test_set_alias_rules_constraints_and_quota(config):
    async def go():
        async with service_env(config) as env:
            reg = _reg(env)
            await env.add_session(H_A1)
            await env.add_session(H_A2)
            ended_a = f"{CARD_A}/ended~aaaaaaa3"
            await env.add_session(ended_a, ended=True)
            await env.add_session(H_B1)

            res = await reg.set_alias("pm", H_A1, actor="admin:uid1000")
            assert (res["alias"], res["card_id"], res["handle"]) == ("pm", CARD_A, H_A1)
            assert await reg.resolve("pm") == H_A1
            assert await reg.alias_of(H_A1) == "pm"

            # UNIQUE(handle) -> has_alias
            with pytest.raises(AliasError) as exc:
                await reg.set_alias("pm2", H_A1, actor="admin:uid1000")
            assert exc.value.code == ERR_HAS_ALIAS

            # Duplicate alias -> exists
            with pytest.raises(AliasError) as exc:
                await reg.set_alias("pm", H_A2, actor="admin:uid1000")
            assert exc.value.code == ERR_EXISTS

            # Unknown handle
            with pytest.raises(AliasError) as exc:
                await reg.set_alias("ghost", f"{CARD_A}/ghost~deadbeef", actor="admin:uid1000")
            assert exc.value.code == ERR_UNKNOWN_HANDLE

            # Ended handle
            with pytest.raises(AliasError) as exc:
                await reg.set_alias("old", ended_a, actor="admin:uid1000")
            assert exc.value.code == ERR_ENDED_HANDLE

            # Wrong card when card_id is constrained
            with pytest.raises(AliasError) as exc:
                await reg.set_alias("other", H_B1, actor="admin:uid1000", card_id=CARD_A)
            assert exc.value.code == ERR_WRONG_CARD

            # Quota (default 32; override to 2 via tunables)
            import dataclasses

            from coordination import tunables

            tunables.install(dataclasses.replace(config, alias_max_per_card=2))
            await reg.set_alias("dev", H_A2, actor="admin:uid1000")
            h_a3 = f"{CARD_A}/three~aaaaaaa4"
            await env.add_session(h_a3)
            with pytest.raises(AliasError) as exc:
                await reg.set_alias("qa", h_a3, actor="admin:uid1000")
            assert exc.value.code == ERR_QUOTA

    run(go())


@pytest.mark.parametrize(
    "bad",
    [
        "",
        "pm/1",
        "pm~1",
        "pm@box",
        "PM",
        "pm 1",
        "pm\t1",
        "pm\x1b[31m",
        "pm\n",
        "a" * 33,
        ".pm",
        "_pm",
        "-pm",
    ],
)
def test_set_alias_grammar_fuzz_rejects_invalid_aliases(config, bad):
    async def go():
        async with service_env(config) as env:
            reg = _reg(env)
            await env.add_session(H_A1)
            with pytest.raises(AliasError) as exc:
                await reg.set_alias(bad, H_A1, actor="admin:uid1000")
            assert exc.value.code == ERR_INVALID_ALIAS

    run(go())


def test_rebind_alias_liveness_staleness_and_error_rules(config):
    async def go():
        async with service_env(config) as env:
            reg = _reg(env)
            await env.add_session(H_A1)
            await env.add_session(H_A2)
            h_a3 = f"{CARD_A}/three~aaaaaaa3"
            h_ended = f"{CARD_A}/ended~aaaaaaa4"
            await env.add_session(h_a3)
            await env.add_session(h_ended, ended=True)
            await env.add_session(H_B1)

            await reg.set_alias("pm", H_A1, actor="admin:uid1000")
            await reg.set_alias("taken", h_a3, actor="admin:uid1000")

            # Live non-stale active holder -> holder_live
            with pytest.raises(AliasError) as exc:
                await reg.rebind_alias("pm", H_A2, actor="admin:uid1000")
            assert exc.value.code == ERR_HOLDER_LIVE

            # Listening holder -> holder_live EVEN WHEN last_seen_at > alias_stale_after_s (900s)
            env.listeners.park(H_A1)
            env.clock.advance(seconds=1200)
            with pytest.raises(AliasError) as exc:
                await reg.rebind_alias("pm", H_A2, actor="admin:uid1000")
            assert exc.value.code == ERR_HOLDER_LIVE

            # Unpark -> now (not listening) AND (now - last_seen_at > stale_after_s) -> allowed
            env.listeners.unpark_all()

            # Error checks on target before mutating
            with pytest.raises(AliasError) as exc:
                await reg.rebind_alias("missing", H_A2, actor="admin:uid1000")
            assert exc.value.code == ERR_NOT_FOUND

            with pytest.raises(AliasError) as exc:
                await reg.rebind_alias("pm", H_B1, actor="admin:uid1000")
            assert exc.value.code == ERR_WRONG_CARD

            with pytest.raises(AliasError) as exc:
                await reg.rebind_alias("pm", h_ended, actor="admin:uid1000")
            assert exc.value.code == ERR_ENDED_HANDLE

            with pytest.raises(AliasError) as exc:
                await reg.rebind_alias("pm", f"{CARD_A}/nope~deadbeef", actor="admin:uid1000")
            assert exc.value.code == ERR_UNKNOWN_HANDLE

            with pytest.raises(AliasError) as exc:
                await reg.rebind_alias("pm", h_a3, actor="admin:uid1000")
            assert exc.value.code == ERR_HAS_ALIAS

            # Rebind to H_A2 succeeds because H_A1 is stale & not listening
            rebound = await reg.rebind_alias("pm", H_A2, actor="admin:uid1000")
            assert (rebound["alias"], rebound["handle"], rebound["previous_handle"]) == ("pm", H_A2, H_A1)
            assert await reg.resolve("pm") == H_A2
            assert await reg.alias_of(H_A1) is None

            # Ended holder also allows rebind immediately (without waiting stale_after_s)
            await env.end_session(H_A2)
            rebound2 = await reg.rebind_alias("pm", H_A1, actor="admin:uid1000")
            assert (rebound2["handle"], rebound2["previous_handle"]) == (H_A1, H_A2)

    run(go())


def test_release_alias_allows_live_holder_and_writes_audit_rows(config):
    async def go():
        async with service_env(config) as env:
            reg = _reg(env)
            await env.add_session(H_A1)
            await env.add_session(H_A2)

            await reg.set_alias("pm", H_A1, actor="admin:uid1000")
            env.listeners.park(H_A1)
            env.clock.advance(seconds=1200)
            env.listeners.unpark_all()
            await reg.rebind_alias("pm", H_A2, actor="admin:uid1000")

            # Live & listening holder can still be released explicitly
            env.listeners.park(H_A2)
            rel = await reg.release_alias("pm", actor="admin:uid1000")
            assert (rel["alias"], rel["handle"], rel["liveness"]) == ("pm", H_A2, "listening")
            assert await reg.resolve("pm") is None

            with pytest.raises(AliasError) as exc:
                await reg.release_alias("pm", actor="admin:uid1000")
            assert exc.value.code == ERR_NOT_FOUND

            rows = await env.audit_rows()
            alias_events = [(r.event, r.actor, r.subject, r.detail_json) for r in rows if r.event.startswith("alias_")]
            assert alias_events == [
                ("alias_registered", "admin:uid1000", "pm", {"alias": "pm", "card_id": CARD_A, "handle": H_A1}),
                ("alias_rebound", "admin:uid1000", "pm", {"alias": "pm", "from_handle": H_A1, "to_handle": H_A2}),
                ("alias_released", "admin:uid1000", "pm", {"alias": "pm", "handle": H_A2}),
            ]

    run(go())


def test_concurrent_set_alias_same_alias_one_succeeds_one_gets_exists(config):
    async def go():
        async with service_env(config) as env:
            reg = _reg(env)
            await env.add_session(H_A1)
            await env.add_session(H_A2)

            r1, r2 = await asyncio.gather(
                reg.set_alias("pm", H_A1, actor="admin:uid1000"),
                reg.set_alias("pm", H_A2, actor="admin:uid1000"),
                return_exceptions=True,
            )
            outcomes = [r1, r2]
            ok = [o for o in outcomes if isinstance(o, dict)]
            errs = [o for o in outcomes if isinstance(o, AliasError)]
            assert len(ok) == 1 and len(errs) == 1
            assert errs[0].code == ERR_EXISTS

            async with env.engine.connect() as conn:
                count = (await conn.execute(sa.select(sa.func.count()).select_from(alias_registry))).scalar_one()
            assert count == 1

    run(go())


def test_concurrent_set_alias_at_quota_minus_one_serializes_per_card(config):
    async def go():
        import dataclasses

        from coordination import tunables

        async with service_env(config) as env:
            tunables.install(dataclasses.replace(config, alias_max_per_card=2))
            reg = _reg(env)
            h_a3 = f"{CARD_A}/three~aaaaaaa3"
            await env.add_session(H_A1)
            await env.add_session(H_A2)
            await env.add_session(h_a3)

            # Seed 1 alias so card is at (max - 1) = 1
            await reg.set_alias("first", H_A1, actor="admin:uid1000")

            r1, r2 = await asyncio.gather(
                reg.set_alias("second", H_A2, actor="admin:uid1000"),
                reg.set_alias("third", h_a3, actor="admin:uid1000"),
                return_exceptions=True,
            )
            outcomes = [r1, r2]
            ok = [o for o in outcomes if isinstance(o, dict)]
            errs = [o for o in outcomes if isinstance(o, AliasError)]
            assert len(ok) == 1 and len(errs) == 1, outcomes
            assert errs[0].code == ERR_QUOTA

            async with env.engine.connect() as conn:
                count = (
                    await conn.execute(
                        sa.select(sa.func.count())
                        .select_from(alias_registry)
                        .where(alias_registry.c.card_id == CARD_A)
                    )
                ).scalar_one()
            assert count == 2

    run(go())
