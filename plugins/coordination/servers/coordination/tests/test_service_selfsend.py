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
