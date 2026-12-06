"""#144 (api 9, D10): the cursor of a paged MCP read is no way to read anything the caller could not read already.

A cursor is signed with a key only the running server has, and bound to the tool, the calling session, the task and
the page. So a cursor that someone built (the format is not secret) with another key, a cursor of another
session or card, and a cursor replayed against another tool or task, all end as the one constant refusal with no
task body in it. A later page is a plain read under the caller's own view: it records no offer and marks no page
of a held task as viewed.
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
    CARD_MAC,
    H_AGY,
    H_CLAUDE,
    H_MAC,
    local_caller,
    make_env,
)
from tdefaults import D

from coordination.mcp.cursor import CursorCodec
from coordination.mcp.frame import UNTRUSTED_NOTICE, render_text

INVALID = "invalid or expired cursor"


@pytest.fixture
def env(pg_db):
    return make_env(pg_db)


def bound(env, handle, token):
    env.add_session(handle)
    client = env.client()
    client.initialize(token)
    assert not client.call(token, "a2a_hello", {"handle": handle}).is_error
    return client


def big_task(env) -> str:
    env.add_session(H_AGY)
    message = pb.Message(message_id=str(uuid.uuid4()), role=pb.Role.ROLE_USER)
    for i in range(8):
        json_format.ParseDict({"i": i, "blob": "z" * (31 * 1024)}, message.parts.add(media_type="application/json").data)
    task = run(env.service.send_message(local_caller(CARD_AGY, handle=H_AGY), CARD_CLAUDE, message, metadata={"coord": {"to": H_CLAUDE}}))
    return task.id


def refused(result) -> None:
    assert result.is_error and result.data["error"] == "invalid_cursor" and INVALID in result.text, result.text
    assert "tasks" not in result.data and "zzzz" not in result.text


def test_a_cursor_built_with_another_key_is_refused_even_when_every_binding_is_right(env):
    c = bound(env, H_CLAUDE, env.keys.claude)
    tid = big_task(env)
    first = c.call(env.keys.claude, "a2a_get", {"task_id": tid})
    real = first.data["nextCursor"]
    # what an attacker can build: the right tool, handle, page and state, signed with a key of its own
    mine = CursorCodec(b"k" * 32, ttl_s=900)
    now = int(env.clock.now().timestamp())
    forged = mine.encode(tool="a2a_get", handle=H_CLAUDE, page=2, digest="0" * 16, state={"task_id": tid, "history_length": 20}, now=now)
    refused(c.call(env.keys.claude, "a2a_get", {"task_id": tid, "cursor": forged}))
    assert not c.call(env.keys.claude, "a2a_get", {"task_id": tid, "cursor": real}).is_error


def test_a_cursor_taken_from_another_card_or_tool_reads_nothing(env):
    c = bound(env, H_CLAUDE, env.keys.claude)
    other = bound(env, H_MAC, env.keys.mac)
    tid = big_task(env)
    cursor = c.call(env.keys.claude, "a2a_get", {"task_id": tid}).data["nextCursor"]
    refused(other.call(env.keys.mac, "a2a_get", {"task_id": tid, "cursor": cursor}))  # another card
    refused(other.call(env.keys.mac, "a2a_inbox", {"cursor": cursor}))
    refused(c.call(env.keys.claude, "a2a_inbox", {"cursor": cursor}))  # another tool, same session
    refused(c.call(env.keys.claude, "a2a_wait", {"cursor": cursor}))
    refused(c.call(env.keys.claude, "a2a_cancel", {"task_id": tid, "cursor": cursor}))  # and it never cancels


def test_every_page_of_a_paged_read_keeps_the_untrusted_frame_and_shows_no_server_record(env):
    c = bound(env, H_CLAUDE, env.keys.claude)
    tid = big_task(env)
    frames = [c.call(env.keys.claude, "a2a_get", {"task_id": tid}).data]
    while "nextCursor" in frames[-1]:
        page = c.call(env.keys.claude, "a2a_get", {"task_id": tid, "cursor": frames[-1]["nextCursor"]})
        assert not page.is_error
        frames.append(page.data)
    assert len(frames) >= 3
    for f in frames:
        assert f["untrusted"] is True and f["notice"] == UNTRUSTED_NOTICE and f["origin"]["kind"] == "local"
        assert len(render_text(f).encode()) <= D.max_result_bytes
    assert all("reviewView" not in render_text(f) for f in frames)  # the server-side record never reaches a caller
