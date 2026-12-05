"""#144: the opaque cursor of the paged MCP reads. No database.

A cursor is signed by the server, bound to one tool and one calling session, and expires. Whatever else is
wrong with it (tampered, from another session or tool, from before a restart, too old, garbage, a bomb) the
answer is one constant refusal that says nothing about why.
"""

from __future__ import annotations

import base64
import zlib

import pytest

from coordination.mcp.cursor import MAX_CURSOR_CHARS, CursorCodec, CursorError

HANDLE = "claude-code@box/one~aaaaaaa1"
OTHER = "claude-code@box/two~aaaaaaa2"
NOW = 1_800_000_000
STATE = {"task_id": "0f1e2d3c-4b5a-4968-8776-655443abcdef", "history_length": 20}


def codec() -> CursorCodec:
    return CursorCodec(b"k" * 32, ttl_s=600)


def token(c: CursorCodec | None = None, **over) -> str:
    args = {"tool": "a2a_get", "handle": HANDLE, "page": 2, "digest": "abc123", "state": STATE, "now": NOW}
    args.update(over)
    return (c or codec()).encode(**args)


def decode(tok: str, c: CursorCodec | None = None, **over):
    args = {"tool": "a2a_get", "handle": HANDLE, "now": NOW + 1}
    args.update(over)
    return (c or codec()).decode(tok, **args)


def test_a_cursor_round_trips_with_its_page_digest_and_state():
    cursor = decode(token())
    assert (cursor.tool, cursor.handle, cursor.page, cursor.digest, dict(cursor.state)) == ("a2a_get", HANDLE, 2, "abc123", STATE)


def test_the_token_is_opaque_ascii_inside_the_schema_bound():
    tok = token()
    assert tok.isascii() and " " not in tok and len(tok) <= MAX_CURSOR_CHARS
    assert STATE["task_id"] not in tok and HANDLE not in tok  # nothing readable in it


def test_a_flipped_character_anywhere_is_refused():
    tok = token()
    for i in range(0, len(tok), max(1, len(tok) // 40)):
        flipped = tok[:i] + ("A" if tok[i] != "A" else "B") + tok[i + 1 :]
        with pytest.raises(CursorError):
            decode(flipped)


def test_a_cursor_signed_by_another_key_is_refused_as_after_a_restart():
    with pytest.raises(CursorError):
        decode(token(CursorCodec(b"x" * 32, ttl_s=600)))


def test_a_cursor_is_bound_to_the_session_that_got_it():
    with pytest.raises(CursorError):
        decode(token(), handle=OTHER)


def test_a_cursor_is_bound_to_the_tool_that_issued_it():
    for tool in ("a2a_inbox", "a2a_wait", "a2a_cancel"):
        with pytest.raises(CursorError):
            decode(token(), tool=tool)


def test_a_cursor_expires():
    tok = token()
    decode(tok, now=NOW + 599)
    with pytest.raises(CursorError):
        decode(tok, now=NOW + 601)


@pytest.mark.parametrize("garbage", ["", "x", "v1.", "v1..", "v1.a.b", "v2.AAAA.AAAA", "....", "é" * 40, "A" * 100, "v1." + "A" * 5000])
def test_garbage_is_refused_with_the_one_constant_message(garbage):
    with pytest.raises(CursorError) as e:
        decode(garbage)
    assert str(e.value) == "invalid or expired cursor"


def test_every_refusal_says_the_same_thing():
    messages = set()
    for case in (
        lambda: decode("garbage"),
        lambda: decode(token(), handle=OTHER),
        lambda: decode(token(), tool="a2a_inbox"),
        lambda: decode(token(), now=NOW + 10_000),
        lambda: decode(token(CursorCodec(b"x" * 32))),
    ):
        with pytest.raises(CursorError) as e:
            case()
        messages.add(str(e.value))
    assert messages == {"invalid or expired cursor"}


def test_an_unsigned_decompression_bomb_is_refused_before_it_is_inflated(monkeypatch):
    bomb = base64.urlsafe_b64encode(zlib.compress(b"0" * 200_000_000, 9)).decode().rstrip("=")

    def boom(*_a, **_k):
        raise AssertionError("inflated an unsigned cursor")

    monkeypatch.setattr(zlib, "decompressobj", boom)
    monkeypatch.setattr(zlib, "decompress", boom)
    with pytest.raises(CursorError):
        decode(f"v1.{bomb}.{'A' * 43}")


def test_state_too_big_for_the_schema_bound_is_a_programming_error_not_a_truncated_cursor():
    import secrets

    state = {"ids": [secrets.token_hex(32) for _ in range(400)]}  # incompressible
    with pytest.raises(ValueError):
        token(state=state)


def test_a_fifty_task_inbox_state_fits():
    state = {
        "ids": [f"{i:08x}-4b5a-4968-8776-655443abcdef" for i in range(50)],
        "items": {f"{i:08x}-4b5a-4968-8776-655443abcdef": ["card", f"claude-code@box/one~{i:08x}", 1, "2026-11-16T10:00:00Z", None] for i in range(50)},
        "extra": {"pending_total": 50, "held_for_review": 0},
    }
    assert decode(token(state=state)).state["ids"] == state["ids"]


def test_a_random_key_is_used_when_none_is_given_and_two_codecs_do_not_agree():
    a, b = CursorCodec(), CursorCodec()
    with pytest.raises(CursorError):
        decode(token(a), b)
    assert decode(token(a), a).page == 2
