"""#170 point 4: `sessions.bind_epoch`, a counter, replaces the `rebound_at` / `approved_at` time comparison.

The Postgres ordering race that motivated it is `tests/security/test_approval_bind_epoch_race_pg.py`. Here: what
moves the counter, what an approval stores, what refuses a stale one (the live predicate, the review view, the
approve gate), and the migration that adds it.
"""

from __future__ import annotations

import asyncio
import hashlib
from datetime import UTC, datetime, timedelta

import pytest
import sqlalchemy as sa
from conftest import run
from mcp_helpers import H_CLAUDE, H_CLAUDE2, make_env
from store_helpers import migrated_engine

from coordination.admin.protocol import AdminError
from coordination.admin.review import ReviewAdmin
from coordination.approval import ApprovalRow, first_message_digest
from coordination.approval.service import evaluate_live_predicate
from coordination.identity.registry import SessionRegistry
from coordination.service import ApproveGate
from coordination.service.directory import Session
from coordination.service.errors import ReviewStale
from coordination.store import migrations
from coordination.store.engine import make_engine
from coordination.store.tables import sessions, task_approvals

SHA1 = hashlib.sha256(b"mcp-session-1").hexdigest()
SHA2 = hashlib.sha256(b"mcp-session-2").hexdigest()


def _epoch(env, handle: str) -> int:
    async def go() -> int:
        async with env.engine.connect() as conn:
            return (await conn.execute(sa.select(sessions.c.bind_epoch).where(sessions.c.handle == handle))).scalar_one()

    return run(go())


def _bump(env, handle: str) -> None:
    """A bind or revive as the database sees it: the counter moves, no timestamp does."""

    async def go() -> None:
        async with env.engine.begin() as conn:
            await conn.execute(
                sa.update(sessions).where(sessions.c.handle == handle).values(bind_epoch=sessions.c.bind_epoch + 1)
            )

    run(go())


def _approval(env, tid: str):
    async def go():
        async with env.engine.connect() as conn:
            return (await conn.execute(sa.select(task_approvals).where(task_approvals.c.task_id == tid))).one()

    return run(go())


def _pending(pg_db):
    """Target H_CLAUDE and sender H_CLAUDE2, both bound by `a2a_hello`; a question waits for approval and the
    administrator has viewed it (`nonce`)."""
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
    return env, app, review, c_target, c_sender, tid, shown["nonce"]


def _approve(review, tid: str, nonce: str, scope: str = "edit") -> dict:
    return run(review.approve({"task_id": tid, "scope": scope, "phrase": f"approve {tid[-6:]} {scope} {nonce}"}, "admin:uid1000"))


# -- what moves the counter ---------------------------------------------------------------


def test_the_counter_moves_on_a_bind_by_another_session_and_on_a_revive_not_on_the_same_session(pg_db):
    env = make_env(pg_db)
    env.add_session(H_CLAUDE)
    reg = SessionRegistry(env.engine, env.clock)
    assert _epoch(env, H_CLAUDE) == 0  # every session starts at 0

    assert run(reg.bind_mcp_session(H_CLAUDE, SHA1)) is True  # no binder yet counts as a different one
    assert _epoch(env, H_CLAUDE) == 1
    assert run(reg.bind_mcp_session(H_CLAUDE, SHA1)) is False  # the same Mcp-Session-Id again
    assert _epoch(env, H_CLAUDE) == 1
    assert run(reg.bind_mcp_session(H_CLAUDE, SHA2)) is True  # a sibling
    assert _epoch(env, H_CLAUDE) == 2
    assert run(reg.bind_mcp_session(H_CLAUDE, SHA2)) is False
    assert _epoch(env, H_CLAUDE) == 2

    assert run(reg.revive(H_CLAUDE)) is False  # not ended: nothing to revive, nothing counted
    assert _epoch(env, H_CLAUDE) == 2
    env.end_session(H_CLAUDE)
    assert _epoch(env, H_CLAUDE) == 2  # ending is not a bind
    assert run(reg.revive(H_CLAUDE)) is True
    assert _epoch(env, H_CLAUDE) == 3


def test_concurrent_binds_by_different_sessions_are_each_counted_once(pg_db):
    env = make_env(pg_db)
    env.add_session(H_CLAUDE)
    reg = SessionRegistry(env.engine, env.clock)

    async def go():
        shas = [hashlib.sha256(f"sid-{i}".encode()).hexdigest() for i in range(8)]
        return await asyncio.gather(*(reg.bind_mcp_session(H_CLAUDE, s) for s in shas))

    assert run(go()) == [True] * 8
    assert _epoch(env, H_CLAUDE) == 8  # the increment is in the bind statement, under its row lock: none is lost


# -- what an approval stores and what refuses a stale one ---------------------------------


def test_an_approval_stores_the_epoch_of_the_bound_session_and_of_the_sender(pg_db):
    env, _app, review, _c_target, _c_sender, tid, _nonce = _pending(pg_db)
    assert (_epoch(env, H_CLAUDE), _epoch(env, H_CLAUDE2)) == (1, 1)  # one a2a_hello each
    _bump(env, H_CLAUDE)  # the target is bound again, so the two epochs differ and a swapped column cannot pass
    assert (_epoch(env, H_CLAUDE), _epoch(env, H_CLAUDE2)) == (2, 1)
    nonce = run(review.show({"task_id": tid, "page": 1}))["nonce"]  # the bind made the first view stale: view again
    _approve(review, tid, nonce)  # the happy path still approves
    row = _approval(env, tid)
    assert row.ended_at is None
    assert (row.bound_epoch, row.peer_epoch) == (2, 1)


def test_an_approval_of_epoch_n_is_refused_at_n_plus_1_for_the_bound_session_with_no_timestamp_moved(pg_db):
    env, _app, review, c_target, _c_sender, tid, nonce = _pending(pg_db)
    _approve(review, tid, nonce)
    before = c_target.call(env.keys.claude, "a2a_get", {"task_id": tid}).tasks[0]
    assert before["approval"]["scope"] == "edit"  # live at epoch N

    _bump(env, H_CLAUDE)  # N + 1; `rebound_at` and `revived_at` stay where they were
    after = c_target.call(env.keys.claude, "a2a_get", {"task_id": tid}).tasks[0]
    assert "approval" not in after
    assert _approval(env, tid).end_reason == "rebound"


def test_an_approval_of_epoch_n_is_refused_at_n_plus_1_for_the_sender_with_no_timestamp_moved(pg_db):
    env, _app, review, c_target, c_sender, tid, nonce = _pending(pg_db)
    _approve(review, tid, nonce)
    _bump(env, H_CLAUDE2)  # the original sender's session was bound or revived again

    assert not c_sender.call(env.keys.claude, "a2a_send", {"to": H_CLAUDE, "task_id": tid, "text": "more"}).is_error
    task = next(t for t in c_target.call(env.keys.claude, "a2a_inbox").tasks if t["task_id"] == tid)
    assert "approval" not in task
    assert _approval(env, tid).end_reason == "peer_rebound"


def test_a_session_that_ended_and_was_revived_before_anyone_read_the_approval_does_not_get_it_back(pg_db):
    """F14: the session ended and came back under the same handle before any read noticed the end, so `ended_at` is
    NULL again and the only trace left is the counter that `revive` moved."""
    env, _app, review, _c_target, _c_sender, tid, nonce = _pending(pg_db)
    _approve(review, tid, nonce)
    env.end_session(H_CLAUDE)
    assert run(SessionRegistry(env.engine, env.clock).revive(H_CLAUDE)) is True
    assert _epoch(env, H_CLAUDE) == 2
    assert _approval(env, tid).ended_at is None  # nothing has read the approval since

    stored = run(env.store.get(tid))
    block, covered = run(env.service.approval_stamp(stored.task, None, viewer_handle=H_CLAUDE, is_bound_session=True))
    assert block is None and covered is None
    assert _approval(env, tid).end_reason == "rebound"


def test_a_sender_that_was_not_rebound_still_carries_its_follow_up_over(pg_db):
    env, _app, review, c_target, c_sender, tid, nonce = _pending(pg_db)
    _approve(review, tid, nonce)
    assert not c_sender.call(env.keys.claude, "a2a_send", {"to": H_CLAUDE, "task_id": tid, "text": "more"}).is_error
    task = next(t for t in c_target.call(env.keys.claude, "a2a_inbox").tasks if t["task_id"] == tid)
    assert task["approval"]["follow_up"] is True
    assert _approval(env, tid).ended_at is None


def test_the_predicate_compares_epochs_and_ignores_timestamps():
    from a2a.types import a2a_pb2 as pb

    from coordination.store.task_store import IndexRow

    now = datetime(2026, 12, 24, 12, 0, tzinfo=UTC)
    task = pb.Task()
    task.status.state = pb.TaskState.TASK_STATE_SUBMITTED
    task.history.add().parts.add(text="test")
    row = ApprovalRow(
        task_id="t", body_sha256=first_message_digest(task), scope="read", bound_handle="h", peer_principal="p",
        peer_handle=None, origin="local", mode="approve", covered_messages=1, covered_user_messages=1,
        approved_at=now, expires_at=now + timedelta(hours=1), max_followups=5, approved_by="admin", ended_at=None,
        end_reason=None, bound_epoch=4, peer_epoch=None,
    )  # fmt: skip
    index = IndexRow(
        task_id="t", from_principal="p", origin="local", to_card="c", to_handle="h", addressing="handle", hold=None,
        offer_count=0, last_offered_at=None, next_offer_at=None, expires_at=None, released_at=None,
        sender_seen_version=None,
    )  # fmt: skip

    def live(epoch: int, **times) -> str | None:
        session = Session(
            handle="h", card_id="c", registered_at=now, last_seen_at=now, ended_at=None, bind_epoch=epoch, **times
        )
        return evaluate_live_predicate(row, task=task, index=index, session=session, active_key=True, now=now)

    assert live(4) is None
    assert live(5) == "rebound" and live(3) == "rebound"
    # the timestamps are for display only: a later `rebound_at` / `revived_at` at the same epoch changes nothing
    later = now + timedelta(minutes=5)
    assert live(4, rebound_at=later, revived_at=later) is None


# -- the administrator looked at one session --------------------------------------------


def test_show_then_a_sibling_takes_the_handle_then_approve_is_refused(pg_db):
    env, app, review, c_target, _c_sender, tid, nonce = _pending(pg_db)
    c_sib = env.client(app)
    c_sib.initialize(env.keys.claude_other)
    assert not c_sib.call(env.keys.claude_other, "a2a_hello", {"handle": H_CLAUDE}).is_error
    assert _epoch(env, H_CLAUDE) == 2
    # the sibling is bound and connected, and its session says it waits for the human, as the real one did:
    # only the counter tells it from the session the administrator was shown
    run(env.service._dir.set_respond_state(H_CLAUDE, "awaiting_human", env.clock.now()))  # noqa: SLF001

    with pytest.raises(AdminError) as exc:
        _approve(review, tid, nonce)
    assert exc.value.code == "review_incomplete"  # the view was dropped with its nonce
    assert run(env.service._approvals.get(tid)) is None  # noqa: SLF001

    # a second `show` is a new look at the new holder: it needs its own nonce and then approves
    shown = run(review.show({"task_id": tid, "page": 1}))
    assert shown["nonce"] != nonce
    _approve(review, tid, shown["nonce"])
    assert _approval(env, tid).bound_epoch == 2


def test_the_approve_transaction_checks_the_epoch_of_the_gate_under_the_row_lock(pg_db):
    env, _app, _review, c_target, _c_sender, tid, _nonce = _pending(pg_db)
    sid_sha = hashlib.sha256(c_target.session_id.encode()).hexdigest()
    history_len = len(run(env.store.get(tid)).task.history)
    # same task, same binder; only the counter says the session was bound or revived since it was shown
    stale = ApproveGate(history_len=history_len, total_pages=1, bound_mcp_sid_sha256=sid_sha, bind_epoch=0)
    with pytest.raises(ReviewStale):
        run(env.service.approve(tid, scope="read", actor="admin:uid1000", gate=stale))
    assert run(env.service._approvals.get(tid)) is None  # noqa: SLF001
    fresh = ApproveGate(history_len=history_len, total_pages=1, bound_mcp_sid_sha256=sid_sha, bind_epoch=1)
    run(env.service.approve(tid, scope="read", actor="admin:uid1000", gate=fresh))
    assert _approval(env, tid).bound_epoch == 1


# -- migration 9 -------------------------------------------------------------------------


V8_APPROVAL_COLUMNS = (
    "task_id, body_sha256, scope, bound_handle, peer_principal, peer_handle, origin, mode, covered_messages, "
    "covered_user_messages, approved_at, expires_at, max_followups, approved_by, ended_at, end_reason"
)


def test_migration_9_upgrades_version_8_data_and_ends_the_approvals_that_have_no_epoch(config, monkeypatch):
    async def go():
        engine = make_engine(config)
        try:
            # a real version 8 database: the stream stops there, then the old code's rows are written
            monkeypatch.setattr(migrations, "STEPS", migrations.STEPS[:8])
            monkeypatch.setattr(migrations, "LATEST", 8)
            assert await migrations.migrate(engine) == list(range(1, 9))
            async with engine.begin() as conn:
                columns = {c["name"] for c in await conn.run_sync(lambda c: sa.inspect(c).get_columns("sessions"))}
                assert "bind_epoch" not in columns
                await conn.execute(
                    sa.text(
                        "INSERT INTO sessions (handle, card_id, harness_session_id, registered_at, last_seen_at) "
                        "VALUES ('claude-code@box/one~aaaaaaa1', 'claude-code@box', 'hs1', now(), now())"
                    )
                )
                for task_id, ended in (("task-active", False), ("task-ended", True)):
                    await conn.execute(
                        sa.text(
                            f"INSERT INTO task_approvals ({V8_APPROVAL_COLUMNS}) VALUES (:t, :d, 'edit', "
                            "'claude-code@box/one~aaaaaaa1', 'claude-code@box', NULL, 'local', 'approve', 1, 1, now(), "
                            "now() + interval '1 day', 5, 'admin', :e, :r)"
                        ),
                        {"t": task_id, "d": "a" * 64, "e": datetime(2026, 12, 1, tzinfo=UTC) if ended else None, "r": "revoked" if ended else None},
                    )
            monkeypatch.undo()  # the code of this change
            assert await migrations.migrate(engine) == [9]
            assert await migrations.migrate(engine) == []
            async with engine.connect() as conn:
                epoch = (await conn.execute(sa.select(sessions.c.bind_epoch))).scalar_one()
                rows = {r.task_id: r for r in (await conn.execute(sa.select(task_approvals))).all()}
            return epoch, rows
        finally:
            await engine.dispose()

    epoch, rows = run(go())
    assert epoch == 0  # an existing session starts at 0
    active, ended = rows["task-active"], rows["task-ended"]
    # the pending approval has no epoch to compare: it is over, as an expired one (no compatibility code before 1.0)
    assert active.ended_at is not None and active.end_reason == "cap" and active.bound_epoch == -1
    assert active.peer_epoch is None
    # one that had already ended keeps its reason
    assert ended.end_reason == "revoked" and ended.bound_epoch == -1


def test_a_new_approval_row_needs_a_bound_epoch(config):
    async def go():
        async with migrated_engine(config) as engine:
            async with engine.begin() as conn:
                with pytest.raises(sa.exc.IntegrityError):
                    await conn.execute(
                        sa.text(
                            f"INSERT INTO task_approvals ({V8_APPROVAL_COLUMNS}) VALUES ('t', 'd', 'edit', 'h', 'p', NULL, "
                            "'local', 'approve', 1, 1, now(), now(), 5, 'admin', NULL, NULL)"
                        )
                    )

    run(go())
