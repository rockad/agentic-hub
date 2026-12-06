"""#144, service level, real Postgres: the page views of a held task, and the release that waits for them.

`record_review_page` writes what a reviewer was actually shown to `Task.metadata.coord.reviewView`; `release_hold`
given a `ReleaseGate` refuses until every page of the current hold is recorded, atomically with the release. A
RE-HELD follow-up wipes the record, and no view recorded for an earlier hold can count for a later one.
"""

from __future__ import annotations

import asyncio

import pytest
from a2a.types import a2a_pb2 as pb
from conftest import run
from google.protobuf import json_format
from release_helpers import release_for_test
from service_helpers import CARD_A, H_A1, local, msg, remote, service_env, to_meta
from tdefaults import D

from coordination.service import coord as C
from coordination.service.errors import (
    InvalidParams,
    ReviewIncomplete,
    ReviewStale,
    TaskNotFound,
    UnsupportedOperation,
)
from coordination.service.types import ReleaseGate

S = pb.TaskState


def with_task(message: pb.Message, task_id: str) -> pb.Message:
    message.task_id = task_id
    return message


def big_message(count: int = 8, *, message_id: str | None = None) -> pb.Message:
    message = msg("x", message_id=message_id)
    message.ClearField("parts")
    for i in range(count):
        json_format.ParseDict({"i": i, "blob": "z" * (31 * 1024)}, message.parts.add(media_type="application/json").data)
    return message


async def held_task(env, peer, **kw):
    await env.add_session(H_A1)
    return await env.service.send_message(peer, CARD_A, big_message(**kw), metadata=to_meta(H_A1))


def view_of(task: pb.Task) -> dict:
    return C.coord_get(task).get("reviewView", {})


async def stored(env, task_id: str) -> pb.Task:
    return (await env.store.get(task_id)).task


def test_pages_are_recorded_merged_and_sorted_and_the_hold_time_does_not_move(config):
    async def go():
        async with service_env(config) as env:
            peer = remote("p", (CARD_A,))
            first = await held_task(env, peer)
            before = await stored(env, first.id)
            env.clock.advance(minutes=30)
            await env.service.record_review_page(first.id, history_len=1, page=3, total_pages=4)
            await env.service.record_review_page(first.id, history_len=1, page=1, total_pages=4)
            await env.service.record_review_page(first.id, history_len=1, page=3, total_pages=4)  # a repeat
            after = await stored(env, first.id)
            order = await env.store.held_tasks()
            return before, after, [t.id for t, _ in order]

    before, after, order = run(go())
    assert view_of(after) == {"historyLen": 1, "totalPages": 4, "pages": [1, 3]}
    assert after.status.timestamp == before.status.timestamp  # `held_at` and the list order are not a view's to move
    assert after.status.state == before.status.state and len(after.history) == 1
    assert len(order) == 1


def test_a_view_of_other_dimensions_starts_the_record_again_never_adds_to_it(config):
    async def go():
        async with service_env(config) as env:
            first = await held_task(env, remote("p", (CARD_A,)))
            await env.service.record_review_page(first.id, history_len=1, page=1, total_pages=4)
            await env.service.record_review_page(first.id, history_len=1, page=2, total_pages=5)
            return await stored(env, first.id)

    assert view_of(run(go())) == {"historyLen": 1, "totalPages": 5, "pages": [2]}


@pytest.mark.parametrize(
    ("kw", "error"),
    [
        ({"page": 0, "total_pages": 3}, InvalidParams),
        ({"page": 4, "total_pages": 3}, InvalidParams),
        ({"page": 1, "total_pages": 0}, InvalidParams),
        ({"page": 1, "total_pages": D.max_pages + 1}, InvalidParams),
        ({"page": True, "total_pages": 3}, InvalidParams),
        ({"page": 1, "total_pages": 3, "history_len": 0}, InvalidParams),
        ({"page": 1, "total_pages": 3, "history_len": 2}, ReviewStale),  # the task has one message
    ],
    ids=["page-0", "page-past-total", "no-pages", "past-the-bound", "bool", "no-history", "wrong-history"],
)
def test_an_impossible_or_stale_view_is_refused_and_writes_nothing(config, kw, error):
    async def go():
        async with service_env(config) as env:
            first = await held_task(env, remote("p", (CARD_A,)))
            args = {"history_len": 1, **kw}
            with pytest.raises(error):
                await env.service.record_review_page(first.id, **args)
            return await stored(env, first.id)

    assert view_of(run(go())) == {}


def test_only_a_held_task_can_be_viewed(config):
    async def go():
        async with service_env(config) as env:
            first = await held_task(env, remote("p", (CARD_A,)))
            with pytest.raises(TaskNotFound):
                await env.service.record_review_page("no-such-task-0000000000000000000000000000", history_len=1, page=1, total_pages=2)
            await release_for_test(env.service, first.id, "aleksandr")
            with pytest.raises(UnsupportedOperation):  # released: nothing is held any more
                await env.service.record_review_page(first.id, history_len=1, page=1, total_pages=2)
            return await stored(env, first.id)

    assert view_of(run(go())) == {}


def test_release_refuses_until_every_page_of_the_hold_was_viewed(config):
    async def go():
        async with service_env(config) as env:
            first = await held_task(env, remote("p", (CARD_A,)))
            gate = ReleaseGate(history_len=1, total_pages=3)
            await env.service.record_review_page(first.id, history_len=1, page=3, total_pages=3)  # page N only
            with pytest.raises(ReviewIncomplete):
                await env.service.release_hold(first.id, actor="aleksandr", gate=gate)
            await env.service.record_review_page(first.id, history_len=1, page=1, total_pages=3)
            with pytest.raises(ReviewIncomplete):
                await env.service.release_hold(first.id, actor="aleksandr", gate=gate)
            still = await stored(env, first.id)
            await env.service.record_review_page(first.id, history_len=1, page=2, total_pages=3)
            released = await env.service.release_hold(first.id, actor="aleksandr", gate=gate)
            return still, released, await stored(env, first.id), await env.transitions_of(first.id)

    still, released, after, rows = run(go())
    assert C.coord_get(still).get("hold") == "quarantine" and "reviewed" not in C.coord_get(still)  # nothing moved
    assert released.status.state == S.TASK_STATE_SUBMITTED
    assert C.coord_get(after).get("reviewed") == 1 and "reviewView" not in C.coord_get(after)
    assert [(f, t) for f, t, _ in rows] == [(None, "QUARANTINED"), ("QUARANTINED", "TASK_STATE_SUBMITTED")]  # the hold, one release, none for the refusals or the views


def test_a_damaged_view_record_fails_closed(config):
    async def go():
        async with service_env(config) as env:
            first = await held_task(env, remote("p", (CARD_A,)))
            gate = ReleaseGate(history_len=1, total_pages=2)
            for bad in (
                {"historyLen": 1, "totalPages": 2, "pages": [1, 2, 7]},  # a page outside 1..K
                {"historyLen": 1, "totalPages": 2, "pages": [1, "2"]},
                {"historyLen": 1, "totalPages": 2, "pages": [1, 1.5]},
                {"historyLen": 1, "totalPages": 2, "pages": "all"},
                {"historyLen": 1, "totalPages": 2, "pages": [1, True]},
                {"historyLen": 1, "totalPages": 3, "pages": [1, 2, 3]},  # K disagrees
                {"historyLen": 2, "totalPages": 2, "pages": [1, 2]},  # another history length
                {"historyLen": 1, "totalPages": 2},  # no pages
                "complete",
                None,
            ):
                await env.store.transition(
                    first.id, allowed_from={S.TASK_STATE_INPUT_REQUIRED}, stamp=False,
                    mutate=lambda t, bad=bad: C.coord_set(t, reviewView=bad),
                )
                with pytest.raises(ReviewIncomplete):
                    await env.service.release_hold(first.id, actor="aleksandr", gate=gate)
            return await stored(env, first.id)

    assert C.coord_get(run(go())).get("hold") == "quarantine"


def test_a_gate_for_another_history_length_is_stale(config):
    async def go():
        async with service_env(config) as env:
            first = await held_task(env, remote("p", (CARD_A,)))
            with pytest.raises(ReviewStale):
                await env.service.release_hold(first.id, actor="aleksandr", gate=ReleaseGate(history_len=2, total_pages=1))
            return await stored(env, first.id)

    assert C.coord_get(run(go())).get("hold") == "quarantine"


def test_a_single_page_gate_needs_no_view(config):
    async def go():
        async with service_env(config) as env:
            await env.add_session(H_A1)
            first = await env.service.send_message(remote("p", (CARD_A,)), CARD_A, msg("small"), metadata=to_meta(H_A1))
            return await env.service.release_hold(first.id, actor="aleksandr", gate=ReleaseGate(history_len=1, total_pages=1))

    assert run(go()).status.state == S.TASK_STATE_SUBMITTED


def test_a_re_held_follow_up_wipes_the_views_and_an_old_view_cannot_count_for_the_new_hold(config):
    async def go():
        async with service_env(config) as env:
            peer, me = remote("p", (CARD_A,)), local(CARD_A, H_A1)
            first = await held_task(env, peer)
            for page in (1, 2):
                await env.service.record_review_page(first.id, history_len=1, page=page, total_pages=2)
            await env.service.release_hold(first.id, actor="aleksandr", gate=ReleaseGate(history_len=1, total_pages=2))
            await env.service.respond(me, first.id, "working")
            await env.service.send_message(peer, CARD_A, with_task(big_message(), first.id))  # RE-HELD: two messages now
            reheld = await stored(env, first.id)
            with pytest.raises(ReviewStale):  # a replay of a page view from the earlier hold
                await env.service.record_review_page(first.id, history_len=1, page=1, total_pages=2)
            with pytest.raises(ReviewStale):  # a gate computed for the earlier hold
                await env.service.release_hold(first.id, actor="aleksandr", gate=ReleaseGate(history_len=1, total_pages=2))
            with pytest.raises(ReviewIncomplete):  # the right gate, but nothing viewed yet
                await env.service.release_hold(first.id, actor="aleksandr", gate=ReleaseGate(history_len=2, total_pages=2))
            return reheld

    reheld = run(go())
    assert "reviewView" not in C.coord_get(reheld) and len(reheld.history) == 2


def test_a_view_recorded_before_a_re_hold_is_wiped_even_if_it_was_complete(config):
    async def go():
        async with service_env(config) as env:
            peer, me = remote("p", (CARD_A,)), local(CARD_A, H_A1)
            first = await held_task(env, peer)
            await env.service.record_review_page(first.id, history_len=1, page=1, total_pages=1)
            await release_for_test(env.service, first.id, "aleksandr")
            await env.service.respond(me, first.id, "working")
            await env.service.send_message(peer, CARD_A, with_task(msg("again"), first.id))
            return await stored(env, first.id)

    assert "reviewView" not in C.coord_get(run(go()))


def test_the_view_record_never_reaches_a_caller(config):
    async def go():
        async with service_env(config) as env:
            peer = remote("p", (CARD_A,))
            first = await held_task(env, peer)
            await env.service.record_review_page(first.id, history_len=1, page=1, total_pages=2)
            seen = await env.service.get_task(peer, first.id)  # the sender reads its own held task
            held = await env.service.held_tasks()
            return seen, held

    seen, held = run(go())
    assert "reviewView" not in C.coord_get(seen) and "reviewed" not in C.coord_get(seen)
    assert all("reviewView" not in C.coord_get(t) for t in held)
    assert "reviewView" not in json_format.MessageToJson(seen)


def test_concurrent_views_of_different_pages_are_all_recorded(config):
    async def go():
        async with service_env(config) as env:
            first = await held_task(env, remote("p", (CARD_A,)))
            await asyncio.gather(
                *(env.service.record_review_page(first.id, history_len=1, page=n, total_pages=6) for n in range(1, 7))
            )
            return await stored(env, first.id)

    assert view_of(run(go())) == {"historyLen": 1, "totalPages": 6, "pages": [1, 2, 3, 4, 5, 6]}


def test_a_view_racing_a_follow_up_never_lands_on_the_new_hold(config):
    """The follow-up and the stale view race for the same task. Whichever wins, the new hold never carries a view
    recorded for the old one: either the view is refused, or the follow-up wipes it."""

    async def go():
        async with service_env(config) as env:
            peer, me = remote("p", (CARD_A,)), local(CARD_A, H_A1)
            first = await held_task(env, peer)
            await release_for_test(env.service, first.id, "aleksandr")
            await env.service.respond(me, first.id, "working")
            results = await asyncio.gather(
                env.service.send_message(peer, CARD_A, with_task(msg("again"), first.id)),
                env.service.record_review_page(first.id, history_len=1, page=1, total_pages=2),
                return_exceptions=True,
            )
            return results, await stored(env, first.id)

    results, task = run(go())
    assert not isinstance(results[0], Exception)  # the follow-up is held
    assert len(task.history) == 2 and C.coord_get(task).get("hold") == "quarantine"
    assert view_of(task) == {}  # the view of the released task did not survive, whichever order they ran in


def test_a_release_racing_a_view_of_the_last_page_is_all_or_nothing(config):
    async def go():
        async with service_env(config) as env:
            first = await held_task(env, remote("p", (CARD_A,)))
            await env.service.record_review_page(first.id, history_len=1, page=1, total_pages=2)
            gate = ReleaseGate(history_len=1, total_pages=2)
            results = await asyncio.gather(
                env.service.record_review_page(first.id, history_len=1, page=2, total_pages=2),
                env.service.release_hold(first.id, actor="aleksandr", gate=gate),
                return_exceptions=True,
            )
            return results, await stored(env, first.id)

    results, task = run(go())
    released = not isinstance(results[1], Exception)
    if released:  # the view came first: complete, then released
        assert C.coord_get(task).get("reviewed") == 1
    else:  # the release came first: it was refused, and the late view is on a still-held task
        assert isinstance(results[1], ReviewIncomplete) and C.coord_get(task).get("hold") == "quarantine"


def test_a_release_alone_wipes_the_view_record(config):
    """Isolated from the re-hold wipe (a mutant that drops this one, and keeps the other, must fail here)."""

    async def go():
        async with service_env(config) as env:
            first = await held_task(env, remote("p", (CARD_A,)))
            await env.service.record_review_page(first.id, history_len=1, page=1, total_pages=2)
            assert view_of(await stored(env, first.id))  # recorded while held
            await env.service.record_review_page(first.id, history_len=1, page=2, total_pages=2)
            await env.service.release_hold(first.id, actor="aleksandr", gate=ReleaseGate(history_len=1, total_pages=2))
            return await stored(env, first.id)

    released = run(go())
    assert released.status.state == S.TASK_STATE_SUBMITTED and "reviewView" not in C.coord_get(released)


def test_a_re_hold_alone_wipes_a_view_record_that_somehow_survived_the_release(config):
    """Isolated from the release wipe: plant a record on the released task, as damage or an older build would leave
    one, and the follow-up that holds the task again must still remove it."""

    async def go():
        async with service_env(config) as env:
            peer, me = remote("p", (CARD_A,)), local(CARD_A, H_A1)
            first = await held_task(env, peer)
            await release_for_test(env.service, first.id, "aleksandr")
            await env.service.respond(me, first.id, "working")
            planted = {"historyLen": 2, "totalPages": 2, "pages": [1, 2]}  # what a complete view of the NEXT hold would be
            await env.store.transition(
                first.id,
                allowed_from={S.TASK_STATE_WORKING},
                mutate=lambda t: C.coord_set(t, reviewView=planted),
                stamp=False,
            )
            assert C.coord_get(await stored(env, first.id)).get("reviewView") == planted
            await env.service.send_message(peer, CARD_A, with_task(big_message(), first.id))  # RE-HELD
            return await stored(env, first.id)

    reheld = run(go())
    assert "reviewView" not in C.coord_get(reheld) and len(reheld.history) == 2


def test_a_deny_wipes_the_view_record(config):
    async def go():
        async with service_env(config) as env:
            first = await held_task(env, remote("p", (CARD_A,)))
            await env.service.record_review_page(first.id, history_len=1, page=1, total_pages=2)
            await env.service.deny_hold(first.id, actor="aleksandr")
            return await stored(env, first.id)

    denied = run(go())
    assert denied.status.state == S.TASK_STATE_REJECTED and "reviewView" not in C.coord_get(denied)


def test_release_hold_has_no_ungated_form(config):
    """The gate is a required keyword: a caller that leaves it out is a TypeError, never a release with no check."""

    async def go():
        async with service_env(config) as env:
            first = await held_task(env, remote("p", (CARD_A,)))
            with pytest.raises(TypeError):
                await env.service.release_hold(first.id, actor="aleksandr")
            return await stored(env, first.id)

    assert C.coord_get(run(go())).get("hold") == "quarantine"
