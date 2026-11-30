"""Z6 exit test at the store boundary (S1-STATE): a transition, its audit rows and its `task_index`
update commit in ONE transaction, on a real Postgres.

`test_audit.py` proves the same thing through the service (`respond`) with a too-long actor. This
file drives `CoordTaskStore.transition` directly, with an index change that really changes the
row, so "the index is unchanged" is not vacuous, and with failures injected in two different
places:

- a database error raised by the audit INSERT itself (a value one character over the column);
- a trigger on `audit` that raises, which does not depend on what the Python side builds, and
  which fails the SECOND of two audit rows, so the first (valid) row must roll back too.

A refused index compare-and-set (`IndexConflict`) must leave no audit row and no state change.
"""

from __future__ import annotations

from contextlib import asynccontextmanager
from datetime import UTC, datetime
from typing import Any

import pytest
import sqlalchemy as sa
from a2a.server.cluster.version import TaskVersion
from conftest import run
from sqlalchemy.ext.asyncio import AsyncEngine
from store_helpers import FakeClock, S, entry, migrated_engine, new_task, set_state

from coordination.audit import AuditEvent, AuditRow, make_row
from coordination.store.task_store import CoordTaskStore, IndexConflict, IndexRow

TASK = "z6-task"
OFFER_AT = datetime(2026, 11, 14, 13, 0, 0, tzinfo=UTC)


def transition_row(clock: FakeClock, actor: str = "claude-code@box/one~aaaaaaa1") -> AuditRow:
    return make_row(
        clock.now(), AuditEvent.STATE_TRANSITION, actor, TASK,
        task_id=TASK, from_state="TASK_STATE_SUBMITTED", to_state="TASK_STATE_WORKING",
    )  # fmt: skip


def one_too_long(clock: FakeClock) -> AuditRow:
    # Valid for the audit rules (256 characters is their limit), one over `audit.actor` (255).
    return transition_row(clock, "a" * 256)


# The index change every transition below asks for. It differs from the stored row in two columns.
INDEX_CHANGE: dict[str, Any] = {"to_handle": "claude-code@box/one~aaaaaaa1", "next_offer_at": OFFER_AT}


class World:
    """One migrated database with a SUBMITTED, card-addressed, unclaimed task."""

    def __init__(self, engine: AsyncEngine, store: CoordTaskStore, clock: FakeClock) -> None:
        self.engine, self.store, self.clock = engine, store, clock

    async def audit_count(self) -> int:
        async with self.engine.connect() as conn:
            return int((await conn.execute(sa.text("SELECT count(*) FROM audit"))).scalar_one())

    async def snapshot(self) -> tuple[int, Any, IndexRow | None, int]:
        stored = await self.store.get(TASK)
        assert stored is not None
        return stored.task.status.state, stored.version, await self.store.get_index(TASK), await self.audit_count()


@asynccontextmanager
async def in_world(config):
    async with migrated_engine(config) as engine:
        clock = FakeClock()
        store = CoordTaskStore(engine, clock=clock)
        await store.create(new_task(task_id=TASK), entry(to_card="claude-code@box", addressing="card"))
        yield World(engine, store, clock)


FAIL_SECOND_ROW_TRIGGER = (
    """CREATE FUNCTION audit_refuse() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  IF NEW.actor = 'refuse-me' THEN RAISE EXCEPTION 'audit refused by test trigger'; END IF;
  RETURN NEW;
END $$""",
    "CREATE TRIGGER audit_refuse BEFORE INSERT ON audit FOR EACH ROW EXECUTE FUNCTION audit_refuse()",
)


def test_control_a_good_transition_commits_state_version_index_and_audit_together(config):
    async def go():
        async with in_world(config) as w:
            before = await w.snapshot()
            result = await w.store.transition(
                TASK,
                allowed_from={S.TASK_STATE_SUBMITTED},
                mutate=set_state(S.TASK_STATE_WORKING),
                index_update=INDEX_CHANGE,
                audit=lambda _b, _a: [transition_row(w.clock)],
            )
            return before, await w.snapshot(), result.version

    before, after, version = run(go())
    assert (before[0], after[0]) == (S.TASK_STATE_SUBMITTED, S.TASK_STATE_WORKING)
    assert (before[1], after[1]) == (TaskVersion(1), TaskVersion(2))  # the version moved by one ...
    assert version == after[1]  # ... and the transition returned the version it stored
    assert (before[2].to_handle, before[2].next_offer_at) == (None, None)  # the change is real
    assert (after[2].to_handle, after[2].next_offer_at) == (INDEX_CHANGE["to_handle"], OFFER_AT)
    assert (before[3], after[3]) == (0, 1)


@pytest.mark.parametrize("failure", ["insert_error", "trigger_on_second_row"])
def test_a_failed_audit_insert_leaves_state_version_index_and_audit_unchanged(config, failure):
    """The audit INSERT fails after the task and index writes were issued in the transaction."""

    async def go():
        async with in_world(config) as w:
            if failure == "trigger_on_second_row":
                async with w.engine.begin() as conn:
                    for statement in FAIL_SECOND_ROW_TRIGGER:
                        await conn.execute(sa.text(statement))
                rows = [transition_row(w.clock), transition_row(w.clock, "refuse-me")]
            else:
                rows = [one_too_long(w.clock)]
            before = await w.snapshot()
            with pytest.raises(sa.exc.DBAPIError) as raised:
                await w.store.transition(
                    TASK,
                    allowed_from={S.TASK_STATE_SUBMITTED},
                    mutate=set_state(S.TASK_STATE_WORKING),
                    index_update=INDEX_CHANGE,
                    audit=lambda _b, _a: rows,
                )
            return before, await w.snapshot(), str(raised.value.orig), await w.store.check_integrity()

    before, after, error, integrity = run(go())
    assert ("value too long" if failure == "insert_error" else "audit refused by test trigger") in error
    assert after[0] == before[0] == S.TASK_STATE_SUBMITTED  # state unchanged
    assert after[1] == before[1]  # version unchanged
    assert after[2] == before[2] and after[2].to_handle is None  # index row unchanged, claim not applied
    assert after[3] == before[3] == 0  # no audit row, not even the valid first one
    assert integrity.ok


def test_a_refused_index_compare_and_set_writes_no_audit_row_and_changes_no_state(config):
    async def go():
        async with in_world(config) as w:
            before = await w.snapshot()
            with pytest.raises(IndexConflict):
                await w.store.transition(
                    TASK,
                    allowed_from={S.TASK_STATE_SUBMITTED},
                    mutate=set_state(S.TASK_STATE_WORKING),
                    index_update=INDEX_CHANGE,
                    index_expect={"to_handle": "someone-else"},  # the row holds NULL
                    audit=lambda _b, _a: [transition_row(w.clock)],
                )
            return before, await w.snapshot()

    before, after = run(go())
    assert after == before and after[3] == 0

