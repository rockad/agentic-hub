"""#144: the slicer that splits an oversized result into pages under the 64 KiB cap (`build_paged_frame`).

No database. Every page is measured on exactly the text a caller receives (`render_text`, UTF-8 bytes), the
pieces of a page add up to what the peer sent (nothing is dropped inside the page bound), an uncut frame keeps
today's exact shape, and the page count has an upper bound a hostile body cannot move.
"""

from __future__ import annotations

import time

import pytest
from a2a.types import a2a_pb2 as pb
from google.protobuf import json_format

from coordination.mcp import frame as F
from coordination.service.types import MAX_PAGES

DATA_BYTES = F.MAX_PART_BYTES - 64


def make_task(*, task_id: str = "t1", origin: str = "local", sender: str = "claude-code@box/one~aaaaaaa1") -> pb.Task:
    task = pb.Task(id=task_id, context_id="c1")
    task.status.state = pb.TaskState.TASK_STATE_SUBMITTED
    task.metadata.update({"coord": {"origin": origin, "from": sender, "createdAt": "2026-11-16T10:00:00+00:00"}})
    return task


def add_message(task: pb.Task, texts: list[str], *, message_id: str | None = None) -> pb.Message:
    message = task.history.add(message_id=message_id or f"m{len(task.history)}", role=pb.Role.ROLE_USER)
    for text in texts:
        message.parts.add(text=text)
    return message


def add_data(message: pb.Message, value: dict) -> None:
    json_format.ParseDict(value, message.parts.add(media_type="application/json").data)


def data_task(count: int, *, blob_bytes: int = DATA_BYTES, task_id: str = "t1") -> pb.Task:
    task = make_task(task_id=task_id)
    message = add_message(task, [])
    for i in range(count):
        add_data(message, {"i": i, "blob": "z" * blob_bytes})
    return task


def as_dict(task: pb.Task, **kw) -> dict:
    return F.task_to_dict(task, max_data_bytes=F.MAX_RESULT_BYTES, **kw)


def size(frame: dict) -> int:
    return len(F.render_text(frame).encode())


def all_pages(tasks: list[dict], *, limit: int = F.MAX_RESULT_BYTES, **kw) -> list[F.PageResult]:
    first = F.build_paged_frame(tasks, page=1, limit=limit, **kw)
    return [first] + [F.build_paged_frame(tasks, page=n, limit=limit, **kw) for n in range(2, first.total_pages + 1)]


def parts_of(frame: dict) -> list[dict]:
    return [p for t in frame["tasks"] for b in (*t["messages"], *t.get("artifacts", ())) for p in b["parts"]]


def joined_text(pages: list[F.PageResult]) -> str:
    return "".join(p["text"] for page in pages for p in parts_of(page.frame) if p.get("type") == "text" and "text" in p)


# -- the uncut frame keeps today's exact shape --------------------------------------------------------------


def test_an_uncut_frame_is_exactly_what_build_frame_gives_with_no_new_key():
    task = make_task()
    add_message(task, ["hello", "second part"])
    tasks = [as_dict(task)]
    paged = F.build_paged_frame(tasks, incoming=True, pending_total=1, held_for_review=0)
    assert paged.frame == F.build_frame([as_dict(task)], incoming=True, pending_total=1, held_for_review=0)
    assert paged.page == 1 and paged.total_pages == 1 and paged.has_next is False
    assert not ({"pagination", "truncated", "omitted_tasks", "omitted_parts", "nextCursor"} & set(paged.frame))
    assert (paged.unviewable_parts, paged.omitted_parts, paged.omitted_tasks) == (0, 0, 0)


def test_an_empty_result_is_one_page():
    paged = F.build_paged_frame([])
    assert paged.frame == F.build_frame([]) and paged.total_pages == 1


def test_a_single_page_result_that_was_cut_by_a_part_cap_keeps_the_truncated_flag_of_today():
    task = make_task()
    add_message(task, ["a" * (100 * 1024)])  # `part_to_dict` cuts a text part at 32 KiB
    paged = F.build_paged_frame([as_dict(task)])
    assert paged.total_pages == 1 and paged.frame["truncated"] is True and paged.unviewable_parts == 1
    assert "pagination" not in paged.frame


# -- an oversized task is split, and nothing is lost --------------------------------------------------------


def test_eight_data_parts_are_split_across_pages_each_under_the_cap_and_none_is_lost():
    pages = all_pages([as_dict(data_task(8))])
    assert len(pages) > 1
    for result in pages:
        assert size(result.frame) <= F.MAX_RESULT_BYTES
        assert "truncated" not in result.frame and "omitted_tasks" not in result.frame
        assert result.frame["untrusted"] is True and result.frame["notice"] == F.UNTRUSTED_NOTICE
    seen = [p["data"]["i"] for result in pages for p in parts_of(result.frame)]
    assert seen == list(range(8))  # in order, every one whole
    assert all("omitted" not in p for result in pages for p in parts_of(result.frame))
    assert [r.page for r in pages] == list(range(1, len(pages) + 1))
    assert [r.has_next for r in pages] == [True] * (len(pages) - 1) + [False]
    assert {r.total_pages for r in pages} == {len(pages)}


def test_every_page_carries_the_task_envelope_and_says_which_page_it_is():
    pages = all_pages([as_dict(data_task(8))])
    for number, result in enumerate(pages, start=1):
        task = result.frame["tasks"][0]
        assert task["task_id"] == "t1" and task["origin"]["verified_by_server"] is True
        assert task["messages"][0]["message_id"] == "m0"
        assert result.frame["pagination"]["page"] == number
        assert result.frame["pagination"]["total_pages"] == len(pages)
    remaining = [r.frame["pagination"]["remaining_parts"] for r in pages]
    assert remaining == sorted(remaining, reverse=True) and remaining[-1] == 0


def test_a_text_part_made_of_json_escapes_is_split_on_character_boundaries_without_loss():
    task = make_task()
    text = '"' * F.MAX_PART_BYTES  # two bytes each once rendered: 64 KiB, more than a page holds with its envelope
    add_message(task, [text])
    pages = all_pages([as_dict(task)])
    assert len(pages) == 2
    assert all(size(r.frame) <= F.MAX_RESULT_BYTES for r in pages)
    chunks = [p for r in pages for p in parts_of(r.frame)]
    assert [(c["part_chunk"], c["part_chunks"]) for c in chunks] == [(1, 2), (2, 2)]
    assert joined_text(pages) == text


@pytest.mark.parametrize(
    "alphabet",
    ["é", "漢", "\U0001f600", 'a"\\\n\t', "aé漢\U0001f600"],
    ids=["2-byte", "3-byte", "4-byte", "escapes", "mixed"],
)
def test_page_sizes_count_utf8_bytes_and_chunks_never_split_a_character(alphabet):
    task = make_task()
    text = (alphabet * 3000)[:9000]
    add_message(task, [text])
    pages = all_pages([as_dict(task)], limit=4096)
    assert len(pages) > 1
    assert all(size(r.frame) <= 4096 for r in pages)
    assert joined_text(pages) == text
    assert all(isinstance(p["text"], str) for r in pages for p in parts_of(r.frame))


def test_a_message_split_over_pages_repeats_its_own_envelope_and_the_pieces_keep_their_order():
    task = make_task()
    add_message(task, [f"part-{i}-" + "x" * 3000 for i in range(10)], message_id="mid-1")
    add_message(task, ["tail"], message_id="mid-2")
    pages = all_pages([as_dict(task)], limit=8192)
    assert len(pages) > 2
    order = [p["text"][:7] for r in pages for p in parts_of(r.frame)]
    assert order == [f"part-{i}-" for i in range(10)] + ["tail"]
    ids = [b["message_id"] for r in pages for b in r.frame["tasks"][0]["messages"]]
    assert ids[0] == "mid-1" and ids[-1] == "mid-2" and set(ids) == {"mid-1", "mid-2"}


def test_several_tasks_keep_their_order_and_a_task_without_parts_still_appears():
    a, b, c = make_task(task_id="ta"), make_task(task_id="tb"), make_task(task_id="tc")
    add_message(a, ["x" * 9000])
    add_message(c, ["y" * 9000])  # b has no message at all
    pages = all_pages([as_dict(a), as_dict(b), as_dict(c)], limit=8192)
    ids = [t["task_id"] for r in pages for t in r.frame["tasks"]]
    assert ids[0] == "ta" and "tb" in ids and ids[-1] == "tc"
    assert all(size(r.frame) <= 8192 for r in pages)
    empty = next(t for r in pages for t in r.frame["tasks"] if t["task_id"] == "tb")
    assert empty["messages"] == []


def test_artifacts_are_paged_after_the_messages_in_the_same_shape():
    task = make_task()
    add_message(task, ["m" * 5000])
    for n in range(3):
        task.artifacts.add(artifact_id=f"a{n}", name=f"art{n}").parts.add(text=f"{n}" * 5000)
    pages = all_pages([as_dict(task, artifacts=True)], limit=8192)
    assert len(pages) > 1
    arts = [a["artifact_id"] for r in pages for a in r.frame["tasks"][0].get("artifacts", [])]
    assert arts == ["a0", "a1", "a2"]
    assert all(r.frame["tasks"][0]["messages"] is not None for r in pages)
    assert joined_text(pages).count("m") == 5000


def test_every_page_of_an_all_local_incoming_result_carries_the_local_request_notice():
    task = make_task()
    add_message(task, ["x" * 9000, "y" * 9000])
    pages = all_pages([as_dict(task)], limit=8192, incoming=True)
    assert len(pages) > 1 and {r.frame["notice"] for r in pages} == {F.LOCAL_REQUEST_NOTICE}
    remote = make_task(origin="remote", sender="peer:acme")
    add_message(remote, ["x" * 9000, "y" * 9000])
    pages = all_pages([as_dict(remote)], limit=8192, incoming=True)
    assert {r.frame["notice"] for r in pages} == {F.UNTRUSTED_NOTICE}


def test_the_extra_fields_are_on_every_page():
    task = make_task()
    add_message(task, ["x" * 9000, "y" * 9000])
    pages = all_pages([as_dict(task)], limit=8192, pending_total=3, held_for_review=1)
    assert all(r.frame["pending_total"] == 3 and r.frame["held_for_review"] == 1 for r in pages)


def test_paging_is_deterministic():
    tasks = [as_dict(data_task(8))]
    one = [r.frame for r in all_pages(tasks)]
    two = [r.frame for r in all_pages([as_dict(data_task(8))])]
    assert one == two
    assert F.build_paged_frame(tasks, page=2).digest == F.build_paged_frame(tasks, page=1).digest != ""


def test_the_digest_changes_when_the_content_changes():
    a, b = data_task(8), data_task(8)
    add_message(b, ["one more"])
    assert F.build_paged_frame([as_dict(a)]).digest != F.build_paged_frame([as_dict(b)]).digest


# -- a page out of range ------------------------------------------------------------------------------------


@pytest.mark.parametrize("page", [0, -1, 99])
def test_a_page_out_of_range_is_refused_and_names_the_range(page):
    tasks = [as_dict(data_task(8))]
    total = F.build_paged_frame(tasks).total_pages
    with pytest.raises(F.PageOutOfRange) as e:
        F.build_paged_frame(tasks, page=page)
    assert e.value.total_pages == total


def test_page_two_of_an_uncut_result_is_out_of_range():
    task = make_task()
    add_message(task, ["hello"])
    with pytest.raises(F.PageOutOfRange):
        F.build_paged_frame([as_dict(task)], page=2)


# -- what cannot be shown whole is said so, never dropped silently ------------------------------------------


def test_a_data_part_too_big_for_any_page_is_summarised_flagged_and_counted():
    task = make_task()
    message = add_message(task, ["intro"])
    add_data(message, {"blob": "z" * 6500})  # a JSON value cannot be cut: with a 4096 byte page it fits nowhere
    add_data(message, {"small": 1})
    pages = all_pages([as_dict(task)], limit=4096)
    parts = [p for r in pages for p in parts_of(r.frame)]
    big = next(p for p in parts if p.get("omitted"))
    assert big["truncated"] is True and big["size"] > 6500 and "data" not in big
    assert any(p.get("data") == {"small": 1} for p in parts)
    assert all(r.unviewable_parts == 1 for r in pages)
    page_with_big = next(r for r in pages if any(p.get("omitted") for p in parts_of(r.frame)))
    assert page_with_big.frame["truncated"] is True


def test_the_page_count_has_an_upper_bound_and_the_rest_is_named_as_omitted():
    task = make_task()
    message = add_message(task, [])
    for i in range(400):
        message.parts.add(text=f"{i:04d}" + "x" * 3000)
    pages = all_pages([as_dict(task)], limit=4096)
    assert len(pages) == MAX_PAGES
    shown = sum(  # parts seen whole: a part cut in chunks is whole only on its last chunk
        1 for r in pages for p in parts_of(r.frame) if p.get("part_chunk", 1) == p.get("part_chunks", 1)
    )
    assert 0 < shown < 400
    for r in pages:
        assert size(r.frame) <= 4096
        assert r.frame["truncated"] is True
        assert r.frame["omitted_parts"] == r.omitted_parts == 400 - shown
        assert r.total_pages == MAX_PAGES
    assert pages[-1].has_next is False


def test_tasks_wholly_beyond_the_bound_are_counted_as_omitted_tasks():
    tasks = []
    for n in range(40):
        t = make_task(task_id=f"task-{n:02d}")
        add_message(t, ["x" * 3000])
        tasks.append(as_dict(t))
    pages = all_pages(tasks, limit=4096)
    assert len(pages) == MAX_PAGES
    shown = {t["task_id"] for r in pages for t in r.frame["tasks"]}
    assert len(shown) < 40
    assert pages[0].frame["omitted_tasks"] == 40 - len(shown)


def test_a_huge_body_costs_at_most_the_page_bound_in_output_and_does_not_chunk_what_it_will_not_show(monkeypatch):
    """The input is bounded by the ingress limits; what the slicer adds is bounded by `MAX_PAGES` pages. The text
    past the last page is counted, not chunked."""
    task = make_task()
    message = add_message(task, [])
    for i in range(4000):
        message.parts.add(text=f"{i:05d}" + "q" * 4000)
    tasks = [as_dict(task)]
    chunked: list[int] = []
    real = F._split_text
    monkeypatch.setattr(F, "_split_text", lambda text, budget: chunked.append(len(text)) or real(text, budget))
    started = time.perf_counter()
    pages = all_pages(tasks, limit=4096)
    elapsed = time.perf_counter() - started
    assert len(pages) == MAX_PAGES
    assert sum(size(r.frame) for r in pages) <= MAX_PAGES * 4096
    assert len(chunked) < 100 * MAX_PAGES  # a few parts per page read, nowhere near all 4000 on each of them
    assert elapsed < 20


def test_a_limit_too_small_for_the_envelope_is_a_programming_error_not_a_loop():
    task = make_task()
    add_message(task, ["x" * 5000])
    with pytest.raises(ValueError):
        F.build_paged_frame([as_dict(task)], limit=300)


def test_the_slicer_does_not_change_the_dicts_it_is_given():
    task = data_task(8)
    tasks = [as_dict(task)]
    before = F.render_text(tasks)
    all_pages(tasks)
    assert F.render_text(tasks) == before


def test_random_bodies_are_paged_losslessly_and_every_page_fits():
    """A seeded fuzz over text of every width, JSON values and several tasks: while the result is inside the page
    bound, every page fits the limit and the pieces joined are what was sent."""
    import random

    rng = random.Random(144)
    alphabets = ["a", "é", "漢", "\U0001f600", 'x"\\\n', "mixé漢\U0001f600"]
    for case in range(40):
        limit = rng.choice([2048, 4096, 8192, F.MAX_RESULT_BYTES])
        sent: dict[str, list[str]] = {}
        tasks = []
        for n in range(rng.randint(1, 3)):
            task = make_task(task_id=f"t{case}-{n}")
            for m in range(rng.randint(1, 3)):
                message = add_message(task, [], message_id=f"m{m}")
                for _ in range(rng.randint(1, 4)):
                    text = (rng.choice(alphabets) * rng.randint(1, 2000))[: rng.randint(1, 3000)]
                    message.parts.add(text=text)
                    sent.setdefault(f"{task.id}/m{m}", []).append(text)
            tasks.append(as_dict(task))
        pages = all_pages(tasks, limit=limit)
        assert all(size(r.frame) <= limit for r in pages), case
        if pages[0].complete:
            got: dict[str, list[str]] = {}
            for r in pages:
                for t in r.frame["tasks"]:
                    for b in t["messages"]:
                        texts = got.setdefault(f"{t['task_id']}/{b['message_id']}", [])
                        for p in b["parts"]:
                            if p.get("part_chunk", 1) > 1:
                                texts[-1] += p["text"]  # a later chunk of the part before it
                            else:
                                texts.append(p["text"])
            assert got == sent, case
            assert all(r.total_pages == len(pages) for r in pages)


def test_what_moves_by_itself_never_moves_a_page_boundary_or_the_digest():
    """A listener parks, the state changes, the offer window runs out between the call that gave `nextCursor` and
    the one that uses it: the pages must still cut at the same places, or a part is shown twice or never."""
    task = make_task()
    add_message(task, [f"part-{i}-" + "x" * 2500 for i in range(30)])
    quiet = as_dict(task)
    busy = as_dict(task)
    busy.update(state="TASK_STATE_INPUT_REQUIRED", delivery="accepted", recipient_listening=True, hold="quarantine", orphaned=True)
    busy["expires_at"] = "2026-11-16T10:00:00.123456+00:00"
    quiet.update(state="TASK_STATE_SUBMITTED", recipient_listening=False, expires_at=None)

    def layout(tasks: list[dict]) -> list[list[str]]:
        return [[p["text"][:7] for p in parts_of(r.frame)] for r in all_pages(tasks, limit=8192)]

    assert layout([quiet]) == layout([busy])
    assert F.build_paged_frame([quiet], limit=8192).digest == F.build_paged_frame([busy], limit=8192).digest
    assert all(size(r.frame) <= 8192 for r in all_pages([busy], limit=8192))


# -- the room a caller reserves for what it adds (`nextCursor`), #144 review MINOR-1 -------------------------


def test_a_reserve_is_taken_off_every_page_of_a_paged_result_and_off_nothing_else():
    tasks = [as_dict(data_task(12, blob_bytes=21000))]  # three parts fill a page
    plain = all_pages(tasks)
    reserved = all_pages(tasks, reserve=4096)
    assert len(plain) > 1
    assert all(size(p.frame) <= F.MAX_RESULT_BYTES - 4096 for p in reserved)  # room for the cursor on each page
    assert any(size(p.frame) > F.MAX_RESULT_BYTES - 4096 for p in plain)  # and the plain packing needed it
    ids = [part["data"]["i"] for page in reserved for part in parts_of(page.frame) if part.get("type") == "data"]
    assert ids == list(range(12))  # still lossless
    little = make_task()
    add_message(little, ["x"])
    small = F.build_paged_frame([as_dict(little)], reserve=60000)  # a result that fits one page gets no cursor, so no reserve
    assert small.total_pages == 1 and "pagination" not in small.frame


def test_the_digest_covers_the_page_boundaries_not_only_the_content():
    tasks = [as_dict(data_task(12, blob_bytes=21000))]
    a = F.build_paged_frame(tasks)
    b = F.build_paged_frame(tasks, reserve=20000)  # the same content, packed into other pages
    assert a.total_pages != b.total_pages and a.digest != b.digest
    assert F.build_paged_frame(tasks).digest == a.digest  # and the same packing gives the same digest


# -- bounded work (`ScanBudget`), #144 review MINOR-5 --------------------------------------------------------


def many_message_task(messages: int, parts: int = 1, text: str = "hello") -> pb.Task:
    task = make_task()
    for _ in range(messages):
        add_message(task, [text] * parts)
    return task


def test_the_part_bound_leaves_the_rest_unconverted_and_says_so():
    task = many_message_task(10, parts=2)
    budget = F.ScanBudget(parts_left=7)
    out = F.task_to_dict(task, budget=budget)
    assert sum(len(m["parts"]) for m in out["messages"]) == 7  # a prefix of the content
    assert out["unexamined"] == {"parts": 13, "blocks": 6}  # 6 messages had nothing admitted
    paged = F.build_paged_frame([out])
    assert paged.frame["truncated"] is True and paged.frame["unexamined_parts"] == 13 and paged.frame["omitted_parts"] == 13
    assert paged.unexamined_parts == 13 and paged.omitted_parts == 13 and not paged.complete


def test_the_byte_bound_stops_at_the_first_part_that_does_not_fit_and_never_reads_past_it():
    task = make_task()
    add_message(task, ["a" * 1000, "b" * 5000, "c" * 10])  # the small last part must NOT be admitted after the miss
    budget = F.ScanBudget(bytes_left=2000)
    out = F.task_to_dict(task, budget=budget)
    assert [p["text"][0] for p in out["messages"][0]["parts"]] == ["a"]
    assert out["unexamined"] == {"parts": 2, "blocks": 0} and budget.exhausted


def test_empty_messages_and_artifacts_count_against_the_bound_too():
    task = make_task()
    for _ in range(5):
        task.history.add(message_id="e", role=pb.Role.ROLE_USER)
    out = F.task_to_dict(task, budget=F.ScanBudget(parts_left=2))
    assert len(out["messages"]) == 2 and out["unexamined"] == {"parts": 0, "blocks": 3}
    paged = F.build_paged_frame([out])
    assert not paged.complete and paged.frame["unexamined_blocks"] == 3  # nothing was hidden but empties: still said


def test_a_call_with_room_has_no_unexamined_key_and_the_frame_keeps_its_shape():
    out = F.task_to_dict(many_message_task(3), budget=F.ScanBudget())
    assert "unexamined" not in out
    paged = F.build_paged_frame([out])
    assert paged.complete and not ({"unexamined_parts", "unexamined_blocks", "omitted_parts", "truncated"} & set(paged.frame))


def test_one_budget_is_shared_by_every_task_of_a_call():
    budget = F.ScanBudget(parts_left=4)
    first = F.task_to_dict(many_message_task(3), budget=budget)
    second = F.task_to_dict(many_message_task(3), budget=budget)
    assert "unexamined" not in first and second["unexamined"] == {"parts": 2, "blocks": 2}
    frame = F.build_paged_frame([first, second]).frame
    assert frame["unexamined_parts"] == 2 and frame["unexamined_blocks"] == 2


def test_the_default_bounds_are_constants_and_a_hostile_task_is_cut_by_them():
    assert F.MAX_SCAN_BYTES == 4 * 1024 * 1024 and F.MAX_SCAN_PARTS == 1024
    task = many_message_task(300, parts=8, text="y" * 20000)  # about 48 MB of text a caller could have asked for
    started = time.monotonic()
    out = F.task_to_dict(task, budget=F.ScanBudget())
    paged = F.build_paged_frame([out])
    assert time.monotonic() - started < 10
    shown = sum(len(m["parts"]) for m in out["messages"])
    assert shown * 20000 <= F.MAX_SCAN_BYTES and out["unexamined"]["parts"] == 2400 - shown
    assert paged.total_pages <= MAX_PAGES and not paged.complete


# -- JSON deeper than the display depth is flagged, not nulled, #144 review MINOR-2 --------------------------


def test_json_past_the_display_depth_is_summarised_and_counted_as_cut():
    task = make_task()
    message = add_message(task, [])
    deep: dict = {"leaf": "x"}
    for _ in range(20):
        deep = {"k": deep}
    add_data(message, deep)
    fine: dict = {"leaf": "x"}
    for _ in range(15):
        fine = {"k": fine}
    add_data(message, fine)
    parts = as_dict(task)["messages"][0]["parts"]
    assert parts[0]["omitted"] is True and parts[0]["truncated"] is True and "data" not in parts[0]
    assert "data" in parts[1] and "truncated" not in parts[1]
    assert F.build_paged_frame([as_dict(task)]).unviewable_parts == 1


# -- a reserve that drifts between two calls must never corrupt a page (#144 re-check, R-MINOR-1) ------------


def test_pages_cut_with_reserves_one_byte_apart_are_lossless_or_have_other_digests():
    """Page 1 packed with reserve R and page 2 with R+1 (what a token length that moved by a byte gives): the
    escape-heavy text is cut in other places, so either the two calls agree and the text is whole, or the digests
    differ and the cursor would be stale. Never equal digests with repeated or skipped text."""
    task = make_task()
    add_message(task, ['"' * 32768, "\\" * 32768, '"\n' * 16384])  # each escapes to more than a page: chunked
    tasks = [as_dict(task)]
    original = "".join(p["text"] for p in parts_of(tasks[0]["messages"] and {"tasks": tasks}) if "text" in p)
    corrupted = stale = agreed = 0
    for reserve in range(200, 290):
        a = F.build_paged_frame(tasks, page=1, reserve=reserve)
        b = F.build_paged_frame(tasks, page=2, reserve=reserve + 1)
        if a.digest != b.digest:
            stale += 1
            continue
        agreed += 1
        both = [F.build_paged_frame(tasks, page=n, reserve=reserve) for n in range(1, a.total_pages + 1)]
        both[1] = b  # page 2 from the drifted call, the rest from the first
        if joined_text(both) != original:
            corrupted += 1
    assert corrupted == 0
    assert stale > 0 and agreed + stale == 90  # the drift is real: it does change where the text is cut


def test_the_same_reserve_gives_the_same_digest_and_pages():
    tasks = [as_dict(data_task(12, blob_bytes=21000))]
    a, b = F.build_paged_frame(tasks, reserve=320), F.build_paged_frame(tasks, reserve=320)
    assert a.digest == b.digest and a.frame == b.frame


# -- keys that collide once cleaned (#144 re-check, R-MINOR-2) -----------------------------------------------


def test_json_keys_that_collide_after_cleaning_make_the_part_cut_and_unviewable():
    task = make_task()
    message = add_message(task, [])
    add_data(message, {"note": "harmless", "note​": "HIDDEN PAYLOAD"})
    add_data(message, {"a": {"b": 1, "c": [{"k\x1b[31m": 1, "k": 2}]}})  # nested, in a list, with an escape sequence
    add_data(message, {"fine": 1, "also fine": {"x": 2}})
    parts = as_dict(task)["messages"][0]["parts"]
    assert [bool(p.get("omitted")) for p in parts] == [True, True, False]
    assert parts[0]["truncated"] is True and "data" not in parts[0]
    assert F.build_paged_frame([as_dict(task)]).unviewable_parts == 2
