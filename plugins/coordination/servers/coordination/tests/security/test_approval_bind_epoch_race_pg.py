"""Security invariant (#170 point 4, spec 4.3, 12.4 M-1): a bind that STARTED before the approval but reached the
session row after `approve` had locked it must still end the approval.

The old check compared `sessions.rebound_at` with `task_approvals.approved_at`. Both come from the application clock
read BEFORE the statement runs, so a bind that read its clock first, waited on the row lock `approve` holds and
committed last wrote `rebound_at <= approved_at` while the bound session had changed: the predicate said "not rebound"
and the new holder inherited the approval. The counter `sessions.bind_epoch` is written in the bind statement itself,
under the row lock, so the order of the clocks does not matter.

The order is forced, not hoped for: the bind reads its clock and parks before its transaction (a gate on the engine),
`approve` locks the session row and parks inside its transaction (a pause after the approval insert), the bind is
released and the test waits until Postgres reports it waiting on a lock, then `approve` commits.
"""

from __future__ import annotations

import asyncio
import hashlib
from contextlib import asynccontextmanager

import sqlalchemy as sa
from conftest import run
from mcp_helpers import H_CLAUDE, H_CLAUDE2, make_env

from coordination.admin.review import ReviewAdmin
from coordination.identity.registry import SessionRegistry
from coordination.store.tables import sessions, task_approvals

NEW_SID_SHA = hashlib.sha256(b"sibling-mcp-session-id").hexdigest()


class _GatedEngine:
    """An engine whose `begin()` waits for `gate` first: the registry has read its clock by then."""

    def __init__(self, engine, gate: asyncio.Event) -> None:
        self._engine = engine
        self._gate = gate

    def begin(self):
        @asynccontextmanager
        async def cm():
            await self._gate.wait()
            async with self._engine.begin() as conn:
                yield conn

        return cm()


def _setup_pending(pg_db):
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
    return env, review, tid, shown["nonce"]


async def _wait_until_a_backend_waits_on_a_lock(engine) -> None:
    probe = sa.text(
        "SELECT count(*) FROM pg_stat_activity WHERE datname = current_database() AND wait_event_type = 'Lock'"
    )
    for _ in range(100):
        async with engine.connect() as conn:
            if (await conn.execute(probe)).scalar_one() > 0:
                return
        await asyncio.sleep(0.05)
    raise AssertionError("the bind never reached the row lock held by approve")


def test_a_bind_that_commits_after_approve_with_an_earlier_clock_still_ends_the_approval(pg_db):
    env, review, tid, nonce = _setup_pending(pg_db)

    async def go():
        gate, approve_holds_lock, approve_may_commit = asyncio.Event(), asyncio.Event(), asyncio.Event()

        original_insert = env.service._approvals.insert_in

        async def insert_then_pause(conn, row):
            await original_insert(conn, row)  # `tx_pre` already took the session row `FOR UPDATE`
            approve_holds_lock.set()
            await approve_may_commit.wait()

        env.service._approvals.insert_in = insert_then_pause

        registry = SessionRegistry(_GatedEngine(env.engine, gate), env.clock)
        bind = asyncio.create_task(registry.bind_mcp_session(H_CLAUDE, NEW_SID_SHA))
        await asyncio.sleep(0.1)  # the bind has read its clock (T0) and is parked at the gate
        env.clock.advance(seconds=5)  # approve reads a later clock (T0 + 5 s)
        approve = asyncio.create_task(
            review.approve({"task_id": tid, "scope": "edit", "phrase": f"approve {tid[-6:]} edit {nonce}"}, "admin:uid1000")
        )
        await asyncio.wait_for(approve_holds_lock.wait(), 30)
        gate.set()  # the bind's transaction starts only now: its statement reaches the row after approve locked it
        await _wait_until_a_backend_waits_on_a_lock(env.engine)
        approve_may_commit.set()
        await asyncio.wait_for(approve, 30)
        assert await asyncio.wait_for(bind, 30) is True  # a different Mcp-Session-Id: the binder changed

        async with env.engine.connect() as conn:
            srow = (await conn.execute(sa.select(sessions).where(sessions.c.handle == H_CLAUDE))).one()
            arow = (await conn.execute(sa.select(task_approvals).where(task_approvals.c.task_id == tid))).one()
        # the ordering of point 4: the bind committed LAST, yet its timestamp is not later than the approval's
        assert srow.bound_mcp_sid_sha256 == NEW_SID_SHA
        assert srow.rebound_at is not None and srow.rebound_at <= arow.approved_at
        stored = await env.store.get(tid)
        block, _ = await env.service.approval_stamp(
            stored.task, None, viewer_handle=H_CLAUDE, is_bound_session=True
        )
        async with env.engine.connect() as conn:
            arow_after = (await conn.execute(sa.select(task_approvals).where(task_approvals.c.task_id == tid))).one()
        return block, arow_after

    block, arow = run(go())
    assert block is None, "the new holder of the handle was handed the approval of the old one"
    assert arow.ended_at is not None and arow.end_reason == "rebound"
