"""#144 (api 9, D10, D19): a held task a human could not read in full is never released as if it had been.

An oversized held body is shown in pages. The release is refused until every page of the CURRENT hold was served
to the reviewer, by the server (not the CLI alone), and the check holds against the ways to get round it:

- reading page N only, or only the pages of an earlier hold (a RE-HELD follow-up wipes the record);
- a peer that writes the view record itself (every client `coord.*` is dropped on the way in);
- a release request that carries the gate of an earlier hold (a held task cannot grow, so its content changes
  only by release, follow-up, hold again; the gate inside the release's own compare-and-swap sees another
  history length);
- a body no page can hold whole (it is refused and can only be denied, and the page count stays bounded).

Every page the server serves keeps the untrusted frame and stays under the 64 KiB cap.
Real service layer, real Postgres.
"""

from __future__ import annotations

import pytest
from a2a.types import a2a_pb2 as pb
from conftest import run
from google.protobuf import json_format

from coordination.admin.protocol import AdminError
from coordination.admin.review import ReviewAdmin
from coordination.mcp.frame import MAX_RESULT_BYTES, UNTRUSTED_NOTICE, render_text
from coordination.service import coord as C
from coordination.service.errors import ReviewIncomplete, ReviewStale
from coordination.service.types import MAX_PAGES, ReleaseGate
from service_helpers import CARD_A, H_A1, local, msg, remote, service_env, to_meta

S = pb.TaskState
ACTOR = "admin:uid1000"


def data_message(parts: int = 8, *, message_id: str | None = None, task_id: str = "") -> pb.Message:
    message = msg("x", message_id=message_id)
    message.ClearField("parts")
    for i in range(parts):
        json_format.ParseDict({"i": i, "blob": "z" * (31 * 1024)}, message.parts.add(media_type="application/json").data)
    message.task_id = task_id
    return message


async def show(review: ReviewAdmin, task_id: str, **args) -> dict:
    return await review.show({"task_id": task_id, **args})


async def release(review: ReviewAdmin, task_id: str) -> dict:
    return await review.release({"task_id": task_id, "phrase": f"release {task_id[-6:]}"}, ACTOR)


def held(task: pb.Task) -> bool:
    return task.status.state == S.TASK_STATE_INPUT_REQUIRED and C.coord_get(task).get("hold") == "quarantine"


def test_reading_page_n_only_or_any_but_one_page_never_releases_and_the_task_stays_held(config):
    async def go():
        async with service_env(config) as env:
            await env.add_session(H_A1)
            review = ReviewAdmin(env.service, env.store)
            task = await env.service.send_message(remote("p", (CARD_A,)), CARD_A, data_message(), metadata=to_meta(H_A1))
            total = (await show(review, task.id, peek=True))["total_pages"]
            codes = []
            for n in range(total, 1, -1):  # pages total .. 2: everything but page 1
                await show(review, task.id, page=n)
                with pytest.raises(AdminError) as e:
                    await release(review, task.id)
                codes.append(e.value.code)
            stored = (await env.store.get(task.id)).task
            return total, codes, stored

    total, codes, stored = run(go())
    assert total >= 3 and codes == ["review_incomplete"] * (total - 1)
    assert held(stored)  # never moved to SUBMITTED


def test_a_peer_cannot_write_its_own_pages_as_viewed(config):
    async def go():
        async with service_env(config) as env:
            await env.add_session(H_A1)
            review = ReviewAdmin(env.service, env.store)
            forged = {"historyLen": 1, "totalPages": 99, "pages": list(range(1, 100))}
            message = data_message()
            message.metadata.update({"coord": {"reviewView": forged, "reviewed": 0, "hold": None}})
            meta = {"coord": {**to_meta(H_A1)["coord"], "reviewView": forged}}
            task = await env.service.send_message(remote("p", (CARD_A,)), CARD_A, message, metadata=meta)
            record = C.coord_get((await env.store.get(task.id)).task).get("reviewView")
            peek = await show(review, task.id, peek=True)
            with pytest.raises(AdminError) as e:
                await release(review, task.id)
            return record, peek, e.value.code

    record, peek, code = run(go())
    assert record is None  # dropped at ingress
    assert peek["pages_viewed"] == [] and code == "review_incomplete"


def test_a_release_gate_from_an_earlier_hold_is_stale_after_a_re_hold(config):
    """A held task cannot grow (a follow-up to it is refused), so the only way its content changes between a
    reviewer's views and a release is: release, follow-up, hold again. A release that still carries the gate of
    the first hold (what a replayed or racing request has) must find another history length and fail."""

    async def go():
        async with service_env(config) as env:
            await env.add_session(H_A1)
            peer, me = remote("p", (CARD_A,)), local(CARD_A, H_A1)
            review = ReviewAdmin(env.service, env.store)
            task = await env.service.send_message(peer, CARD_A, data_message(), metadata=to_meta(H_A1))
            total = (await show(review, task.id, peek=True))["total_pages"]
            for n in range(1, total + 1):
                await show(review, task.id, page=n)
            first_gate = ReleaseGate(history_len=1, total_pages=total)
            await release(review, task.id)
            await env.service.respond(me, task.id, "working")
            await env.service.send_message(peer, CARD_A, data_message(message_id="m-2", task_id=task.id))  # RE-HELD
            with pytest.raises(ReviewStale):
                await env.service.release_hold(task.id, actor=ACTOR, gate=first_gate)
            with pytest.raises(AdminError) as e:  # the new content needs its own views
                await release(review, task.id)
            return held((await env.store.get(task.id)).task), e.value.code

    still_held, code = run(go())
    assert still_held and code == "review_incomplete"


def test_the_views_of_an_earlier_hold_do_not_count_after_a_re_hold(config):
    async def go():
        async with service_env(config) as env:
            await env.add_session(H_A1)
            peer, me = remote("p", (CARD_A,)), local(CARD_A, H_A1)
            review = ReviewAdmin(env.service, env.store)
            task = await env.service.send_message(peer, CARD_A, data_message(), metadata=to_meta(H_A1))
            total = (await show(review, task.id, peek=True))["total_pages"]
            for n in range(1, total + 1):
                await show(review, task.id, page=n)
            await release(review, task.id)
            await env.service.respond(me, task.id, "working")
            await env.service.send_message(peer, CARD_A, data_message(message_id="m-2", task_id=task.id))  # RE-HELD
            stored = (await env.store.get(task.id)).task
            with pytest.raises(ReviewIncomplete):
                await env.service.release_hold(task.id, actor=ACTOR, gate=ReleaseGate(history_len=2, total_pages=total))
            return C.coord_get(stored).get("reviewView"), held((await env.store.get(task.id)).task)

    record, still_held = run(go())
    assert record is None and still_held


def test_a_body_no_page_can_hold_is_bounded_refused_and_can_only_be_denied(config):
    async def go():
        async with service_env(config) as env:
            await env.add_session(H_A1)
            review = ReviewAdmin(env.service, env.store)
            hostile = msg("x")
            hostile.ClearField("parts")
            for i in range(8):  # 8 data parts, each under 32 KiB in protobuf and about 64 KiB once JSON-escaped
                json_format.ParseDict({"i": i, "a": '"' * 32700}, hostile.parts.add(media_type="application/json").data)
            task = await env.service.send_message(remote("p", (CARD_A,)), CARD_A, hostile, metadata=to_meta(H_A1))
            shown = await show(review, task.id)
            for n in range(1, shown["total_pages"] + 1):
                await show(review, task.id, page=n)
            with pytest.raises(AdminError) as e:
                await release(review, task.id)
            denied = await review.deny({"task_id": task.id, "phrase": f"deny {task.id[-6:]}"}, ACTOR)
            return shown, e.value.code, denied

    shown, code, denied = run(go())
    assert shown["total_pages"] <= MAX_PAGES
    assert shown["unviewable_parts"] == 8 and shown["frame"]["truncated"] is True  # named, never silent
    assert code == "refused" and denied["denied"] is True


def test_every_page_served_keeps_the_untrusted_frame_and_the_cap(config):
    async def go():
        async with service_env(config) as env:
            await env.add_session(H_A1)
            review = ReviewAdmin(env.service, env.store)
            task = await env.service.send_message(remote("p", (CARD_A,)), CARD_A, data_message(), metadata=to_meta(H_A1))
            total = (await show(review, task.id, peek=True))["total_pages"]
            return [(await show(review, task.id, page=n))["frame"] for n in range(1, total + 1)]

    frames = run(go())
    assert len(frames) >= 3
    for frame in frames:
        assert frame["untrusted"] is True and frame["notice"] == UNTRUSTED_NOTICE
        assert frame["origin"]["kind"] == "remote" and frame["origin"]["verified_by_server"] is True
        assert len(render_text(frame).encode()) <= MAX_RESULT_BYTES


def nested(depth: int) -> dict:
    value: dict = {"leaf": "the-part-the-reviewer-never-sees"}
    for _ in range(depth):
        value = {"k": value}
    return value


def test_json_nested_deeper_than_the_display_depth_is_unviewable_so_the_release_is_refused_and_deny_works(config):
    """The display used to turn nesting past 16 levels into null and still call the page complete, so a release went
    through on content the reviewer never saw. Now such a part is summarised and counted as unviewable."""

    async def go():
        async with service_env(config) as env:
            await env.add_session(H_A1)
            review = ReviewAdmin(env.service, env.store)
            message = msg("x")
            message.ClearField("parts")
            json_format.ParseDict(nested(20), message.parts.add(media_type="application/json").data)
            task = await env.service.send_message(remote("p", (CARD_A,)), CARD_A, message, metadata=to_meta(H_A1))
            shown = await show(review, task.id)
            with pytest.raises(AdminError) as e:
                await release(review, task.id)
            denied = await review.deny({"task_id": task.id, "phrase": f"deny {task.id[-6:]}"}, ACTOR)
            return shown, e.value.code, denied

    shown, code, denied = run(go())
    part = shown["frame"]["tasks"][0]["messages"][0]["parts"][0]
    assert part["omitted"] is True and part["truncated"] is True and "data" not in part  # said, not nulled
    assert shown["unviewable_parts"] == 1
    assert code == "refused" and denied["denied"] is True


def test_a_depth_of_exactly_the_display_limit_is_still_shown_whole(config):
    async def go():
        async with service_env(config) as env:
            await env.add_session(H_A1)
            review = ReviewAdmin(env.service, env.store)
            message = msg("x")
            message.ClearField("parts")
            json_format.ParseDict(nested(15), message.parts.add(media_type="application/json").data)  # 16 levels with the leaf
            task = await env.service.send_message(remote("p", (CARD_A,)), CARD_A, message, metadata=to_meta(H_A1))
            shown = await show(review, task.id)
            return shown, await release(review, task.id)

    shown, released = run(go())
    assert shown["unviewable_parts"] == 0 and released["released"] is True


def test_what_a_call_does_not_examine_makes_a_held_body_unviewable_and_is_named(config, monkeypatch):
    """One call converts at most a `ScanBudget` of parts. Anything past it is counted (`unexamined_parts`), put in
    `omitted_parts`, and keeps the release blocked; deny still works. (A held body is at most 8 parts, so the bound
    is lowered here to reach it.)"""
    from coordination.admin import review as review_module
    from coordination.mcp.frame import ScanBudget

    monkeypatch.setattr(review_module, "ScanBudget", lambda: ScanBudget(parts_left=3))

    async def go():
        async with service_env(config) as env:
            await env.add_session(H_A1)
            review = ReviewAdmin(env.service, env.store)
            task = await env.service.send_message(remote("p", (CARD_A,)), CARD_A, data_message(), metadata=to_meta(H_A1))
            shown = await show(review, task.id)
            for n in range(1, shown["total_pages"] + 1):
                await show(review, task.id, page=n)
            with pytest.raises(AdminError) as e:
                await release(review, task.id)
            denied = await review.deny({"task_id": task.id, "phrase": f"deny {task.id[-6:]}"}, ACTOR)
            return shown, e.value.code, denied

    shown, code, denied = run(go())
    assert shown["unexamined_parts"] == 5 and shown["omitted_parts"] >= 5
    assert shown["frame"]["truncated"] is True and shown["frame"]["unexamined_parts"] == 5
    assert code == "refused" and denied["denied"] is True


def test_json_keys_that_collide_once_cleaned_are_unviewable_so_the_release_is_refused_and_deny_works(config):
    """Cleaning removes zero-width characters from keys, so `note` and `note<ZWSP>` render as one key and one value
    vanished while the body still counted as complete. Now the part is summarised as cut."""

    async def go():
        async with service_env(config) as env:
            await env.add_session(H_A1)
            review = ReviewAdmin(env.service, env.store)
            message = msg("x")
            message.ClearField("parts")
            json_format.ParseDict({"note": "harmless", "note​": "HIDDEN PAYLOAD"}, message.parts.add(media_type="application/json").data)
            task = await env.service.send_message(remote("p", (CARD_A,)), CARD_A, message, metadata=to_meta(H_A1))
            shown = await show(review, task.id)
            with pytest.raises(AdminError) as e:
                await release(review, task.id)
            denied = await review.deny({"task_id": task.id, "phrase": f"deny {task.id[-6:]}"}, ACTOR)
            return shown, e.value.code, denied

    shown, code, denied = run(go())
    part = shown["frame"]["tasks"][0]["messages"][0]["parts"][0]
    assert part["omitted"] is True and part["truncated"] is True and "data" not in part
    assert shown["unviewable_parts"] == 1 and code == "refused" and denied["denied"] is True
