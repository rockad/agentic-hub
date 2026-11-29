"""WS2 of decision Z25: the sender update counter and the `sent` listing, at the service and store
layer, on a real Postgres.

The counter is the number of tasks a SESSION sent that are in an answered state (completed, failed,
rejected, input_required, canceled) and that it has not read since. Rules these tests pin:

- it counts a task once, however many times anything asks;
- `working` and `submitted` are not an answer;
- `get_task(mark_seen=True)` by the sending session clears it; a read by another session of the
  same card, or without `mark_seen`, does not;
- the mark is the task version of the read, so a change after the read counts again and a stale
  mark never hides a newer state;
- cancelling the task yourself is not an answer;
- it never wakes anybody and never enters the pending count of either side.
"""

from __future__ import annotations

import pytest
from a2a.types import a2a_pb2 as pb
from conftest import run
from service_helpers import CARD_A, CARD_B, CARD_C, H_A1, H_A2, H_B1, local, msg, remote, service_env, to_meta
from store_helpers import FakeClock

from coordination.service.errors import InvalidParams

S = pb.TaskState


async def sent_task(env, *, to: str = H_B1, sender=None, text: str = "work") -> pb.Task:
    sender = sender or local(CARD_A, H_A1)
    return await env.service.send_message(sender, to.split("/", 1)[0], msg(text), metadata=to_meta(to))


async def setup(env) -> None:
    for handle in (H_A1, H_A2, H_B1):
        await env.add_session(handle)


@pytest.mark.parametrize("state", ["completed", "failed", "rejected", "input_required"])
def test_an_answer_counts_once_for_the_sender_and_only_for_the_sender(config, state):
    async def go():
        async with service_env(config) as env:
            await setup(env)
            task = await sent_task(env)
            before = await env.service.sent_answered_count(H_A1)
            await env.service.respond(local(CARD_B, H_B1), task.id, state, text="answer")
            return (
                before,
                await env.service.sent_answered_count(H_A1),
                await env.service.sent_answered_count(H_A1),  # asking again changes nothing
                await env.service.sent_answered_count(H_B1),  # the recipient sent nothing
                await env.service.sent_answered_count(H_A2),  # a sibling of the same card did not send it
            )

    before, first, again, recipient, sibling = run(go())
    assert (before, first, again, recipient, sibling) == (0, 1, 1, 0, 0)


def test_working_and_submitted_are_not_an_answer(config):
    async def go():
        async with service_env(config) as env:
            await setup(env)
            task = await sent_task(env)
            submitted = await env.service.sent_answered_count(H_A1)
            await env.service.respond(local(CARD_B, H_B1), task.id, "working")
            working = await env.service.sent_answered_count(H_A1)
            await env.service.respond(local(CARD_B, H_B1), task.id, "working", text="progress")
            return submitted, working, await env.service.sent_answered_count(H_A1)

    assert run(go()) == (0, 0, 0)


def test_several_tasks_count_one_each(config):
    async def go():
        async with service_env(config) as env:
            await setup(env)
            for i, state in enumerate(["completed", "failed", "rejected"]):
                task = await sent_task(env, text=f"t{i}")
                await env.service.respond(local(CARD_B, H_B1), task.id, state)
            await sent_task(env, text="still open")
            return await env.service.sent_answered_count(H_A1)

    assert run(go()) == 3


def test_a_cancel_by_another_session_counts_and_a_cancel_by_the_sender_does_not(config):
    async def go():
        async with service_env(config) as env:
            await setup(env)
            mine = await sent_task(env, text="mine")
            theirs = await sent_task(env, text="theirs")
            await env.service.cancel_task(local(CARD_A, H_A1), mine.id)
            after_own = await env.service.sent_answered_count(H_A1)
            await env.service.cancel_task(local(CARD_A, H_A2), theirs.id)  # a sibling: same card, same principal
            return after_own, await env.service.sent_answered_count(H_A1)

    assert run(go()) == (0, 1)


def test_an_expired_task_is_an_answer_for_its_sender(config):
    async def go():
        async with service_env(config, submitted_ttl_h=168) as env:
            await setup(env)
            task = await sent_task(env)
            for _ in range(2):
                env.clock.advance(hours=100)
                for handle in (H_A1, H_B1):
                    await env.touch_session(handle)
            await env.service.sweep()
            view = await env.service.get_task(local(CARD_A, H_A1), task.id)
            return view.status.state, await env.service.sent_answered_count(H_A1)

    assert run(go()) == (S.TASK_STATE_REJECTED, 1)


def test_reading_it_as_the_sender_clears_it_and_nothing_else_does(config):
    async def go():
        async with service_env(config) as env:
            await setup(env)
            task = await sent_task(env)
            await env.service.respond(local(CARD_B, H_B1), task.id, "completed", text="done")
            me, sibling = local(CARD_A, H_A1), local(CARD_A, H_A2)
            counts = [await env.service.sent_answered_count(H_A1)]
            await env.service.get_task(me, task.id)  # a plain read: not marked
            counts.append(await env.service.sent_answered_count(H_A1))
            await env.service.get_task(sibling, task.id, mark_seen=True)  # not the sender session
            counts.append(await env.service.sent_answered_count(H_A1))
            await env.service.get_task(local(CARD_B, H_B1), task.id, mark_seen=True)  # the recipient
            counts.append(await env.service.sent_answered_count(H_A1))
            await env.service.get_task(me, task.id, mark_seen=True)
            counts.append(await env.service.sent_answered_count(H_A1))
            await env.service.get_task(me, task.id, mark_seen=True)  # idempotent
            counts.append(await env.service.sent_answered_count(H_A1))
            return counts

    assert run(go()) == [1, 1, 1, 1, 0, 0]


def test_a_later_change_of_state_counts_again_after_the_sender_read_the_question(config):
    """input_required is read, the sender answers it, the recipient finishes: that is a new answer."""

    async def go():
        async with service_env(config) as env:
            await setup(env)
            me, them = local(CARD_A, H_A1), local(CARD_B, H_B1)
            task = await sent_task(env)
            await env.service.respond(them, task.id, "input_required", text="which one?")
            counts = [await env.service.sent_answered_count(H_A1)]
            await env.service.get_task(me, task.id, mark_seen=True)
            counts.append(await env.service.sent_answered_count(H_A1))
            await env.service.send_message(me, CARD_B, msg("the blue one", task_id=task.id))  # back to SUBMITTED
            counts.append(await env.service.sent_answered_count(H_A1))
            await env.service.respond(them, task.id, "completed", text="done")
            counts.append(await env.service.sent_answered_count(H_A1))
            await env.service.get_task(me, task.id, mark_seen=True)
            counts.append(await env.service.sent_answered_count(H_A1))
            return counts

    assert run(go()) == [1, 0, 0, 1, 0]


def test_a_mark_made_from_an_older_read_never_hides_a_newer_state(config):
    """The race the version closes: the sender read the question, the recipient's finish lands, then
    the (late) mark of the first read arrives. It marks the version it read, so the finish still counts."""

    async def go():
        async with service_env(config) as env:
            await setup(env)
            me, them = local(CARD_A, H_A1), local(CARD_B, H_B1)
            task = await sent_task(env)
            await env.service.respond(them, task.id, "input_required", text="which one?")
            stale = (await env.store.get(task.id)).version  # what the sender read
            await env.service.send_message(me, CARD_B, msg("blue", task_id=task.id))
            await env.service.respond(them, task.id, "completed", text="done")
            from coordination.store.task_store import version_number

            changed = await env.store.mark_sender_seen(task.id, version_number(stale))
            after_stale = await env.service.sent_answered_count(H_A1)
            fresh = (await env.store.get(task.id)).version
            changed_fresh = await env.store.mark_sender_seen(task.id, version_number(fresh))
            backwards = await env.store.mark_sender_seen(task.id, version_number(stale))  # never moves back
            return changed, after_stale, changed_fresh, backwards, await env.service.sent_answered_count(H_A1)

    changed, after_stale, changed_fresh, backwards, final = run(go())
    assert (changed, after_stale) == (True, 1)  # the stale mark moved the mark, but the finish is newer
    assert (changed_fresh, backwards, final) == (True, False, 0)


def test_an_answer_does_not_wake_anybody_and_is_not_pending_for_either_side(config):
    async def go():
        async with service_env(config) as env:
            await setup(env)
            env.listeners.park(H_A1)  # the sender is parked: an answer must not wake it
            task = await sent_task(env)
            notified = list(env.notifier.calls)
            await env.service.respond(local(CARD_B, H_B1), task.id, "completed", text="done")
            return (
                await env.service.sent_answered_count(H_A1),
                env.notifier.calls == notified,
                await env.service.has_wake_pending(H_A1),
                await env.service.wake_pending_set(H_A1),
                await env.service.pending_count(H_A1),
                await env.service.pending_count(H_B1),
            )

    count, no_notification, wake, wake_ids, pending_sender, pending_recipient = run(go())
    assert count == 1 and no_notification
    assert wake is False and wake_ids == frozenset()
    assert (pending_sender, pending_recipient) == (0, 0)


def test_only_tasks_a_session_itself_sent_count(config):
    """A task sent to this session, a card task of its card, and a remote peer's held task are not
    "sent by" it, whatever their state."""

    async def go():
        async with service_env(config) as env:
            await setup(env)
            incoming = await sent_task(env, to=H_A1, sender=local(CARD_B, H_B1))
            await env.service.respond(local(CARD_A, H_A1), incoming.id, "completed")  # answered BY this session
            held = await env.service.send_message(remote(), CARD_A, msg("from a peer"))
            return (
                held.status.state,
                await env.service.sent_answered_count(H_A1),
                await env.service.sent_answered_count(H_B1),  # B1 sent `incoming` and it is completed
            )

    held_state, mine, theirs = run(go())
    assert held_state == S.TASK_STATE_INPUT_REQUIRED  # held, stored as input-required: never an answer
    assert (mine, theirs) == (0, 1)


def test_an_ended_or_unknown_session_has_none(config):
    async def go():
        async with service_env(config) as env:
            await setup(env)
            task = await sent_task(env)
            await env.service.respond(local(CARD_B, H_B1), task.id, "completed")
            live = await env.service.sent_answered_count(H_A1)
            await env.end_session(H_A1)
            return live, await env.service.sent_answered_count(H_A1), await env.service.sent_answered_count("nope")

    assert run(go()) == (1, 0, 0)


# -- the `sent` listing ---------------------------------------------------------------------------


def test_the_sent_listing_shows_state_and_unseen_and_changes_nothing(config):
    async def go():
        async with service_env(config) as env:
            await setup(env)
            me = local(CARD_A, H_A1)
            clock: FakeClock = env.clock
            done = await sent_task(env, text="a")
            clock.advance(seconds=1)
            open_ = await sent_task(env, text="b")
            clock.advance(seconds=1)
            await env.service.respond(local(CARD_B, H_B1), done.id, "completed", text="done")
            await sent_task(env, to=H_A1, sender=local(CARD_B, H_B1), text="not mine")
            first = await env.service.sent_tasks(me)
            second = await env.service.sent_tasks(me)  # read only: asking twice is the same
            count_after = await env.service.sent_answered_count(H_A1)
            await env.service.get_task(me, done.id, mark_seen=True)
            third = await env.service.sent_tasks(me)
            limited = await env.service.sent_tasks(me, limit=1)
            return done, open_, first, second, count_after, third, limited

    done, open_, first, second, count_after, third, limited = run(go())
    rows = lambda r: [(i.task.id, i.sent_to, i.answer_unseen) for i in r.items]  # noqa: E731
    assert rows(first) == [(done.id, H_B1, True), (open_.id, H_B1, False)]  # latest change first, only what H_A1 sent
    assert rows(second) == rows(first) and first.answered_total == 1 and count_after == 1
    assert rows(third) == [(done.id, H_B1, False), (open_.id, H_B1, False)] and third.answered_total == 0
    assert len(limited.items) == 1


def test_the_sent_listing_of_a_queued_card_task_names_the_card(config):
    async def go():
        async with service_env(config) as env:
            await setup(env)
            task = await env.service.send_message(local(CARD_A, H_A1), CARD_C, msg("to the card"))  # no live session of C: it queues
            result = await env.service.sent_tasks(local(CARD_A, H_A1))
            return task, result

    task, result = run(go())
    assert [(i.task.id, i.sent_to) for i in result.items] == [(task.id, CARD_C)]


def test_the_sent_listing_needs_a_live_bound_session_and_a_sane_limit(config):
    async def go():
        async with service_env(config) as env:
            await setup(env)
            errors = []
            for call in (
                lambda: env.service.sent_tasks(local(CARD_A, None)),
                lambda: env.service.sent_tasks(local(CARD_A, H_A1), limit=0),
                lambda: env.service.sent_tasks(local(CARD_A, H_A1), limit=51),
            ):
                with pytest.raises(Exception) as info:
                    await call()
                errors.append(type(info.value).__name__)
            return errors

    assert run(go()) == ["Forbidden", InvalidParams.__name__, InvalidParams.__name__]


def test_the_counter_fingerprint_changes_with_any_new_answer_and_never_with_a_repeat(config):
    async def go():
        async with service_env(config) as env:
            await setup(env)
            me, them = local(CARD_A, H_A1), local(CARD_B, H_B1)
            empty = await env.service.sent_counter(H_A1)
            a = await sent_task(env, text="a")
            await env.service.respond(them, a.id, "completed")
            one = await env.service.sent_counter(H_A1)
            repeat = await env.service.sent_counter(H_A1)
            await env.service.get_task(me, a.id, mark_seen=True)
            b = await sent_task(env, text="b")
            await env.service.respond(them, b.id, "failed")
            swapped = await env.service.sent_counter(H_A1)  # A read, B answered: the count is 1 again
            await env.service.get_task(me, b.id, mark_seen=True)
            return empty, one, repeat, swapped, await env.service.sent_counter(H_A1), await env.service.sent_counter("nope")

    empty, one, repeat, swapped, cleared, unknown = run(go())
    assert (empty.count, empty.fingerprint) == (0, "") and (cleared.count, cleared.fingerprint) == (0, "")
    assert (unknown.count, unknown.fingerprint) == (0, "")
    assert one == repeat and one.count == swapped.count == 1
    assert one.fingerprint != swapped.fingerprint and len(one.fingerprint) == 16
