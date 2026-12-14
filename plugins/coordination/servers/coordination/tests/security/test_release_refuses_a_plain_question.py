"""Security invariant (X-1, spec 12.4): `review release` refuses a plain `INPUT_REQUIRED` question."""

from __future__ import annotations

import pytest
from a2a.types import a2a_pb2 as pb
from conftest import run
from coordination.admin.protocol import AdminError
from coordination.admin.review import ReviewAdmin
from coordination.service.errors import InvalidTransition, UnsupportedOperation
from coordination.service.types import ReleaseGate
from service_helpers import CARD_A, H_A1, H_B1, local, msg, service_env, to_meta

ACTOR = "admin:uid1000"


def test_review_release_refuses_a_plain_input_required_question_and_leaves_everything_unchanged(pg_db):
    async def go():
        async with service_env(pg_db()) as env:
            await env.add_session(H_A1)
            await env.add_session(H_B1)
            sender = local(CARD_A, H_B1)
            recipient = local(CARD_A, H_A1)
            task = await env.service.send_message(sender, CARD_A, msg("please help"), metadata=to_meta(H_A1))
            await env.service.respond(recipient, task.id, "input_required", text="which file?")

            before_task = (await env.store.get(task.id)).task
            before_index = await env.store.get_index(task.id)
            before_audit = await env.audit_rows()
            before_notifies = list(env.notifier.calls)

            review = ReviewAdmin(env.service, env.store)
            with pytest.raises((AdminError, InvalidTransition)):
                await review.release({"task_id": task.id, "phrase": f"release {task.id[-6:]}"}, ACTOR)

            with pytest.raises((InvalidTransition, UnsupportedOperation)):
                await env.service.release_hold(
                    task.id, actor=ACTOR, gate=ReleaseGate(history_len=len(before_task.history), total_pages=1)
                )

            after_task = (await env.store.get(task.id)).task
            after_index = await env.store.get_index(task.id)
            after_audit = await env.audit_rows()
            after_notifies = list(env.notifier.calls)
            return before_task, after_task, before_index, after_index, before_audit, after_audit, before_notifies, after_notifies

    b_task, a_task, b_ix, a_ix, b_audit, a_audit, b_notif, a_notif = run(go())
    assert a_task.status.state == pb.TaskState.TASK_STATE_INPUT_REQUIRED
    assert b_task.status.state == a_task.status.state
    assert a_ix.to_handle == b_ix.to_handle == H_A1
    assert a_ix.released_at is None and b_ix.released_at is None
    assert a_ix.offer_count == b_ix.offer_count
    assert a_ix.next_offer_at == b_ix.next_offer_at
    assert "hold_released" not in [r.event for r in a_audit]
    assert len(a_audit) == len(b_audit)
    assert a_notif == b_notif
