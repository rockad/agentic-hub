"""WS2 of decision Z25 at the store: migration 6 (`task_index.sender_seen_version`), the counter
query and the `sent` listing query, on a real Postgres.

- migration 6 adds the column and marks every task that already exists as seen at its current
  version, so an upgrade does not announce old answers; a coordination-only run on an empty
  database (no SDK tables yet) still works;
- `count_sent_answered` counts a task only when the originating session (`coord.from`) AND its card
  (`from_principal`) match, the state is one of the five answered states, it is not held, and the mark
  is NULL or older than the task version;
- `mark_sender_seen` only moves the mark forward.
"""

from __future__ import annotations

import sqlalchemy as sa
from conftest import run
from store_helpers import FakeClock, S, entry, migrated_engine, migrated_store, new_task, set_state

from coordination.store import migrations
from coordination.store.engine import make_engine
from coordination.store.tables import task_index
from coordination.store.task_store import ANSWERED_NAMES

CARD = "claude-code@box"
HANDLE = f"{CARD}/one~aaaaaaa1"
OTHER = f"{CARD}/two~aaaaaaa2"


def sent_task(state: int, sender_handle: str = HANDLE):
    task = new_task(state)
    task.metadata.update({"coord": {"from": sender_handle, "origin": "local"}})
    return task


def test_the_answered_states_are_the_five_of_decision_z25():
    assert set(ANSWERED_NAMES) == {
        "TASK_STATE_COMPLETED", "TASK_STATE_FAILED", "TASK_STATE_REJECTED",
        "TASK_STATE_INPUT_REQUIRED", "TASK_STATE_CANCELED",
    }  # fmt: skip


def test_migration_6_marks_existing_tasks_as_seen_at_their_current_version(config):
    async def go():
        clock = FakeClock()
        async with migrated_engine(config) as engine:
            from coordination.store.task_store import CoordTaskStore

            store = CoordTaskStore(engine, clock=clock)
            done = sent_task(S.TASK_STATE_COMPLETED)
            moved = sent_task(S.TASK_STATE_SUBMITTED)
            await store.create(done, entry(sender=CARD, to_card="antigravity@box"))
            await store.create(moved, entry(sender=CARD, to_card="antigravity@box"))
            await store.transition(moved.id, allowed_from={S.TASK_STATE_SUBMITTED}, mutate=set_state(S.TASK_STATE_WORKING))
            await store.transition(moved.id, allowed_from={S.TASK_STATE_WORKING}, mutate=set_state(S.TASK_STATE_COMPLETED))
            # put the database back to schema version 5, as it was before this migration
            async with engine.begin() as conn:
                await conn.execute(sa.text("ALTER TABLE task_index DROP COLUMN sender_seen_version"))
                await conn.execute(sa.text("ALTER TABLE sessions DROP COLUMN job_id"))  # migration 7 ran in the fixture
                await conn.execute(sa.text("ALTER TABLE sessions DROP COLUMN bind_epoch"))  # migration 9 ran in the fixture
                await conn.execute(sa.text("DROP TABLE IF EXISTS task_approvals"))  # migration 8 ran in the fixture
                await conn.execute(sa.text("DROP TABLE IF EXISTS alias_registry"))
                await conn.execute(
                    sa.text(
                        "ALTER TABLE sessions "
                        "DROP COLUMN state, DROP COLUMN state_at, DROP COLUMN revived_at, "
                        "DROP COLUMN rebound_at, DROP COLUMN bound_mcp_sid_sha256"
                    )
                )
                await conn.execute(sa.text("UPDATE coord_schema_version SET version = 5 WHERE id = 1"))
            applied = await migrations.migrate(engine)
            async with engine.connect() as conn:
                rows = {r.task_id: r.sender_seen_version for r in (await conn.execute(sa.select(task_index))).all()}
            versions = {t.id: (await store.get(t.id)).version for t in (done, moved)}
            return applied, rows, versions, await store.count_sent_answered(HANDLE, CARD), (done, moved)

    applied, rows, versions, count, (done, moved) = run(go())
    assert applied == [6, 7, 8, 9]  # migrations 7 to 9 come after it and do not touch tasks
    assert rows == {done.id: 1, moved.id: 3}  # the version each task had when the step ran
    assert [v._value for v in versions.values()] == [1, 3]
    assert count == 0  # nothing old is announced after the upgrade


def test_migration_6_on_a_database_without_the_sdk_tables_adds_the_column_only(config):
    async def go():
        engine = make_engine(config)
        try:
            applied = await migrations.migrate(engine)  # our stream alone: `task_versions` does not exist
            async with engine.connect() as conn:
                columns = await conn.run_sync(lambda c: [col["name"] for col in sa.inspect(c).get_columns("task_index")])
            return applied, "sender_seen_version" in columns
        finally:
            await engine.dispose()

    applied, has_column = run(go())
    assert 6 in applied and has_column


def test_the_counter_needs_the_session_and_its_card_a_state_a_released_hold_and_an_unseen_version(config):
    async def go():
        clock = FakeClock()
        async with migrated_store(config, clock) as store:
            counted = sent_task(S.TASK_STATE_COMPLETED)
            await store.create(counted, entry(sender=CARD, to_card="antigravity@box"))
            await store.create(sent_task(S.TASK_STATE_WORKING), entry(sender=CARD, to_card="antigravity@box"))
            await store.create(sent_task(S.TASK_STATE_SUBMITTED), entry(sender=CARD, to_card="antigravity@box"))
            await store.create(sent_task(S.TASK_STATE_COMPLETED, OTHER), entry(sender=CARD, to_card="antigravity@box"))
            # a remote peer's task that names our handle in `coord.from`: the principal does not match
            await store.create(sent_task(S.TASK_STATE_COMPLETED), entry(sender="peer:p1", origin="remote", to_card=CARD))
            # a held (quarantined) task is stored input-required with a hold: never an answer
            await store.create(
                sent_task(S.TASK_STATE_INPUT_REQUIRED), entry(sender=CARD, to_card="antigravity@box", hold="quarantine")
            )
            for state in (S.TASK_STATE_FAILED, S.TASK_STATE_REJECTED, S.TASK_STATE_INPUT_REQUIRED, S.TASK_STATE_CANCELED):
                await store.create(sent_task(state), entry(sender=CARD, to_card="antigravity@box"))
            total = await store.count_sent_answered(HANDLE, CARD)
            by_other = await store.count_sent_answered(OTHER, CARD)
            wrong_card = await store.count_sent_answered(HANDLE, "antigravity@box")
            rows = await store.sent_rows(HANDLE, CARD, 50)
            marked = await store.mark_sender_seen(counted.id, 1)
            again = await store.mark_sender_seen(counted.id, 1)
            lower = await store.mark_sender_seen(counted.id, 0)
            return total, by_other, wrong_card, rows, (marked, again, lower), await store.count_sent_answered(HANDLE, CARD)

    total, by_other, wrong_card, rows, marks, after = run(go())
    assert (total, by_other, wrong_card) == (5, 1, 0)
    assert len(rows) == 7 and sum(r.unseen for r in rows) == 5  # the held, remote and other session's tasks are not listed
    assert marks == (True, False, False)  # only forward
    assert after == 4
