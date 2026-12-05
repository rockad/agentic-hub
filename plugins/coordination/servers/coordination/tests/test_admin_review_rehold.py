"""M1 review minors 2, 3 and 7, server side (spec 8.3): what `review list|show` tell a human about a task that
is held AGAIN. No database: `ReviewAdmin` reads held tasks through `held_tasks`, which is faked here with
hand-built tasks. The service flow that produces such tasks is `tests/test_service_remote_followup_hold.py`."""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime
from types import SimpleNamespace

import pytest

from a2a.types import a2a_pb2 as pb
from google.protobuf import json_format
from coordination.admin.protocol import AdminError
from coordination.admin.review import ReviewAdmin, _released
from coordination.mcp.frame import MAX_RESULT_BYTES, render_text
from coordination.service.types import MAX_PAGES
from coordination.service import ReleaseGate
from coordination.service import coord as C
from coordination.store.task_store import IndexRow

FIRST_AT = datetime(2026, 11, 20, 9, 0, tzinfo=UTC)
REHELD_AT = datetime(2026, 11, 28, 15, 30, tzinfo=UTC)


def make_task(texts: list[str], *, reviewed: object = "absent", held_at: datetime = FIRST_AT) -> pb.Task:
    task = pb.Task(id="0f1e2d3c-4b5a-4968-8776-655443abcdef", context_id="c1")
    task.status.state = pb.TaskState.TASK_STATE_INPUT_REQUIRED
    task.status.timestamp.FromDatetime(held_at)
    for i, text in enumerate(texts):
        m = task.history.add(message_id=f"m{i}", role=pb.Role.ROLE_USER)
        m.parts.add(text=text)
    C.coord_set(task, hold="quarantine", createdAt="2026-11-20T09:00:00Z")
    if reviewed != "absent":
        C.coord_set(task, reviewed=reviewed)
    return task


def index_row(task: pb.Task) -> IndexRow:
    return IndexRow(
        task_id=task.id, from_principal="peer:p", origin="remote", to_card="claude-code@box", to_handle=None,
        addressing="card", hold="quarantine", offer_count=0, last_offered_at=None, next_offer_at=None,
        expires_at=None, released_at=None,
    )  # fmt: skip


class FakeTasks:
    def __init__(self, task: pb.Task) -> None:
        self.task = task

    async def held_tasks(self, card_id=None, limit=200):
        return [(self.task, index_row(self.task))]

    async def get(self, task_id, viewer=None):
        return SimpleNamespace(task=self.task) if task_id == self.task.id else None


class FakeService:
    """The two calls `ReviewAdmin` makes of the service, with the real record format (the service itself is
    tested in `test_service_review_paging.py`, against a database). Every call is kept."""

    def __init__(self, task: pb.Task) -> None:
        self.task = task
        self.views: list[tuple[int, int, int]] = []
        self.released: list[ReleaseGate | None] = []

    async def record_review_page(self, task_id, *, history_len, page, total_pages):
        assert task_id == self.task.id
        self.views.append((history_len, page, total_pages))
        pages = set(C.review_view_pages(self.task, history_len, total_pages)) | {page}
        C.coord_set(self.task, reviewView={"historyLen": history_len, "totalPages": total_pages, "pages": sorted(pages)})

    async def release_hold(self, task_id, *, actor, gate=None):
        self.released.append(gate)
        C.coord_set(self.task, hold=None)
        self.task.status.state = pb.TaskState.TASK_STATE_SUBMITTED
        return self.task


def review_of(task: pb.Task) -> ReviewAdmin:
    return ReviewAdmin(FakeService(task), FakeTasks(task))  # type: ignore[arg-type]


def show(task: pb.Task, **args) -> dict:
    return asyncio.run(review_of(task).show({"task_id": task.id, **args}))


def texts(frame: dict) -> list[str]:
    return [p["text"] for t in frame["tasks"] for m in t["messages"] for p in m["parts"]]


# -- minor 2: a damaged release record shows MORE, never fewer -----------------------------------------


@pytest.mark.parametrize(
    "reviewed",
    [2, 3, 99, 2.0, -1, 0.5, 1.5, "1", "x", True, False, [1], {"n": 1}],
    ids=repr,
)
def test_a_damaged_release_record_shows_the_full_history_and_says_so(reviewed):
    """Two messages, a re-hold, so a genuine `reviewed` is 0 or 1. Anything else (the old clamp turned
    `reviewed >= len(history)` into "show zero messages") is damaged and shows both."""
    task = make_task(["first", "second"], reviewed=reviewed)
    shown = show(task)
    assert shown["reviewed_damaged"] is True, reviewed
    assert shown["already_released"] == 0 and shown["new_messages"] == 2
    assert texts(shown["frame"]) == ["first", "second"]
    assert shown["size_bytes"] == len("first") + len("second")


def test_the_old_clamp_would_have_shown_nothing():
    """The case the old docstring denied: `reviewed == len(history)` used to give zero messages."""
    shown = show(make_task(["first", "second"], reviewed=2))
    assert texts(shown["frame"]) != []


@pytest.mark.parametrize("reviewed,released", [("absent", 0), (None, 0), (0, 0), (1, 1), (1.0, 1)])
def test_a_genuine_release_record_is_not_flagged(reviewed, released):
    task = make_task(["first", "second"], reviewed=reviewed)
    assert _released(task) == (released, False)
    shown = show(task)
    assert shown["reviewed_damaged"] is False and shown["already_released"] == released
    assert texts(shown["frame"]) == ["first", "second"][released:]


# -- minor 3: list says when the CURRENT hold began and that it is a re-hold ----------------------------


def test_the_summary_carries_the_time_of_the_current_hold_and_the_new_message_count():
    first_hold = make_task(["only"])
    reheld = make_task(["first", "second", "third"], reviewed=1, held_at=REHELD_AT)
    a = asyncio.run(review_of(first_hold).list_held())["held"][0]
    b = asyncio.run(review_of(reheld).list_held())["held"][0]
    assert (a["already_released"], a["new_messages"], a["reviewed_damaged"]) == (0, 1, False)
    assert (b["already_released"], b["new_messages"], b["reviewed_damaged"]) == (1, 2, False)
    assert b["held_at"] == REHELD_AT.isoformat()  # not the first message's time
    assert b["received_at"] == "2026-11-20T09:00:00Z"  # that one stays the first message's
    assert b["size_bytes"] == len("second") + len("third")


# -- minor 7: show --all ---------------------------------------------------------------------------------


def test_show_all_returns_the_whole_history_and_the_default_only_what_is_new():
    task = make_task(["released one", "released two", "new one"], reviewed=2)
    default, everything = show(task), show(task, all=True)
    assert texts(default["frame"]) == ["new one"] and default["all"] is False
    assert texts(everything["frame"]) == ["released one", "released two", "new one"] and everything["all"] is True
    assert everything["already_released"] == 2 and everything["size_bytes"] == len("new one")  # the decision size


def data_parts_task(count: int = 8, *, blob: int = 31 * 1024, **kw) -> pb.Task:
    task = make_task([], **kw)
    message = task.history.add(message_id="m0", role=pb.Role.ROLE_USER)
    for i in range(count):
        json_format.ParseDict({"i": i, "blob": "z" * blob}, message.parts.add(media_type="application/json").data)
    return task


def test_show_splits_a_task_of_oversized_data_parts_into_pages_and_counts_their_size():
    """#144: a held task of eight data parts of almost 32 KiB each is split into pages, every part whole, none
    dropped from the frame and none summarised, and its size is not reported as 0 bytes."""
    task = data_parts_task()
    review = review_of(task)
    pages = [asyncio.run(review.show({"task_id": task.id, "page": n})) for n in (1, 2, 3, 4)]
    total = pages[0]["total_pages"]
    assert total > 1 and {p["total_pages"] for p in pages[:total]} == {total}
    first = pages[0]
    assert first["size_bytes"] > 8 * 31 * 1024 and first["page"] == 1
    seen = []
    for p in pages[:total]:
        assert len(render_text(p["frame"]).encode()) <= MAX_RESULT_BYTES
        assert "truncated" not in p["frame"] and "omitted_tasks" not in p["frame"]
        seen += [part["data"]["i"] for t in p["frame"]["tasks"] for m in t["messages"] for part in m["parts"]]
    assert seen == list(range(8))
    assert (first["unviewable_parts"], first["omitted_parts"], first["omitted_tasks"]) == (0, 0, 0)


def test_a_single_escaped_data_part_that_fits_a_page_is_shown_whole():
    """It used to be summarised at the 32 KiB part cap although it fits a page (protobuf under 32 KiB, escaped
    JSON over): a page holds it, so it is shown, and nothing is flagged."""
    task = make_task([])
    message = task.history.add(message_id="m0", role=pb.Role.ROLE_USER)
    part = message.parts.add(media_type="application/json")
    json_format.ParseDict({"a": '"' * 17000}, part.data)
    assert part.data.ByteSize() < 32 * 1024
    shown = show(task)
    assert shown["frame"]["tasks"][0]["messages"][0]["parts"][0]["data"] == {"a": '"' * 17000}
    assert "truncated" not in shown["frame"] and shown["unviewable_parts"] == 0


@pytest.mark.parametrize("bad", ["yes", 1, "true", [], {}])
def test_show_all_must_be_a_boolean(bad):
    with pytest.raises(AdminError) as e:
        show(make_task(["a", "b"], reviewed=1), all=bad)
    assert e.value.code == "invalid_args"


def test_show_all_keeps_the_display_cap():
    big = "x" * (MAX_RESULT_BYTES * 2)
    task = make_task([big, "new follow-up"], reviewed=1)
    shown = show(task, all=True)
    assert shown["frame"]["truncated"] is True
    assert len(render_text(shown["frame"]).encode()) <= MAX_RESULT_BYTES
    assert texts(shown["frame"])[1] == "new follow-up"  # the longest text is cut first, the new message survives


# -- NaN and infinity: one bad task must not break `review list` for the others --------------------------


def nan_task(value: float, task_id: str) -> pb.Task:
    task = make_task(["first", "second"])
    task.id = task_id
    task.metadata.fields["coord"].struct_value.fields["reviewed"].number_value = value  # a Struct can hold it, JSON cannot
    return task


@pytest.mark.parametrize("value", [float("nan"), float("inf"), float("-inf")], ids=["nan", "inf", "-inf"])
def test_a_non_finite_reviewed_is_damaged_and_does_not_break_the_list(value):
    good, bad = make_task(["only"]), nan_task(value, "task-with-a-bad-record")

    class Both(FakeTasks):
        async def held_tasks(self, card_id=None, limit=200):
            return [(bad, index_row(bad)), (good, index_row(good))]

    listed = asyncio.run(ReviewAdmin(None, Both(good)).list_held())["held"]  # type: ignore[arg-type]
    assert [h["task_id"] for h in listed] == ["task-with-a-bad-record", good.id]  # both listed, no exception
    assert listed[0]["reviewed_damaged"] is True and listed[0]["already_released"] == 0
    assert listed[1]["reviewed_damaged"] is False
    assert _released(bad) == (0, True)


def test_showing_a_task_whose_metadata_does_not_serialise_fails_closed():
    bad = nan_task(float("nan"), "task-with-a-bad-record")
    with pytest.raises(AdminError) as e:
        asyncio.run(review_of(bad).show({"task_id": bad.id}))
    assert e.value.code == "damaged"
    assert "cannot be shown" in str(e.value) and "deny" not in str(e.value)


@pytest.mark.parametrize("value", [float("nan"), float("inf")], ids=["nan", "inf"])
def test_int_of_a_non_finite_number_is_damaged_not_an_exception(value, monkeypatch):
    """Even if the block reader hands back such a number (it does not today), `_released` calls it damaged."""
    monkeypatch.setattr(C, "coord_get", lambda _task: {"reviewed": value})
    assert _released(make_task(["a", "b"])) == (0, True)


# -- #144: pages, recorded views and the release that waits for them --------------------------------------------


def run_show(review: ReviewAdmin, task: pb.Task, **args) -> dict:
    return asyncio.run(review.show({"task_id": task.id, **args}))


def run_release(review: ReviewAdmin, task: pb.Task) -> dict:
    return asyncio.run(review.release({"task_id": task.id, "phrase": f"release {task.id[-6:]}"}, "admin:uid1000"))


def make_paged(**kw) -> tuple[pb.Task, ReviewAdmin, FakeService]:
    task = data_parts_task(**kw)
    service = FakeService(task)
    return task, ReviewAdmin(service, FakeTasks(task)), service  # type: ignore[arg-type]


def test_an_uncut_task_is_one_page_and_showing_it_records_nothing():
    task = make_task(["small"])
    service = FakeService(task)
    shown = run_show(ReviewAdmin(service, FakeTasks(task)), task)  # type: ignore[arg-type]
    assert (shown["page"], shown["total_pages"], shown["pages_viewed"]) == (1, 1, [])
    assert "pagination" not in shown["frame"] and service.views == []


def test_each_page_shown_is_recorded_after_it_was_built_and_the_view_names_the_hold():
    task, review, service = make_paged()
    shown = run_show(review, task, page=2)
    total = shown["total_pages"]
    assert service.views == [(1, 2, total)]  # (history length, page, total pages)
    assert shown["pages_viewed"] == [2] and shown["frame"]["pagination"]["page"] == 2
    run_show(review, task, page=1)
    assert sorted(C.coord_get(task)["reviewView"]["pages"]) == [1, 2]


@pytest.mark.parametrize("page", [0, -1, 99, True, "1", 1.5, None])
def test_a_bad_or_out_of_range_page_is_refused_and_records_nothing(page):
    task, review, service = make_paged()
    with pytest.raises(AdminError) as e:
        run_show(review, task, page=page)
    assert e.value.code == "invalid_args" and service.views == []


def test_a_page_past_the_end_names_the_range():
    task, review, _ = make_paged()
    total = run_show(review, task)["total_pages"]
    with pytest.raises(AdminError) as e:
        run_show(review, task, page=total + 1)
    assert f"1..{total}" in e.value.message


def test_peek_says_where_the_reviewer_is_and_records_nothing_and_carries_no_body():
    task, review, service = make_paged()
    peeked = run_show(review, task, peek=True)
    assert "frame" not in peeked and service.views == []
    assert peeked["total_pages"] > 1 and peeked["pages_viewed"] == []
    run_show(review, task, page=1)
    assert run_show(review, task, peek=True)["pages_viewed"] == [1] and len(service.views) == 1


def test_show_all_is_context_and_never_counts_as_a_view_of_the_decision():
    task, review, service = make_paged()
    shown = run_show(review, task, all=True, page=1)
    assert service.views == [] and shown["pages_viewed"] == [] and shown["all"] is True
    assert shown["review_pages"] == run_show(review, task, peek=True)["total_pages"]


@pytest.mark.parametrize("bad", ["yes", 1, [], {}])
def test_peek_must_be_a_boolean(bad):
    task, review, _ = make_paged()
    with pytest.raises(AdminError) as e:
        run_show(review, task, peek=bad)
    assert e.value.code == "invalid_args"


def test_release_is_refused_until_every_page_was_viewed_and_names_how_many():
    task, review, service = make_paged()
    total = run_show(review, task, peek=True)["total_pages"]
    run_show(review, task, page=total)  # page N only
    with pytest.raises(AdminError) as e:
        run_release(review, task)
    assert e.value.code == "review_incomplete" and f"1 of {total} pages" in e.value.message and service.released == []
    for n in range(1, total):
        run_show(review, task, page=n)
    assert run_release(review, task)["released"] is True
    assert service.released == [ReleaseGate(history_len=1, total_pages=total)]  # the gate the service checks again


def test_release_of_a_one_page_task_needs_no_view():
    task = make_task(["small"])
    service = FakeService(task)
    review = ReviewAdmin(service, FakeTasks(task))  # type: ignore[arg-type]
    assert run_release(review, task)["released"] is True
    assert service.released == [ReleaseGate(history_len=1, total_pages=1)]


def test_a_view_recorded_for_another_history_length_does_not_count():
    task, review, service = make_paged()
    total = run_show(review, task, peek=True)["total_pages"]
    C.coord_set(task, reviewView={"historyLen": 5, "totalPages": total, "pages": list(range(1, total + 1))})
    with pytest.raises(AdminError) as e:
        run_release(review, task)
    assert e.value.code == "review_incomplete" and service.released == []


def test_a_part_that_cannot_be_shown_whole_refuses_the_release_and_a_page_view_does_not_change_that():
    """A JSON value is not cut: one bigger than a page is summarised and the task can only be denied."""
    task = make_task([])
    message = task.history.add(message_id="m0", role=pb.Role.ROLE_USER)
    part = message.parts.add(media_type="application/json")
    json_format.ParseDict({"a": '"' * 40000}, part.data)  # 80 KiB escaped: no page holds it
    service = FakeService(task)
    review = ReviewAdmin(service, FakeTasks(task))  # type: ignore[arg-type]
    shown = run_show(review, task)
    assert shown["unviewable_parts"] == 1 and shown["frame"]["truncated"] is True
    part_out = shown["frame"]["tasks"][0]["messages"][0]["parts"][0]
    assert part_out["omitted"] is True and part_out["truncated"] is True and "data" not in part_out
    with pytest.raises(AdminError) as e:
        run_release(review, task)
    assert e.value.code == "refused" and "deny" in e.value.message and service.released == []


def test_a_body_beyond_the_page_bound_refuses_the_release():
    task = make_task([])
    message = task.history.add(message_id="m0", role=pb.Role.ROLE_USER)
    for _ in range(8):
        message.parts.add(text="y" * 32768)
    for n in range(1, 8):  # many messages of 32 KiB of quotes (64 KiB escaped each) pass the 16 page bound
        m = task.history.add(message_id=f"m{n}", role=pb.Role.ROLE_USER)
        for _ in range(8):
            m.parts.add(text='"' * 32768)
    service = FakeService(task)
    review = ReviewAdmin(service, FakeTasks(task))  # type: ignore[arg-type]
    shown = run_show(review, task)
    assert shown["total_pages"] == MAX_PAGES and shown["omitted_parts"] > 0
    assert shown["frame"]["truncated"] is True and shown["frame"]["omitted_parts"] == shown["omitted_parts"]
    with pytest.raises(AdminError) as e:
        run_release(review, task)
    assert e.value.code == "refused" and service.released == []


def test_release_of_a_task_that_is_not_held_goes_to_the_service_with_a_gate_that_cannot_match_a_re_hold():
    task = make_task(["small"])
    C.coord_set(task, hold=None)
    task.status.state = pb.TaskState.TASK_STATE_SUBMITTED
    service = FakeService(task)
    run_release(ReviewAdmin(service, FakeTasks(task)), task)  # type: ignore[arg-type]  # the service is the one that refuses
    assert service.released == [ReleaseGate(history_len=1, total_pages=1)]


def test_the_wrong_phrase_is_still_checked_first_and_reads_nothing():
    task, review, service = make_paged()
    with pytest.raises(AdminError) as e:
        asyncio.run(review.release({"task_id": task.id, "phrase": "release 000000"}, "admin:uid1000"))
    assert e.value.code == "phrase_mismatch" and service.released == []
