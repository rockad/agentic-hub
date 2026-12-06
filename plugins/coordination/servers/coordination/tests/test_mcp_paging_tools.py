"""#144, the MCP tools, against the real stack (real middleware, real service layer, real Postgres): a result that
does not fit one 64 KiB frame is served in pages through `cursor` / `nextCursor` on `a2a_get`, `a2a_inbox`,
`a2a_wait` and `a2a_cancel`, and a page after the first is an idempotent read.
"""

from __future__ import annotations

import uuid

import pytest
from a2a.types import a2a_pb2 as pb
from conftest import run
from google.protobuf import json_format
from mcp_helpers import (
    CARD_AGY,
    CARD_CLAUDE,
    H_AGY,
    H_CLAUDE,
    H_CLAUDE2,
    local_caller,
    make_env,
)

from coordination.mcp import frame as F
from coordination.mcp.cursor import MAX_CURSOR_CHARS
from coordination.mcp.tools import CURSOR_TTL_S
from coordination.service import CoordinationService
from coordination.service.errors import CardNotAllowed

PAGED_TOOLS = ("a2a_inbox", "a2a_get", "a2a_wait", "a2a_cancel")
INVALID = "invalid or expired cursor"


@pytest.fixture
def env(pg_db):
    return make_env(pg_db)


def bound(env, handle=H_CLAUDE, token=None):
    token = token or env.keys.claude
    env.add_session(handle)
    client = env.client()
    client.initialize(token)
    assert not client.call(token, "a2a_hello", {"handle": handle}).is_error
    return client


def ensure_agy(env) -> None:
    if H_AGY not in {r.handle for r in env.session_rows()}:
        env.add_session(H_AGY)


def big_message(count: int = 8, *, task_id: str = "") -> pb.Message:
    """`count` data parts of 31 KiB: more than one 64 KiB frame can hold, each part alone under it."""
    message = pb.Message(message_id=str(uuid.uuid4()), role=pb.Role.ROLE_USER, task_id=task_id)
    for i in range(count):
        json_format.ParseDict({"i": i, "blob": "z" * (31 * 1024)}, message.parts.add(media_type="application/json").data)
    return message


def agy_sends_big(env, to: str = H_CLAUDE, *, count: int = 8) -> str:
    """A big task from agy to `to`, through the service layer (the tools' own size caps would stop `a2a_send`)."""
    ensure_agy(env)
    task = run(
        env.service.send_message(
            local_caller(CARD_AGY, handle=H_AGY), to.split("/", 1)[0], big_message(count), metadata={"coord": {"to": to}}
        )
    )
    return task.id


def claude_sends_big(env, *, count: int = 8) -> str:
    ensure_agy(env)
    task = run(
        env.service.send_message(
            local_caller(CARD_CLAUDE, handle=H_CLAUDE), CARD_AGY, big_message(count), metadata={"coord": {"to": H_AGY}}
        )
    )
    return task.id


def agy_follows_up(env, task_id: str) -> None:
    message = pb.Message(message_id=str(uuid.uuid4()), role=pb.Role.ROLE_USER, task_id=task_id)
    message.parts.add(text="one more thing")
    run(env.service.send_message(local_caller(CARD_AGY, handle=H_AGY), CARD_CLAUDE, message, metadata={"coord": {"to": H_CLAUDE}}))


def ids_of(frames: list[dict]) -> list[int]:
    """The `i` of every data part shown across `frames`, in order."""
    return [
        part["data"]["i"]
        for f in frames
        for task in f["tasks"]
        for m in task["messages"]
        for part in m["parts"]
        if part.get("type") == "data" and "data" in part
    ]


def read_all(client, token, tool, args, first):
    """Follow `nextCursor` from `first`; the frames of every page, in order."""
    frames = [first.data]
    while "nextCursor" in frames[-1]:
        assert len(frames) < 20
        page = client.call(token, tool, {**args, "cursor": frames[-1]["nextCursor"]})
        assert not page.is_error, page.text
        frames.append(page.data)
    return frames


def spy(monkeypatch, target, name):
    calls: list[dict] = []
    original = getattr(target, name)

    async def wrapper(self, *args, **kwargs):
        calls.append({"args": args, "kwargs": kwargs})
        return await original(self, *args, **kwargs)

    monkeypatch.setattr(target, name, wrapper)
    return calls


# a2a_get ---------------------------------------------------------------------------------------------------


def test_get_pages_a_big_task_losslessly_and_page_one_is_the_only_read_that_marks_it_seen(env, monkeypatch):
    c = bound(env)
    tid = agy_sends_big(env)
    gets = spy(monkeypatch, CoordinationService, "get_task")
    first = c.call(env.keys.claude, "a2a_get", {"task_id": tid})
    assert not first.is_error and "nextCursor" in first.data and first.data["pagination"]["page"] == 1
    frames = read_all(c, env.keys.claude, "a2a_get", {"task_id": tid}, first)
    assert [f["pagination"]["page"] for f in frames] == list(range(1, len(frames) + 1))
    assert len({f["pagination"]["total_pages"] for f in frames}) == 1
    assert sorted(ids_of(frames)) == list(range(8)) and len(ids_of(frames)) == 8  # nothing lost, nothing twice
    assert "nextCursor" not in frames[-1]
    # every page is inside the cap and keeps the untrusted framing
    for f in frames:
        assert len(F.render_text(f).encode()) <= F.MAX_RESULT_BYTES
        assert f["untrusted"] is True and f["notice"] == F.UNTRUSTED_NOTICE and f["origin"]
    assert [bool(g["kwargs"].get("mark_seen")) for g in gets] == [True] + [False] * (len(frames) - 1)


def test_a_task_that_fits_keeps_exactly_todays_shape(env):
    c = bound(env)
    small = c.call(env.keys.claude, "a2a_get", {"task_id": agy_sends_small(env)})
    assert not small.is_error
    assert not ({"nextCursor", "pagination", "truncated", "omitted_parts", "omitted_tasks"} & set(small.data))
    assert set(small.data) == {"untrusted", "notice", "origin", "tasks"}


def agy_sends_small(env) -> str:
    ensure_agy(env)
    message = pb.Message(message_id=str(uuid.uuid4()), role=pb.Role.ROLE_USER)
    message.parts.add(text="hi")
    task = run(env.service.send_message(local_caller(CARD_AGY, handle=H_AGY), CARD_CLAUDE, message, metadata={"coord": {"to": H_CLAUDE}}))
    return task.id


def test_a_page_after_the_first_is_an_idempotent_read(env):
    c = bound(env)
    tid = agy_sends_big(env)
    first = c.call(env.keys.claude, "a2a_get", {"task_id": tid})
    one = c.call(env.keys.claude, "a2a_get", {"task_id": tid, "cursor": first.data["nextCursor"]})
    two = c.call(env.keys.claude, "a2a_get", {"task_id": tid, "cursor": first.data["nextCursor"]})
    assert not one.is_error and one.data == two.data and one.data["pagination"]["page"] == 2


def test_a_cursor_is_refused_for_another_tool_task_history_length_session_process_or_after_it_ran_out(env):
    c = bound(env)
    tid = agy_sends_big(env)
    other = agy_sends_big(env)
    cursor = c.call(env.keys.claude, "a2a_get", {"task_id": tid}).data["nextCursor"]

    def refused(client, token, tool, args):
        result = client.call(token, tool, args)
        assert result.is_error and result.data["error"] == "invalid_cursor" and INVALID in result.text, result.text
        assert "tasks" not in result.data
        return result

    refused(c, env.keys.claude, "a2a_cancel", {"task_id": tid, "cursor": cursor})  # another tool
    refused(c, env.keys.claude, "a2a_get", {"task_id": other, "cursor": cursor})  # another task
    refused(c, env.keys.claude, "a2a_get", {"task_id": tid, "history_length": 5, "cursor": cursor})  # another read
    sibling = bound(env, H_CLAUDE2, env.keys.claude_other)  # another session of the same card
    refused(sibling, env.keys.claude_other, "a2a_get", {"task_id": tid, "cursor": cursor})
    fresh = env.client(env.app())  # a restarted server signs with a new key
    fresh.initialize(env.keys.claude)
    fresh.call(env.keys.claude, "a2a_hello", {"handle": H_CLAUDE})
    refused(fresh, env.keys.claude, "a2a_get", {"task_id": tid, "cursor": cursor})
    assert not c.call(env.keys.claude, "a2a_get", {"task_id": tid, "cursor": cursor}).is_error  # the original still works
    env.clock.advance(seconds=CURSOR_TTL_S + 1)
    refused(c, env.keys.claude, "a2a_get", {"task_id": tid, "cursor": cursor})  # expired


def test_a_tampered_or_made_up_cursor_is_refused_without_a_body(env):
    c = bound(env)
    tid = agy_sends_big(env)
    cursor = c.call(env.keys.claude, "a2a_get", {"task_id": tid}).data["nextCursor"]
    head, body, mac = cursor.split(".")
    flipped = mac[:-2] + ("AA" if not mac.endswith("AA") else "BB")
    forged = [f"{head}.{body}.{flipped}", f"{head}.{body}", "v1.x.y", "", "a" * 40, cursor + "." + cursor]
    for bad in forged:
        result = c.call(env.keys.claude, "a2a_get", {"task_id": tid, "cursor": bad})
        assert result.is_error and (result.data["error"] in ("invalid_cursor", "invalid_params")), (bad, result.text)
        assert "tasks" not in result.data
    too_long = c.call(env.keys.claude, "a2a_get", {"task_id": tid, "cursor": "v" * (MAX_CURSOR_CHARS + 1)})
    assert too_long.is_error and "tasks" not in too_long.data


def test_a_task_that_changed_since_page_one_is_a_stale_cursor_not_a_mixed_page(env):
    c = bound(env)
    tid = agy_sends_big(env)
    cursor = c.call(env.keys.claude, "a2a_get", {"task_id": tid}).data["nextCursor"]
    agy_follows_up(env, tid)
    result = c.call(env.keys.claude, "a2a_get", {"task_id": tid, "cursor": cursor})
    assert result.is_error and result.data["error"] == "stale_cursor" and "tasks" not in result.data
    again = c.call(env.keys.claude, "a2a_get", {"task_id": tid})  # starting over works, and is paged
    assert not again.is_error and again.data["pagination"]["page"] == 1


def test_a_task_the_caller_cannot_see_is_not_found_on_every_page(env):
    c = bound(env)
    tid = agy_sends_big(env)
    cursor = c.call(env.keys.claude, "a2a_get", {"task_id": tid}).data["nextCursor"]
    mac = bound(env, "claude-code@mac/one~ccccccc1", env.keys.mac)
    for args in ({"task_id": tid}, {"task_id": tid, "cursor": cursor}):
        result = mac.call(env.keys.mac, "a2a_get", args)
        assert result.is_error and "tasks" not in result.data


def test_a_revoked_card_grant_refusal_reaches_the_paged_read_and_leaks_no_body(env, monkeypatch):
    c = bound(env)
    tid = agy_sends_big(env)
    cursor = c.call(env.keys.claude, "a2a_get", {"task_id": tid}).data["nextCursor"]
    original = CoordinationService.get_task

    async def refuse(self, caller, task_id, **kwargs):
        if not kwargs.get("mark_seen"):  # the paging read
            raise CardNotAllowed("no")
        return await original(self, caller, task_id, **kwargs)

    monkeypatch.setattr(CoordinationService, "get_task", refuse)
    result = c.call(env.keys.claude, "a2a_get", {"task_id": tid, "cursor": cursor})
    assert result.is_error and result.data["error"] == CardNotAllowed.code and "tasks" not in result.data
    assert "blob" not in result.text and "zzzz" not in result.text


def test_a_hostile_many_part_task_is_bounded_by_the_page_limit_and_says_what_is_left_out(env):
    c = bound(env)
    tid = agy_sends_big(env, count=8)
    for _ in range(40):  # 40 more messages of 8 big parts: far more than MAX_PAGES pages can hold
        message = big_message(8, task_id=tid)
        run(env.service.send_message(local_caller(CARD_AGY, handle=H_AGY), CARD_CLAUDE, message, metadata={"coord": {"to": H_CLAUDE}}))
    first = c.call(env.keys.claude, "a2a_get", {"task_id": tid, "history_length": 50})
    assert not first.is_error
    frames = read_all(c, env.keys.claude, "a2a_get", {"task_id": tid, "history_length": 50}, first)
    assert len(frames) <= 16
    assert frames[-1]["truncated"] is True and frames[-1]["omitted_parts"] > 0  # named, never silent


# a2a_inbox -------------------------------------------------------------------------------------------------


def test_inbox_pages_without_a_second_offer_wake_confirmation_or_a_changed_count(env, monkeypatch):
    c = bound(env)
    tid = agy_sends_big(env)
    inbox_calls = spy(monkeypatch, CoordinationService, "inbox")
    confirmed = spy(monkeypatch, _tools_type(), "_confirmed")
    first = c.call(env.keys.claude, "a2a_inbox", {})
    assert not first.is_error and "nextCursor" in first.data
    assert first.tasks[0]["task_id"] == tid and first.tasks[0]["offer_count"] == 1
    frames = read_all(c, env.keys.claude, "a2a_inbox", {}, first)
    assert len(frames) > 1 and sorted(ids_of(frames)) == list(range(8))
    assert len(inbox_calls) == 1 and len(confirmed) == 1  # page 2+ ran neither
    for f in frames:
        assert (f["pending_total"], f["held_for_review"]) == (first.data["pending_total"], first.data["held_for_review"])
        assert f["notice"] == first.data["notice"] and f["origin"] == first.data["origin"]
    assert all(t["offer_count"] == 1 for f in frames for t in f["tasks"])  # paging did not offer it again


def _tools_type():
    from coordination.mcp.tools import McpTools

    return McpTools


def test_inbox_sent_does_not_take_a_cursor(env):
    c = bound(env)
    result = c.call(env.keys.claude, "a2a_inbox", {"sent": True, "cursor": "v1.a.b"})
    assert result.is_error and result.data["error"] == "invalid_params"


def test_an_inbox_cursor_of_one_session_is_no_key_to_another_sessions_inbox(env):
    c = bound(env)
    agy_sends_big(env)
    cursor = c.call(env.keys.claude, "a2a_inbox", {}).data["nextCursor"]
    sibling = bound(env, H_CLAUDE2, env.keys.claude_other)
    result = sibling.call(env.keys.claude_other, "a2a_inbox", {"cursor": cursor})
    assert result.is_error and result.data["error"] == "invalid_cursor" and "tasks" not in result.data


# a2a_wait --------------------------------------------------------------------------------------------------


def test_wait_pages_what_it_returned_and_page_two_neither_waits_nor_confirms(env, monkeypatch):
    c = bound(env)
    ensure_agy(env)
    fired = []

    async def big_arrives(now: float) -> None:
        if now >= 2 and not fired:
            fired.append(1)
            await env.service.send_message(
                local_caller(CARD_AGY, handle=H_AGY), CARD_CLAUDE, big_message(), metadata={"coord": {"to": H_CLAUDE}}
            )

    env.on_sleep.append(big_arrives)
    first = c.call(env.keys.claude, "a2a_wait", {"timeout_seconds": 30})
    assert not first.is_error and "nextCursor" in first.data
    slept = list(env.sleeps)
    confirmed = spy(monkeypatch, _tools_type(), "_confirmed")
    inbox_calls = spy(monkeypatch, CoordinationService, "inbox")
    frames = read_all(c, env.keys.claude, "a2a_wait", {"timeout_seconds": 30}, first)
    assert sorted(ids_of(frames)) == list(range(8))
    assert env.sleeps == slept and confirmed == [] and inbox_calls == []
    assert all(f["notice"] == first.data["notice"] for f in frames)


# a2a_cancel ------------------------------------------------------------------------------------------------


def test_cancel_pages_its_result_and_a_later_page_never_cancels_again(env, monkeypatch):
    c = bound(env)
    tid = claude_sends_big(env)
    cancels = spy(monkeypatch, CoordinationService, "cancel_task")
    first = c.call(env.keys.claude, "a2a_cancel", {"task_id": tid})
    assert not first.is_error and "nextCursor" in first.data
    assert first.tasks[0]["state"] == "TASK_STATE_CANCELED"
    frames = read_all(c, env.keys.claude, "a2a_cancel", {"task_id": tid}, first)
    assert len(frames) > 1 and sorted(ids_of(frames)) == list(range(8))
    assert len(cancels) == 1  # the later pages are reads
    assert all(f["tasks"][0]["state"] == "TASK_STATE_CANCELED" for f in frames)
    again = c.call(env.keys.claude, "a2a_cancel", {"task_id": tid})
    assert again.is_error and again.data["error"] == "task_not_cancelable"


# the catalogue ---------------------------------------------------------------------------------------------


def test_the_cursor_argument_is_declared_on_the_four_paged_tools_only(env):
    c = bound(env)
    for tool in c.tools(env.keys.claude):
        props = tool["inputSchema"]["properties"]
        if tool["name"] in PAGED_TOOLS:
            assert props["cursor"]["type"] == "string" and props["cursor"]["maxLength"] == MAX_CURSOR_CHARS, tool["name"]
            assert "cursor" in tool["description"].lower() or "nextCursor" in tool["description"]
            assert "cursor" not in tool["inputSchema"].get("required", [])
        else:
            assert "cursor" not in props, tool["name"]


# the cap holds for what is DELIVERED, cursor included (#144 review MINOR-1) -----------------------------------


def agy_sends_text(env, text_parts: list[str], to: str = H_CLAUDE) -> str:
    ensure_agy(env)
    message = pb.Message(message_id=str(uuid.uuid4()), role=pb.Role.ROLE_USER)
    for text in text_parts:
        message.parts.add(text=text)
    task = run(
        env.service.send_message(local_caller(CARD_AGY, handle=H_AGY), to.split("/", 1)[0], message, metadata={"coord": {"to": to}})
    )
    return task.id


def assert_every_page_under_the_cap(frames: list[dict]) -> None:
    for f in frames:
        assert len(F.render_text(f).encode()) <= F.MAX_RESULT_BYTES, len(F.render_text(f).encode())


def test_a_page_of_a_fifty_item_inbox_stays_under_the_cap_with_its_real_cursor(env):
    """Reproduction of the review: 50 items (so a cursor of about 2 KiB) and escape-heavy text that fills the pages.
    Sized without the cursor, page 1 plus `nextCursor` was 66,823 bytes."""
    c = bound(env)
    agy_sends_text(env, ['"' * 32000, '"' * 32000])
    for n in range(49):
        agy_sends_text(env, [f"small request {n}"])
    first = c.call(env.keys.claude, "a2a_inbox", {"limit": 50})
    assert not first.is_error and "nextCursor" in first.data
    assert len(first.data["nextCursor"]) > 1000  # the real, large cursor of a 50-item inbox, not the small a2a_get one
    frames = read_all(c, env.keys.claude, "a2a_inbox", {"limit": 50}, first)
    assert len(frames) > 1
    assert_every_page_under_the_cap(frames)
    seen = [t["task_id"] for f in frames for t in f["tasks"]]
    assert len(set(seen)) == 50  # every item is on some page
    assert sum(len(p.get("text", "")) for f in frames for t in f["tasks"] for m in t["messages"] for p in m["parts"] if p.get("text", "").startswith('"')) == 64000


def test_every_page_of_get_wait_and_cancel_stays_under_the_cap_with_its_cursor(env):
    c = bound(env)
    get_id = agy_sends_text(env, ['"' * 32000] * 6)
    first = c.call(env.keys.claude, "a2a_get", {"task_id": get_id})
    assert "nextCursor" in first.data
    assert_every_page_under_the_cap(read_all(c, env.keys.claude, "a2a_get", {"task_id": get_id}, first))
    # a2a_wait: the same inbox frame, found by the wait
    waited = c.call(env.keys.claude, "a2a_wait", {"timeout_seconds": 5})
    assert "nextCursor" in waited.data
    assert_every_page_under_the_cap(read_all(c, env.keys.claude, "a2a_wait", {"timeout_seconds": 5}, waited))
    # a2a_cancel: a big task this session sent
    ensure_agy(env)
    message = pb.Message(message_id=str(uuid.uuid4()), role=pb.Role.ROLE_USER)
    for _ in range(6):
        message.parts.add(text='"' * 32000)
    sent = run(env.service.send_message(local_caller(CARD_CLAUDE, handle=H_CLAUDE), CARD_AGY, message, metadata={"coord": {"to": H_AGY}}))
    cancelled = c.call(env.keys.claude, "a2a_cancel", {"task_id": sent.id})
    assert "nextCursor" in cancelled.data
    assert_every_page_under_the_cap(read_all(c, env.keys.claude, "a2a_cancel", {"task_id": sent.id}, cancelled))


def test_a_call_that_exceeds_its_scan_bound_says_what_was_not_examined(env):
    c = bound(env)
    tid = agy_sends_big(env, count=8)
    for _ in range(40):  # 41 messages of 8 parts of 31 KiB: about 10 MB, over the 4 MiB one call may read
        message = big_message(8, task_id=tid)
        run(env.service.send_message(local_caller(CARD_AGY, handle=H_AGY), CARD_CLAUDE, message, metadata={"coord": {"to": H_CLAUDE}}))
    args = {"task_id": tid, "history_length": 50}
    first = c.call(env.keys.claude, "a2a_get", args)
    frames = read_all(c, env.keys.claude, "a2a_get", args, first)
    assert len(frames) <= 16
    for f in frames:
        assert f["truncated"] is True and f["unexamined_parts"] > 0 and f["omitted_parts"] >= f["unexamined_parts"]
    assert_every_page_under_the_cap(frames)


def test_the_cursor_reserve_is_never_smaller_than_a_real_cursor_and_pages_one_and_two_agree(env, monkeypatch):
    """F-NIT-1 (#154 review): the reserve comes from a sample cursor encoded at a fixed far-future time, so its
    expiry has as many digits as a real one. The checks are exact, not a comparison of two compressed lengths
    (zlib and base64 move those by a few bytes either way, inside the reserve's margin):

    - the expiry in the sample and in a real cursor have the same number of digits (red at `_SAMPLE_NOW = 0`);
    - the reserve (sample plus margin, rounded up) holds the field and the real cursor, for every paged tool;
    - no re-size happened: every call that has a next page encoded one sample and exactly one real cursor;
    - page 1 and page 2 of a result use the same sample, so the same reserve.

    The sample is told apart by its stand-in digest; the real cursor follows it in the same call."""
    import base64
    import json
    import zlib

    from coordination.mcp import tools as T
    from coordination.mcp.cursor import CursorCodec

    encoded: list[dict] = []
    original = CursorCodec.encode

    def recorder(self, **kw):
        token = original(self, **kw)
        encoded.append({"tool": kw["tool"], "page": kw["page"], "sample": kw["digest"] == T._SAMPLE_DIGEST, "token": token})
        return token

    monkeypatch.setattr(CursorCodec, "encode", recorder)

    def payload(token: str) -> dict:
        body = token.split(".")[1]
        return json.loads(zlib.decompress(base64.urlsafe_b64decode(body + "=" * (-len(body) % 4))))

    c = bound(env)
    get_id = agy_sends_text(env, ['"' * 32000] * 6)
    ensure_agy(env)
    message = pb.Message(message_id=str(uuid.uuid4()), role=pb.Role.ROLE_USER)
    for _ in range(6):
        message.parts.add(text='"' * 32000)
    cancel_id = run(
        env.service.send_message(local_caller(CARD_CLAUDE, handle=H_CLAUDE), CARD_AGY, message, metadata={"coord": {"to": H_AGY}})
    ).id
    calls = {
        "a2a_wait": {"timeout_seconds": 5},  # first: it waits for what is unseen, and page 1 of a read marks it seen
        "a2a_get": {"task_id": get_id},
        "a2a_inbox": {},
        "a2a_cancel": {"task_id": cancel_id},
    }
    assert set(calls) == set(PAGED_TOOLS)
    for tool, args in calls.items():
        if tool == "a2a_inbox":
            agy_sends_text(env, ['"' * 32000] * 6)  # the wait marked the first big task seen
        encoded.clear()
        first = c.call(env.keys.claude, tool, args)
        assert not first.is_error and "nextCursor" in first.data, tool
        second = c.call(env.keys.claude, tool, {**args, "cursor": first.data["nextCursor"]})
        assert not second.is_error and "nextCursor" in second.data, tool  # three pages at least, so page 2 has a cursor too
        mine = [e for e in encoded if e["tool"] == tool]
        # no re-size: a sample, then exactly one real cursor, for page 1 and again for page 2
        assert [e["sample"] for e in mine] == [True, False, True, False], tool
        samples = [e["token"] for e in mine if e["sample"]]
        reals = [e["token"] for e in mine if not e["sample"]]
        assert first.data["nextCursor"] == reals[0], tool
        for sample, real in zip(samples, reals, strict=True):
            # the expiry of the sample has as many digits as a real one (3 against 10 when encoded at time 0)
            assert len(str(payload(sample)["x"])) == len(str(payload(real)["x"])), tool
            reserve = T._round_up(T._CURSOR_FIELD + len(sample) + 64)
            assert T._CURSOR_FIELD + len(real) <= reserve, (tool, len(sample), len(real), reserve)
        # page 1 and page 2 agree on the reserve: the sample depends only on tool, handle and state
        assert samples[0] == samples[1], tool
