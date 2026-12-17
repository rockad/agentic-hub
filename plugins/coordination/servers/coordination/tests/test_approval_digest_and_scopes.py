from __future__ import annotations

import pytest
from a2a.types import a2a_pb2 as pb
from google.protobuf import json_format

from coordination.approval import (
    EDIT_EXCLUSIONS,
    SCOPES,
    UnapprovableTask,
    first_message_digest,
    scope_text,
    valid_scope,
)


def test_scopes_and_ascii():
    assert SCOPES == ("reply", "read", "verify", "edit")
    for s in SCOPES:
        assert valid_scope(s)
        text = scope_text(s)
        assert isinstance(text, str)
        # Ensure plain ASCII
        text.encode("ascii")
    assert not valid_scope("unknown")
    with pytest.raises(ValueError):
        scope_text("unknown")
    assert "edit never covers VCS hooks" in scope_text("edit")
    assert EDIT_EXCLUSIONS in scope_text("edit")


def test_digest_text_part():
    task = pb.Task()
    msg = task.history.add()
    part = msg.parts.add()
    part.media_type = "text/plain"
    part.text = "Hello world"
    digest1 = first_message_digest(task)
    assert isinstance(digest1, str)
    assert len(digest1) == 64

    # Same task produces same digest
    task2 = pb.Task()
    msg2 = task2.history.add()
    part2 = msg2.parts.add()
    part2.media_type = "text/plain"
    part2.text = "Hello world"
    assert first_message_digest(task2) == digest1


def test_digest_empty_history():
    task = pb.Task()
    with pytest.raises(UnapprovableTask):
        first_message_digest(task)


def test_digest_unsupported_part_type():
    task = pb.Task()
    msg = task.history.add()
    part = msg.parts.add()
    part.media_type = "image/png"
    part.raw = b"binary"
    with pytest.raises(UnapprovableTask):
        first_message_digest(task)


def test_digest_data_part():
    task = pb.Task()
    msg = task.history.add()
    part = msg.parts.add()
    part.media_type = "application/json"
    part.data.update({"b": 2.0, "a": "hello"}) if hasattr(part.data, "update") else json_format.ParseDict({"b": 2.0, "a": "hello"}, part.data)
    d1 = first_message_digest(task)
    assert len(d1) == 64

    # Different key order in data struct should produce same hash due to sorted keys
    task2 = pb.Task()
    msg2 = task2.history.add()
    part2 = msg2.parts.add()
    part2.media_type = "application/json"
    json_format.ParseDict({"a": "hello", "b": 2.0}, part2.data)
    d2 = first_message_digest(task2)
    assert d1 == d2
