"""#144, real Postgres: `ReviewAdmin` over the real service. An oversized held task is read page by page, the
release waits for every page, a RE-HELD follow-up starts the reading again, and `deny` is never in the way."""

from __future__ import annotations

import asyncio
from datetime import UTC

import pytest
from a2a.types import a2a_pb2 as pb
from conftest import run
from google.protobuf import json_format
from release_helpers import release_for_test
from service_helpers import CARD_A, H_A1, local, msg, remote, service_env, to_meta
from tdefaults import D

from coordination.admin.protocol import AdminError
from coordination.admin.review import ReviewAdmin
from coordination.mcp.frame import render_text
from coordination.service import coord as C

S = pb.TaskState
ACTOR = "admin:uid1000"


def message_of_data(*values: dict, message_id: str | None = None) -> pb.Message:
    message = msg("x", message_id=message_id)
    message.ClearField("parts")
    for value in values:
        json_format.ParseDict(value, message.parts.add(media_type="application/json").data)
    return message


def big(message_id: str | None = None) -> pb.Message:
    return message_of_data(*({"i": i, "blob": "z" * (31 * 1024)} for i in range(8)), message_id=message_id)


def with_task(message: pb.Message, task_id: str) -> pb.Message:
    message.task_id = task_id
    return message


async def show(review: ReviewAdmin, task_id: str, **args) -> dict:
    return await review.show({"task_id": task_id, **args})


async def release(review: ReviewAdmin, task_id: str) -> dict:
    return await review.release({"task_id": task_id, "phrase": f"release {task_id[-6:]}"}, ACTOR)


async def deny(review: ReviewAdmin, task_id: str) -> dict:
    return await review.deny({"task_id": task_id, "phrase": f"deny {task_id[-6:]}"}, ACTOR)


def test_an_oversized_hold_is_read_page_by_page_and_released_only_after_the_last(config):
    async def go():
        async with service_env(config) as env:
            await env.add_session(H_A1)
            review = ReviewAdmin(env.service, env.store)
            task = await env.service.send_message(remote("p", (CARD_A,)), CARD_A, big(), metadata=to_meta(H_A1))
            before = (await env.store.get(task.id)).task.status.timestamp
            env.clock.advance(hours=1)
            total = (await show(review, task.id))["total_pages"]  # page 1
            refusals = []
            for n in range(total, 2, -1):  # the last page first, page 2 not yet
                shown = await show(review, task.id, page=n)
                with pytest.raises(AdminError) as e:
                    await release(review, task.id)
                refusals.append((e.value.code, shown["pages_viewed"]))
            await show(review, task.id, page=2)  # now every page was shown
            held_at = (await show(review, task.id, peek=True))["held_at"]
            released = await release(review, task.id)
            after = await env.service.get_task(local(CARD_A, H_A1), task.id)
            return total, refusals, before, held_at, released, after

    total, refusals, before, held_at, released, after = run(go())
    assert total >= 3
    assert [c for c, _ in refusals] == ["review_incomplete"] * (total - 2)
    assert refusals[-1][1] == [1] + list(range(3, total + 1))
    assert held_at == before.ToDatetime(tzinfo=UTC).isoformat()  # looking at pages did not move `held_at`
    assert released["released"] is True and after.status.state == S.TASK_STATE_SUBMITTED
    assert "reviewView" not in C.coord_get(after)


def test_reading_only_the_last_page_never_releases(config):
    async def go():
        async with service_env(config) as env:
            await env.add_session(H_A1)
            review = ReviewAdmin(env.service, env.store)
            task = await env.service.send_message(remote("p", (CARD_A,)), CARD_A, big(), metadata=to_meta(H_A1))
            total = (await show(review, task.id, peek=True))["total_pages"]
            await show(review, task.id, page=total)
            with pytest.raises(AdminError) as e:
                await release(review, task.id)
            return e.value.code, (await env.store.get(task.id)).task

    code, task = run(go())
    assert code == "review_incomplete" and C.coord_get(task).get("hold") == "quarantine"


def test_a_re_held_follow_up_starts_the_reading_again(config):
    async def go():
        async with service_env(config) as env:
            await env.add_session(H_A1)
            peer, me = remote("p", (CARD_A,)), local(CARD_A, H_A1)
            review = ReviewAdmin(env.service, env.store)
            task = await env.service.send_message(peer, CARD_A, big(), metadata=to_meta(H_A1))
            total_1 = (await show(review, task.id, peek=True))["total_pages"]
            for n in range(1, total_1 + 1):
                await show(review, task.id, page=n)
            await release(review, task.id)
            await env.service.respond(me, task.id, "working")
            await env.service.send_message(peer, CARD_A, with_task(big("m-2"), task.id))  # RE-HELD
            peeked = await show(review, task.id, peek=True)
            with pytest.raises(AdminError) as e:  # the pages of the first hold are gone
                await release(review, task.id)
            for n in range(1, peeked["total_pages"] + 1):
                await show(review, task.id, page=n)
            await release(review, task.id)
            return peeked, e.value.code

    peeked, code = run(go())
    assert peeked["pages_viewed"] == [] and peeked["already_released"] == 1 and code == "review_incomplete"


def test_all_pages_of_the_context_do_not_stand_in_for_the_decision_pages(config):
    async def go():
        async with service_env(config) as env:
            await env.add_session(H_A1)
            peer, me = remote("p", (CARD_A,)), local(CARD_A, H_A1)
            review = ReviewAdmin(env.service, env.store)
            task = await env.service.send_message(peer, CARD_A, big(), metadata=to_meta(H_A1))
            await release_for_test(env.service, task.id, ACTOR)  # the first hold, released directly
            await env.service.respond(me, task.id, "working")
            await env.service.send_message(peer, CARD_A, with_task(big("m-2"), task.id))
            every = await show(review, task.id, all=True)
            for n in range(1, every["total_pages"] + 1):
                await show(review, task.id, all=True, page=n)
            with pytest.raises(AdminError) as e:
                await release(review, task.id)
            return e.value.code

    assert run(go()) == "review_incomplete"


def test_a_part_no_page_can_hold_cannot_be_released_but_can_be_denied(config):
    async def go():
        async with service_env(config) as env:
            await env.add_session(H_A1)
            review = ReviewAdmin(env.service, env.store)
            hostile = message_of_data({"a": '"' * 32700})  # accepted at ingress (protobuf under 32 KiB), 64 KiB escaped
            task = await env.service.send_message(remote("p", (CARD_A,)), CARD_A, hostile, metadata=to_meta(H_A1))
            shown = await show(review, task.id)
            with pytest.raises(AdminError) as e:
                await release(review, task.id)
            denied = await deny(review, task.id)
            return shown, e.value, denied, (await env.store.get(task.id)).task

    shown, error, denied, task = run(go())
    assert shown["unviewable_parts"] == 1 and shown["frame"]["truncated"] is True
    assert error.code == "refused" and "deny" in error.message
    assert denied["denied"] is True and task.status.state == S.TASK_STATE_REJECTED


def test_deny_is_never_blocked_by_pages_not_viewed(config):
    async def go():
        async with service_env(config) as env:
            await env.add_session(H_A1)
            review = ReviewAdmin(env.service, env.store)
            task = await env.service.send_message(remote("p", (CARD_A,)), CARD_A, big(), metadata=to_meta(H_A1))
            return await deny(review, task.id)

    assert run(go())["denied"] is True


def test_every_page_the_server_serves_is_under_the_cap(config):
    async def go():
        async with service_env(config) as env:
            await env.add_session(H_A1)
            review = ReviewAdmin(env.service, env.store)
            task = await env.service.send_message(remote("p", (CARD_A,)), CARD_A, big(), metadata=to_meta(H_A1))
            total = (await show(review, task.id, peek=True))["total_pages"]
            return [await show(review, task.id, page=n) for n in range(1, total + 1)]

    for shown in run(go()):
        assert len(render_text(shown["frame"]).encode()) <= D.max_result_bytes
        assert shown["frame"]["untrusted"] is True


def test_viewing_the_pages_concurrently_records_every_one_and_the_release_then_goes_through(config):
    async def go():
        async with service_env(config) as env:
            await env.add_session(H_A1)
            review = ReviewAdmin(env.service, env.store)
            task = await env.service.send_message(remote("p", (CARD_A,)), CARD_A, big(), metadata=to_meta(H_A1))
            total = (await show(review, task.id, peek=True))["total_pages"]
            await asyncio.gather(*(show(review, task.id, page=n) for n in range(1, total + 1)))
            return total, await release(review, task.id)

    total, released = run(go())
    assert total > 1 and released["released"] is True


def test_a_release_racing_the_last_page_view_is_refused_or_complete_never_partial(config):
    async def go():
        async with service_env(config) as env:
            await env.add_session(H_A1)
            review = ReviewAdmin(env.service, env.store)
            task = await env.service.send_message(remote("p", (CARD_A,)), CARD_A, big(), metadata=to_meta(H_A1))
            total = (await show(review, task.id, peek=True))["total_pages"]
            for n in range(1, total):
                await show(review, task.id, page=n)
            results = await asyncio.gather(show(review, task.id, page=total), release(review, task.id), return_exceptions=True)
            return results, (await env.store.get(task.id)).task

    results, task = run(go())
    if isinstance(results[1], Exception):
        assert results[1].code == "review_incomplete" and C.coord_get(task).get("hold") == "quarantine"
    else:
        assert results[1]["released"] is True and task.status.state == S.TASK_STATE_SUBMITTED
