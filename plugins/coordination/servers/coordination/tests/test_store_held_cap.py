"""`HeldCap` (M1 review minor 4): the per-peer held-task quota is checked inside the writing transaction,
under a per-principal lock, so concurrent writers cannot all pass a stale count. Real Postgres."""

from __future__ import annotations

import asyncio

import pytest
import sqlalchemy as sa

from conftest import run
from coordination.store.task_store import HeldCap, HeldCapReached, TaskNotFound
from store_helpers import S, entry, migrated_store, new_task, set_state

PEER = "peer:capped"


async def hold(store, n: int) -> list[str]:
    ids = []
    for i in range(n):
        task = new_task(S.TASK_STATE_INPUT_REQUIRED, task_id=f"held-{i}")
        await store.create(task, entry(sender=PEER, origin="remote", hold="quarantine"))
        ids.append(task.id)
    return ids


def test_create_refuses_at_the_cap_and_writes_nothing(config):
    async def go():
        async with migrated_store(config) as store:
            await hold(store, 3)
            await store.create(new_task(S.TASK_STATE_INPUT_REQUIRED, task_id="ok"), entry(sender=PEER, origin="remote", hold="quarantine"), held_cap=HeldCap(PEER, 4))
            with pytest.raises(HeldCapReached):
                await store.create(new_task(S.TASK_STATE_INPUT_REQUIRED, task_id="over"), entry(sender=PEER, origin="remote", hold="quarantine"), held_cap=HeldCap(PEER, 4))
            # another principal, and a create without a cap, are unaffected
            await store.create(new_task(task_id="other"), entry(sender="peer:other"), held_cap=HeldCap("peer:other", 4))
            return await store.get("over"), await store.get_index("over"), await store.count_held(PEER)

    stored, index, held = run(go())
    assert stored is None and index is None and held == 4  # the refused create left no task, index row or version


def test_transition_refuses_at_the_cap_and_rolls_the_change_back(config):
    async def go():
        async with migrated_store(config) as store:
            await hold(store, 2)
            await store.create(new_task(S.TASK_STATE_WORKING, task_id="w"), entry(sender=PEER, origin="remote"))
            before = await store.get("w")
            with pytest.raises(HeldCapReached):
                await store.transition(
                    "w", allowed_from={S.TASK_STATE_WORKING}, mutate=set_state(S.TASK_STATE_INPUT_REQUIRED),
                    index_update={"hold": "quarantine"}, held_cap=HeldCap(PEER, 2),
                )  # fmt: skip
            after = await store.get("w")
            await store.transition(  # with room it goes through
                "w", allowed_from={S.TASK_STATE_WORKING}, mutate=set_state(S.TASK_STATE_INPUT_REQUIRED),
                index_update={"hold": "quarantine"}, held_cap=HeldCap(PEER, 3),
            )  # fmt: skip
            return before, after, await store.count_held(PEER)

    before, after, held = run(go())
    assert after.task.status.state == S.TASK_STATE_WORKING and after.version == before.version
    assert held == 3


def test_two_writers_of_one_principal_are_serialised_and_of_two_principals_are_not(config):
    """The lock itself, deterministically: while one transaction holds the principal's lock, a second
    `_enforce_held_cap` for the same principal waits; one for another principal does not. Without the lock
    two concurrent writers both read the same count and both pass."""

    async def go():
        async with migrated_store(config) as store:
            async def second(principal: str) -> None:
                async with store._maker.begin() as session:  # noqa: SLF001
                    await store._enforce_held_cap(session, HeldCap(principal, 5))  # noqa: SLF001

            async with store._maker.begin() as first:  # noqa: SLF001
                await store._enforce_held_cap(first, HeldCap(PEER, 5))  # noqa: SLF001
                same = asyncio.create_task(second(PEER))
                done, _ = await asyncio.wait({same}, timeout=1.0)
                blocked = not done
                await asyncio.wait_for(second("peer:unrelated"), timeout=5)  # not blocked by the first
            await asyncio.wait_for(same, timeout=5)  # the first committed: the lock is free
            return blocked

    assert run(go()) is True


def test_the_cap_is_for_a_write_that_adds_a_hold_a_missing_task_is_still_not_found(config):
    async def go():
        async with migrated_store(config) as store:
            with pytest.raises(TaskNotFound):
                await store.transition("nope", allowed_from={S.TASK_STATE_WORKING}, mutate=set_state(S.TASK_STATE_INPUT_REQUIRED), held_cap=HeldCap(PEER, 1))

    run(go())


@pytest.mark.filterwarnings("ignore:Connection is already established")  # SQLAlchemy says it could not pin; our check refuses
def test_the_cap_check_runs_read_committed_and_fails_closed_otherwise(config, pg_server):
    """Review of PR #143, minor 2: the level is pinned for the check whatever the database default is, and a
    transaction that already ran a statement (so it may have a snapshot) cannot be pinned and is refused."""
    database = config.db_url.rsplit("/", 1)[1]
    pg_server.psql("postgres", f"ALTER DATABASE \"{database}\" SET default_transaction_isolation = 'repeatable read'")

    async def go():
        async with migrated_store(config) as store:
            async with store._maker.begin() as session:  # noqa: SLF001
                default = (await session.execute(sa.text("SHOW transaction_isolation"))).scalar_one()
            async with store._maker.begin() as session:  # noqa: SLF001
                await store._enforce_held_cap(session, HeldCap(PEER, 5))  # noqa: SLF001
                pinned = (await session.execute(sa.text("SHOW transaction_isolation"))).scalar_one()
            async with store._maker.begin() as session:  # noqa: SLF001
                await session.execute(sa.text("SELECT 1"))  # a statement first: the snapshot may exist already
                with pytest.raises(RuntimeError, match="needs READ COMMITTED"):
                    await store._enforce_held_cap(session, HeldCap(PEER, 5))  # noqa: SLF001
            return default, pinned

    default, pinned = run(go())
    assert default == "repeatable read" and pinned == "read committed"
