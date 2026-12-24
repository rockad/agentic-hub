from __future__ import annotations

import dataclasses
from datetime import UTC, datetime, timedelta

from a2a.types import a2a_pb2 as pb
from conftest import run
from store_helpers import migrated_engine

from coordination.approval import ApprovalRow, ApprovalStore, first_message_digest
from coordination.approval.service import evaluate_live_predicate
from coordination.service.directory import Session
from coordination.store.task_store import IndexRow


def test_approval_store_crud_and_replacement(config):
    async def go():
        async with migrated_engine(config) as engine:
            store = ApprovalStore(engine)
            now = datetime.now(UTC)
            expires = now + timedelta(hours=1)

            row1 = ApprovalRow(
                task_id="task-123",
                body_sha256="abc123sha",
                scope="read",
                bound_handle="card/name~sid8",
                peer_principal="card-sender",
                peer_handle=None,
                origin="local",
                mode="approve",
                covered_messages=1,
                covered_user_messages=1,
                approved_at=now,
                expires_at=expires,
                max_followups=5,
                approved_by="admin:uid1",
                ended_at=None,
                end_reason=None,
                bound_epoch=0,
                peer_epoch=None,
            )

            async with engine.begin() as conn:
                await store.insert_in(conn, row1)

            fetched = await store.get("task-123")
            assert fetched is not None
            assert fetched.task_id == "task-123"
            assert fetched.scope == "read"
            assert fetched.ended_at is None

            # Mark ended
            ended_at = now + timedelta(minutes=10)
            success = await store.mark_ended("task-123", ended_at, "task_end")
            assert success

            fetched_ended = await store.get("task-123")
            assert fetched_ended.ended_at == ended_at
            assert fetched_ended.end_reason == "task_end"

            # Insert new row with same task_id (should delete ended row and insert new active row)
            row2 = ApprovalRow(
                task_id="task-123",
                body_sha256="abc123sha",
                scope="edit",
                bound_handle="card/name~sid8",
                peer_principal="card-sender",
                peer_handle=None,
                origin="local",
                mode="approve",
                covered_messages=1,
                covered_user_messages=1,
                approved_at=now + timedelta(minutes=15),
                expires_at=expires + timedelta(hours=1),
                max_followups=5,
                approved_by="admin:uid1",
                ended_at=None,
                end_reason=None,
                bound_epoch=0,
                peer_epoch=None,
            )
            async with engine.begin() as conn:
                await store.insert_in(conn, row2)

            fetched_new = await store.get("task-123")
            assert fetched_new.scope == "edit"
            assert fetched_new.ended_at is None

    run(go())


def test_approval_store_helpers(config):
    async def go():
        async with migrated_engine(config) as engine:
            store = ApprovalStore(engine)
            now = datetime.now(UTC)

            r1 = ApprovalRow(
                task_id="t1",
                body_sha256="sha1",
                scope="read",
                bound_handle="h1",
                peer_principal="p1",
                peer_handle=None,
                origin="local",
                mode="approve",
                covered_messages=1,
                covered_user_messages=1,
                approved_at=now,
                expires_at=now + timedelta(hours=1),
                max_followups=5,
                approved_by="admin",
                ended_at=None,
                end_reason=None,
                bound_epoch=0,
                peer_epoch=None,
            )
            r2 = ApprovalRow(
                task_id="t2",
                body_sha256="sha2",
                scope="read",
                bound_handle="h1",
                peer_principal="p2",
                peer_handle=None,
                origin="local",
                mode="approve",
                covered_messages=1,
                covered_user_messages=1,
                approved_at=now,
                expires_at=now + timedelta(hours=1),
                max_followups=5,
                approved_by="admin",
                ended_at=None,
                end_reason=None,
                bound_epoch=0,
                peer_epoch=None,
            )

            async with engine.begin() as conn:
                await store.insert_in(conn, r1)
                await store.insert_in(conn, r2)

            async with engine.connect() as conn:
                count = await store.count_active_for_session_in(conn, "h1", now)
                assert count == 2

                ended_ids = await store.end_by_principal_in(conn, "p1", now, "key_revoked")
                assert ended_ids == ["t1"]

            active = await store.list_active(now)
            assert len(active) == 1
            assert active[0].task_id == "t2"

    run(go())


def test_evaluate_live_predicate(config):
    now = datetime.now(UTC)
    row = ApprovalRow(
        task_id="t-eval",
        body_sha256="",
        scope="read",
        bound_handle="handle1",
        peer_principal="card1",
        peer_handle=None,
        origin="local",
        mode="approve",
        covered_messages=1,
        covered_user_messages=1,
        approved_at=now,
        expires_at=now + timedelta(hours=1),
        max_followups=5,
        approved_by="admin",
        ended_at=None,
        end_reason=None,
        bound_epoch=0,
        peer_epoch=None,
    )

    task = pb.Task()
    task.status.state = pb.TaskState.TASK_STATE_SUBMITTED
    msg = task.history.add()
    part = msg.parts.add()
    part.media_type = "text/plain"
    part.text = "test"

    digest = first_message_digest(task)
    row = dataclasses.replace(row, body_sha256=digest)

    index = IndexRow(
        task_id="t-eval",
        from_principal="card1",
        origin="local",
        to_card="card-to",
        to_handle="handle1",
        addressing="handle",
        hold=None,
        offer_count=0,
        last_offered_at=None,
        next_offer_at=None,
        expires_at=None,
        released_at=None,
        sender_seen_version=None,
    )

    session = Session(
        handle="handle1",
        card_id="card-to",
        registered_at=now,
        last_seen_at=now,
        ended_at=None,
        wake_opted_in=None,
        state="working",
        state_at=now,
    )

    # 1. Live state should return None
    res = evaluate_live_predicate(row, task=task, index=index, session=session, active_key=True, now=now)
    assert res is None

    # 2. Expired -> cap
    res = evaluate_live_predicate(row, task=task, index=index, session=session, active_key=True, now=now + timedelta(hours=2))
    assert res == "cap"

    # 3. Active key false -> key_revoked
    res = evaluate_live_predicate(row, task=task, index=index, session=session, active_key=False, now=now)
    assert res == "key_revoked"
