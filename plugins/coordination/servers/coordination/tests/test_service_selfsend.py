"""B9: a card-addressed send is never delivered to, claimable by, or waking the SENDER's own
session (the card is the sender's own). Another session of the same card still receives and claims
it; the refusal of a send to one's own HANDLE (`test_service_send.py`) is unchanged."""

from __future__ import annotations

import pytest
from a2a.types import a2a_pb2 as pb
from conftest import run
from google.protobuf import json_format
from service_helpers import CARD_A, H_A1, H_A2, local, msg, service_env

from coordination.service.errors import Forbidden

S = pb.TaskState


def test_a_self_card_send_waits_in_the_queue_and_does_not_wake_the_sender(config):
    """The sender is the card's only live (and parked) session: the task queues, nobody is told."""

    async def go():
        async with service_env(config) as env:
            await env.add_session(H_A1)
            env.listeners.park(H_A1)
            me = local(CARD_A, H_A1)
            task = await env.service.send_message(me, CARD_A, msg("to my own card"))
            index = await env.store.get_index(task.id)
            inbox = await env.service.inbox(me)
            return (
                task,
                index,
                env.notifier.calls,
                await env.service.has_wake_pending(H_A1),
                await env.service.wake_pending_set(H_A1),
                await env.service.pending_count(H_A1),
                inbox.items,
            )

    task, index, notified, wake, wake_ids, pending, items = run(go())
    assert (index.to_handle, index.addressing, index.to_card) == (None, "card", CARD_A)
    assert task.status.state == S.TASK_STATE_SUBMITTED
    assert notified == []  # the wake machinery was not told
    assert wake is False and wake_ids == frozenset() and pending == 0
    assert items == []  # the originator does not see its own card task in its inbox
    assert _recipient_listening(task) is False  # nobody else is listening


def _recipient_listening(task: pb.Task) -> bool:
    return json_format.MessageToDict(task.metadata)["coord"]["recipientListening"]


def test_the_originator_cannot_claim_its_own_card_task(config):
    async def go():
        async with service_env(config) as env:
            await env.add_session(H_A1)
            me = local(CARD_A, H_A1)
            task = await env.service.send_message(me, CARD_A, msg("mine"))
            errors = []
            for call in (
                lambda: env.service.claim(me, task.id),
                lambda: env.service.respond(me, task.id, "working"),
            ):
                with pytest.raises(Forbidden) as info:
                    await call()
                errors.append(str(info.value))
            return errors, await env.store.get_index(task.id)

    errors, index = run(go())
    assert all("sent" in e for e in errors)
    assert index.to_handle is None  # still unclaimed: it waits for another session


def test_another_session_of_the_card_receives_and_claims_it(config):
    """The sender sends to its own card while another session is parked: routed to the other one,
    and the wake machinery is told about the other one, not the sender."""

    async def go():
        async with service_env(config) as env:
            await env.add_session(H_A1)
            await env.add_session(H_A2)
            env.listeners.park(H_A2)
            env.listeners.park(H_A1)  # the sender is the NEWEST parked listener
            me = local(CARD_A, H_A1)
            task = await env.service.send_message(me, CARD_A, msg("for my sibling"))
            index = await env.store.get_index(task.id)
            mine = await env.service.inbox(me)
            theirs = await env.service.inbox(local(CARD_A, H_A2))
            return index, env.notifier.calls, mine.items, theirs.items

    index, notified, mine, theirs = run(go())
    assert (index.to_handle, index.addressing) == (H_A2, "card")
    assert notified == [H_A2]
    assert mine == [] and len(theirs) == 1


def test_a_queued_self_task_is_claimed_by_a_later_second_session(config):
    async def go():
        async with service_env(config) as env:
            await env.add_session(H_A1)
            me = local(CARD_A, H_A1)
            task = await env.service.send_message(me, CARD_A, msg("wait for a sibling"))
            assert (await env.store.get_index(task.id)).to_handle is None
            await env.add_session(H_A2)  # a second session of the card appears
            other = local(CARD_A, H_A2)
            theirs = await env.service.inbox(other)
            mine = await env.service.inbox(me)
            return task.id, theirs.items, mine.items, await env.store.get_index(task.id)

    task_id, theirs, mine, index = run(go())
    assert [i.task.id for i in theirs] == [task_id]
    assert index.to_handle == H_A2  # claimed by the sibling in the same call (D29)
    assert mine == []


def test_a_card_send_from_another_card_still_queues_and_is_claimable(config):
    """The rule is about the SENDER session only: a session of another card is unaffected."""

    async def go():
        async with service_env(config) as env:
            await env.add_session(H_A1)
            task = await env.service.send_message(local("antigravity@box", "antigravity@box/one~bbbbbbb1"), CARD_A, msg("x"))
            return (await env.service.inbox(local(CARD_A, H_A1))).items, task.id

    items, task_id = run(go())
    assert [i.task.id for i in items] == [task_id]


def test_the_sender_cannot_claim_a_task_that_is_routed_to_its_sibling(config):
    """Pinned: the refusal is `forbidden`, not `already_claimed`, even after the task went to B."""

    async def go():
        async with service_env(config) as env:
            await env.add_session(H_A1)
            await env.add_session(H_A2)
            env.listeners.park(H_A2)
            me = local(CARD_A, H_A1)
            task = await env.service.send_message(me, CARD_A, msg("for B"))
            assert (await env.store.get_index(task.id)).to_handle == H_A2
            with pytest.raises(Forbidden):
                await env.service.claim(me, task.id)

    run(go())


# -- the wake target of a queued card task: the newest listener other than its sender (B9) -------


def test_a_requeued_task_wakes_the_sibling_not_the_newer_sender(config):
    """Scenario A: sender A is the newest parked listener, sibling B is parked, the task is routed
    to B, B does not confirm, the sweep puts it back in the queue: B is woken, A is not asked."""

    async def go():
        async with service_env(config, reoffer_after_s=600) as env:
            await env.add_session(H_A1)
            await env.add_session(H_A2)
            env.listeners.park(H_A2)
            env.listeners.park(H_A1)  # the sender is the newest listener
            task = await env.service.send_message(local(CARD_A, H_A1), CARD_A, msg("hello B"))
            assert (await env.store.get_index(task.id)).to_handle == H_A2
            env.notifier.calls.clear()
            env.clock.advance(seconds=601)
            swept = await env.service.sweep()
            return (
                swept.requeued,
                task.id,
                (await env.store.get_index(task.id)).to_handle,
                list(env.notifier.calls),
                await env.service.has_wake_pending(H_A2),
                await env.service.wake_pending_set(H_A2),
                await env.service.has_wake_pending(H_A1),
                await env.service.wake_pending_set(H_A1),
            )

    requeued, task_id, bound, notified, b_wakes, b_ids, a_wakes, a_ids = run(go())
    assert requeued == 1 and bound is None
    assert notified == [H_A2]  # not the sender
    assert b_wakes is True and b_ids == frozenset({task_id})
    assert a_wakes is False and a_ids == frozenset()


def test_a_queued_self_task_wakes_a_sibling_that_parks_later(config):
    """Scenario B: A is the only session and sends to its own card; B parks later; A re-parks and
    is the newest again. B is still the wake target of A's task."""

    async def go():
        async with service_env(config) as env:
            await env.add_session(H_A1)
            task = await env.service.send_message(local(CARD_A, H_A1), CARD_A, msg("anyone?"))
            await env.add_session(H_A2)
            env.listeners.park(H_A2)
            env.listeners.park(H_A1)  # A re-parks: the newest
            return (
                task.id,
                await env.service.has_wake_pending(H_A2),
                await env.service.wake_pending_set(H_A2),
                await env.service.has_wake_pending(H_A1),
                await env.service.wake_pending_set(H_A1),
                await env.service.pending_count(H_A2),
            )

    task_id, b_wakes, b_ids, a_wakes, a_ids, b_pending = run(go())
    assert b_wakes is True and b_ids == frozenset({task_id}) and b_pending == 1
    assert a_wakes is False and a_ids == frozenset()


def test_the_next_newest_listener_is_woken_only_for_the_newest_ones_tasks(config):
    """Two QUEUED tasks, one from a session of another card and one sent by A1 to its own card; A1 is
    the newest parked listener and A2 the next one. The newest listener is woken for the foreign
    task only (never its own), and the next one is woken for A1's task only (not for the foreign
    one, whose target is the newest listener)."""

    async def go():
        async with service_env(config) as env:
            await env.add_session(H_A1)
            await env.add_session(H_A2)
            env.clock.advance(minutes=30)  # nobody active and nobody parked: both sends queue
            foreign = await env.service.send_message(
                local("antigravity@box", "antigravity@box/one~bbbbbbb1"), CARD_A, msg("from another card")
            )
            own = await env.service.send_message(local(CARD_A, H_A1), CARD_A, msg("from the newest listener"))
            for task in (foreign, own):
                assert (await env.store.get_index(task.id)).to_handle is None, "queued, not routed"
            env.listeners.park(H_A2)
            env.listeners.park(H_A1)  # the newest
            return (
                foreign.id,
                own.id,
                await env.service.wake_pending_set(H_A1),
                await env.service.wake_pending_set(H_A2),
                await env.service.has_wake_pending(H_A2),
            )

    foreign_id, own_id, newest_ids, next_ids, next_wakes = run(go())
    assert newest_ids == frozenset({foreign_id})
    assert next_ids == frozenset({own_id})
    assert next_wakes is True
