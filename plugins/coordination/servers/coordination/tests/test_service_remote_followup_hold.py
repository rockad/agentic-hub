"""M1 (2026-11-29 review, spec 6.4): a remote peer's follow-up puts a released task back on hold, and
`review show` then shows only the messages added since the last release. Service level, real Postgres.
The route-level proof is `tests/security/test_remote_followup_after_release_is_held.py`."""

from __future__ import annotations

import pytest

from a2a.types import a2a_pb2 as pb
from conftest import run
from coordination.admin.review import ReviewAdmin
from coordination.service.errors import QuotaExceeded, UnsupportedOperation
from coordination.service.quotas import MAX_HELD_PER_PEER
from service_helpers import CARD_A, CARD_B, H_A1, H_B1, local, msg, remote, service_env, to_meta

S = pb.TaskState


def _with_task(message: pb.Message, task_id: str) -> pb.Message:
    message.task_id = task_id
    return message


def texts(frame: dict) -> list[str]:
    return [p["text"] for t in frame["tasks"] for m in t["messages"] for p in m["parts"]]


def test_a_remote_followup_after_release_re_holds_and_review_shows_only_the_new_message(config):
    async def go():
        async with service_env(config) as env:
            await env.add_session(H_A1)
            peer, me = remote("p", (CARD_A,)), local(CARD_A, H_A1)
            review = ReviewAdmin(env.service, env.store)
            first = await env.service.send_message(peer, CARD_A, msg("first body"), metadata=to_meta(H_A1))
            shown_first = await review.show({"task_id": first.id})
            await env.service.release_hold(first.id, actor="aleksandr")
            await env.service.respond(me, first.id, "working")
            held = await env.service.send_message(peer, CARD_A, _with_task(msg("second body", message_id="m-second"), first.id))
            repeat = await env.service.send_message(peer, CARD_A, _with_task(msg("second body", message_id="m-second"), first.id))
            index = await env.store.get_index(first.id)
            shown = await review.show({"task_id": first.id})
            listed = await review.list_held()
            inbox, pending, wake = await env.service.inbox(me), await env.service.pending_count(H_A1), await env.service.has_wake_pending(H_A1)
            with pytest.raises(UnsupportedOperation):  # held again: nothing more grows while it is held
                await env.service.send_message(peer, CARD_A, _with_task(msg("third"), first.id))
            await env.service.release_hold(first.id, actor="aleksandr")
            after = await env.service.get_task(me, first.id)
            return (shown_first, held, repeat, index, shown, listed, inbox, pending, wake, after,
                    await env.transitions_of(first.id), await env.audit_rows("hold_entered"), env.notifier.calls)  # fmt: skip

    shown_first, held, repeat, index, shown, listed, inbox, pending, wake, after, rows, entered, notified = run(go())
    assert shown_first["already_released"] == 0 and texts(shown_first["frame"]) == ["first body"]
    # held again: reported as INPUT_REQUIRED with the constant hold text, the task has both messages
    assert held.status.state == S.TASK_STATE_INPUT_REQUIRED and len(held.history) == 2
    assert held.status.message.parts[0].text == "Held for human review by the recipient. No action needed."
    assert len(repeat.history) == 2  # a retry of the same message id is idempotent, not an error
    assert index.hold == "quarantine" and index.next_offer_at is None and index.offer_count == 0
    assert index.expires_at is not None
    # review show and list: only what was added since the release
    assert shown["already_released"] == 1 and texts(shown["frame"]) == ["second body"]
    assert shown["size_bytes"] == len("second body") and listed["held"][0]["size_bytes"] == len("second body")
    # the recipient side: counted as held, not listed, not pending, not woken
    assert inbox.items == [] and inbox.held_for_review == 1 and pending == 0 and wake is False
    # a second release offers it again, once
    assert after.status.state == S.TASK_STATE_SUBMITTED and len(after.history) == 2
    assert [(f, t) for f, t, _ in rows][-2:] == [("TASK_STATE_WORKING", "QUARANTINED"), ("QUARANTINED", "TASK_STATE_SUBMITTED")]
    assert [r.actor for r in entered] == ["r1234abcd", "r1234abcd"]
    assert H_A1 in notified  # only the second release (and the first) notify; the re-hold did not add one


def test_the_per_peer_held_quota_also_bounds_re_holds(config):
    async def go():
        async with service_env(config) as env:
            await env.add_session(H_A1)
            peer, me = remote("p", (CARD_A,)), local(CARD_A, H_A1)
            ids = []
            for i in range(MAX_HELD_PER_PEER):
                env.clock.advance(seconds=61)  # stay under the 10 per minute SendMessage rate
                ids.append((await env.service.send_message(peer, CARD_A, msg(f"t{i}"), metadata=to_meta(H_A1))).id)
            await env.service.release_hold(ids[0], actor="aleksandr")  # one slot free, then taken again
            env.clock.advance(seconds=61)
            await env.service.send_message(peer, CARD_A, msg("one more"), metadata=to_meta(H_A1))
            env.clock.advance(seconds=61)
            with pytest.raises(QuotaExceeded, match="held-task quota"):  # the re-hold of the released task needs a slot too
                await env.service.send_message(peer, CARD_A, _with_task(msg("follow-up"), ids[0]))
            return await env.service.get_task(me, ids[0])

    still = run(go())
    assert still.status.state == S.TASK_STATE_SUBMITTED and len(still.history) == 1  # nothing was appended


def test_a_local_followup_is_never_held(config):
    async def go():
        async with service_env(config) as env:
            await env.add_session(H_A1)
            sender, me = local(CARD_B, H_B1), local(CARD_A, H_A1)
            task = await env.service.send_message(sender, CARD_A, msg("first"), metadata=to_meta(H_A1))
            await env.service.respond(me, task.id, "working")
            after = await env.service.send_message(sender, CARD_A, _with_task(msg("more"), task.id))
            return after, await env.store.get_index(task.id), await env.service.pending_count(H_A1), await env.audit_rows("hold_entered")

    after, index, pending, entered = run(go())
    assert after.status.state == S.TASK_STATE_WORKING and index.hold is None
    assert pending == 1 and entered == []
