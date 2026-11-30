"""M1 (2026-11-29 review, spec 6.4): a remote peer's follow-up puts a released task back on hold, and
`review show` then shows only the messages added since the last release. Service level, real Postgres.
The route-level proof is `tests/security/test_remote_followup_after_release_is_held.py`."""

from __future__ import annotations

import asyncio
from datetime import timedelta

import pytest

from a2a.types import a2a_pb2 as pb
from conftest import run
from coordination.admin.review import ReviewAdmin
from coordination.service.errors import CardNotAllowed, QuotaExceeded, UnsupportedOperation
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
            env.clock.advance(hours=1)  # the re-hold must restart the clock, not keep the old expiry
            followed_at, notified_before = env.clock.now(), len(env.notifier.calls)
            held = await env.service.send_message(peer, CARD_A, _with_task(msg("second body", message_id="m-second"), first.id))
            notified_after = len(env.notifier.calls)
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
                    await env.transitions_of(first.id), await env.audit_rows("hold_entered"), env.notifier.calls,
                    followed_at, notified_before, notified_after, env.settings.quarantine_ttl_h)  # fmt: skip

    (shown_first, held, repeat, index, shown, listed, inbox, pending, wake, after, rows, entered, notified,
     followed_at, notified_before, notified_after, ttl_h) = run(go())
    assert shown_first["already_released"] == 0 and texts(shown_first["frame"]) == ["first body"]
    # held again: reported as INPUT_REQUIRED with the constant hold text, the task has both messages
    assert held.status.state == S.TASK_STATE_INPUT_REQUIRED and len(held.history) == 2
    assert held.status.message.parts[0].text == "Held for human review by the recipient. No action needed."
    assert len(repeat.history) == 2  # a retry of the same message id is idempotent, not an error
    assert index.hold == "quarantine" and index.next_offer_at is None and index.offer_count == 0
    assert index.expires_at == followed_at + timedelta(hours=ttl_h)  # the TTL restarted at the follow-up
    # review show and list: only what was added since the release
    assert shown["already_released"] == 1 and texts(shown["frame"]) == ["second body"]
    assert shown["size_bytes"] == len("second body") and listed["held"][0]["size_bytes"] == len("second body")
    # the recipient side: counted as held, not listed, not pending, not woken
    assert inbox.items == [] and inbox.held_for_review == 1 and pending == 0 and wake is False
    # a second release offers it again, once
    assert after.status.state == S.TASK_STATE_SUBMITTED and len(after.history) == 2
    assert [(f, t) for f, t, _ in rows][-2:] == [("TASK_STATE_WORKING", "QUARANTINED"), ("QUARANTINED", "TASK_STATE_SUBMITTED")]
    assert [r.actor for r in entered] == ["r1234abcd", "r1234abcd"]
    assert notified_after == notified_before  # the re-hold (and the repeat of it) notified nobody
    assert notified == [H_A1, H_A1]  # only the two releases notified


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


@pytest.mark.parametrize("answered", [False, True], ids=["released_but_unanswered_SUBMITTED", "answered_WORKING"])
def test_the_re_hold_restarts_the_hold_ttl_in_both_released_states(config, answered):
    """Minor 5 of the M1 review: `expires_at` is exactly follow-up time + the hold TTL, not just "set"."""

    async def go():
        async with service_env(config) as env:
            await env.add_session(H_A1)
            peer, me = remote("p", (CARD_A,)), local(CARD_A, H_A1)
            first = await env.service.send_message(peer, CARD_A, msg("first"), metadata=to_meta(H_A1))
            await env.service.release_hold(first.id, actor="aleksandr")
            if answered:
                await env.service.respond(me, first.id, "working")
            env.clock.advance(hours=5)  # long enough that a kept old expiry (release + submitted TTL) differs
            at = env.clock.now()
            held = await env.service.send_message(peer, CARD_A, _with_task(msg("more"), first.id))
            return held, at, await env.store.get_index(first.id), env.settings.quarantine_ttl_h

    held, at, index, ttl_h = run(go())
    assert held.status.state == S.TASK_STATE_INPUT_REQUIRED and index.hold == "quarantine"
    assert index.expires_at == at + timedelta(hours=ttl_h)


async def _peer_at_the_cap_with_released_tasks(env, peer, released: int):
    """The peer holds MAX_HELD_PER_PEER - 1 tasks, and `released` other tasks are released (SUBMITTED)."""
    ids = []
    for i in range(released):
        env.clock.advance(seconds=61)  # stay under the 10 per minute SendMessage rate
        ids.append((await env.service.send_message(peer, CARD_A, msg(f"r{i}"), metadata=to_meta(H_A1))).id)
    for task_id in ids:
        await env.service.release_hold(task_id, actor="aleksandr")
    for i in range(MAX_HELD_PER_PEER - 1):
        env.clock.advance(seconds=61)
        await env.service.send_message(peer, CARD_A, msg(f"h{i}"), metadata=to_meta(H_A1))
    assert await env.store.count_held("peer:p") == MAX_HELD_PER_PEER - 1
    return ids


def test_concurrent_re_holds_cannot_push_a_peer_over_the_held_quota(config):
    """Minor 4: the quota is checked inside the write, under a per-peer lock. With one slot free, five
    simultaneous follow-ups to five released tasks win exactly one slot between them."""

    async def go():
        async with service_env(config) as env:
            await env.add_session(H_A1)
            peer = remote("p", (CARD_A,))
            ids = await _peer_at_the_cap_with_released_tasks(env, peer, 5)
            env.clock.advance(seconds=61)
            results = await asyncio.gather(
                *(env.service.send_message(peer, CARD_A, _with_task(msg(f"f{i}"), t)) for i, t in enumerate(ids)),
                return_exceptions=True,
            )
            return results, await env.store.count_held("peer:p")

    results, held = run(go())
    assert held == MAX_HELD_PER_PEER
    assert sum(isinstance(r, pb.Task) for r in results) == 1
    assert sum(isinstance(r, QuotaExceeded) for r in results) == 4, results


def test_the_atomic_check_alone_refuses_a_re_hold_over_the_quota(config):
    """Deterministic version of the race: the early-exit count is blinded (it said "room" before another
    writer took the slot), the write still refuses and appends nothing."""

    async def go():
        async with service_env(config) as env:
            await env.add_session(H_A1)
            me, peer = local(CARD_A, H_A1), remote("p", (CARD_A,))
            ids = await _peer_at_the_cap_with_released_tasks(env, peer, 2)
            env.clock.advance(seconds=61)
            await env.service.send_message(peer, CARD_A, _with_task(msg("takes the last slot"), ids[0]))
            assert await env.store.count_held("peer:p") == MAX_HELD_PER_PEER
            real = env.store.count_held

            async def blind(principal):  # the stale early read of a lost race
                return 0

            env.store.count_held = blind
            env.clock.advance(seconds=61)
            try:
                with pytest.raises(QuotaExceeded, match="held-task quota"):
                    await env.service.send_message(peer, CARD_A, _with_task(msg("over"), ids[1]))
                env.clock.advance(seconds=61)
                with pytest.raises(QuotaExceeded, match="held-task quota"):  # a new held task: same inside check
                    await env.service.send_message(peer, CARD_A, msg("new"), metadata=to_meta(H_A1))
            finally:
                env.store.count_held = real
            return await env.service.get_task(me, ids[1]), await real("peer:p"), await env.audit_rows("hold_entered")

    still, held, entered = run(go())
    assert still.status.state == S.TASK_STATE_SUBMITTED and len(still.history) == 1  # nothing appended
    assert held == MAX_HELD_PER_PEER
    assert len(entered) == 2 + (MAX_HELD_PER_PEER - 1) + 1  # two first holds, 19 more, one re-hold: the refused writes left no row


def test_a_peer_whose_card_grant_was_removed_cannot_follow_up_its_old_task(config):
    """Beside the M1 minors: `_follow_up` checks the task's card against `cards_allowed` like a new task does,
    with the same constant refusal, and appends and holds nothing."""

    async def go():
        async with service_env(config) as env:
            await env.add_session(H_A1)
            me = local(CARD_A, H_A1)
            first = await env.service.send_message(remote("p", (CARD_A,)), CARD_A, msg("first"), metadata=to_meta(H_A1))
            await env.service.release_hold(first.id, actor="aleksandr")
            revoked = remote("p", (CARD_B,))  # same peer, the grant for CARD_A is gone
            with pytest.raises(CardNotAllowed, match="card not allowed"):
                await env.service.send_message(revoked, CARD_A, _with_task(msg("more"), first.id))
            with pytest.raises(CardNotAllowed, match="card not allowed"):  # whatever tenant the request names
                await env.service.send_message(revoked, CARD_B, _with_task(msg("more"), first.id))
            return await env.service.get_task(me, first.id), await env.store.get_index(first.id), await env.audit_rows("hold_entered")

    after, index, entered = run(go())
    assert after.status.state == S.TASK_STATE_SUBMITTED and len(after.history) == 1
    assert index.hold is None and len(entered) == 1  # only the first hold
