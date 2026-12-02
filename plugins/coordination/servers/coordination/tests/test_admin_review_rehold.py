"""M1 review minors 2, 3 and 7, server side (spec 8.3): what `review list|show` tell a human about a task that
is held AGAIN. No database: `ReviewAdmin` reads held tasks through `held_tasks`, which is faked here with
hand-built tasks. The service flow that produces such tasks is `tests/test_service_remote_followup_hold.py`."""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime

import pytest

from a2a.types import a2a_pb2 as pb
from google.protobuf import json_format
from coordination.admin.protocol import AdminError
from coordination.admin.review import ReviewAdmin, _released
from coordination.mcp.frame import MAX_RESULT_BYTES, render_text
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


def review_of(task: pb.Task) -> ReviewAdmin:
    return ReviewAdmin(None, FakeTasks(task))  # type: ignore[arg-type]  # show and list never touch the service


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


def test_show_keeps_a_task_of_oversized_data_parts_and_counts_their_size():
    """#144: a held task of eight data parts of almost 32 KiB each is shown (its largest parts summarised),
    not dropped from the frame, and its size is not reported as 0 bytes."""
    task = make_task([])
    message = task.history.add(message_id="m0", role=pb.Role.ROLE_USER)
    for i in range(8):
        json_format.ParseDict({"i": i, "blob": "z" * (31 * 1024)}, message.parts.add(media_type="application/json").data)
    shown = show(task)
    frame = shown["frame"]
    assert len(render_text(frame).encode()) <= MAX_RESULT_BYTES
    assert len(frame["tasks"]) == 1 and "omitted_tasks" not in frame
    assert any(p.get("omitted") for p in frame["tasks"][0]["messages"][0]["parts"])
    assert shown["size_bytes"] > 8 * 31 * 1024


def test_show_flags_frame_truncated_for_single_escaped_data_part():
    """#144 / MAJOR #1: a single data part <32 KiB protobuf whose escaped JSON exceeds 32 KiB is
    summarised by `part_to_dict` and must propagate `truncated: true` to the top-level frame."""
    task = make_task([])
    message = task.history.add(message_id="m0", role=pb.Role.ROLE_USER)
    part = message.parts.add(media_type="application/json")
    json_format.ParseDict({"a": '"' * 17000}, part.data)
    assert part.data.ByteSize() < 32 * 1024
    shown = show(task)
    frame = shown["frame"]
    assert frame["truncated"] is True
    assert frame["tasks"][0]["messages"][0]["parts"][0]["truncated"] is True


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
