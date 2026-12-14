"""Canonical message digest for task approvals (spec 4.3)."""

from __future__ import annotations

import hashlib
import json

from a2a.types import a2a_pb2 as pb
from google.protobuf import json_format


class UnapprovableTask(ValueError):
    """Raised when a task history cannot be digested for approval."""


def first_message_digest(task: pb.Task) -> str:
    """Compute SHA-256 hex digest of the first message in task history."""
    if not task.history:
        raise UnapprovableTask("Task history is empty")
    first_msg = task.history[0]
    hasher = hashlib.sha256()
    for part in first_msg.parts:
        kind = part.WhichOneof("content")
        if kind not in ("text", "data"):
            raise UnapprovableTask(f"Unsupported part content type: {kind}")
        media_type = part.media_type
        if kind == "text":
            content = part.text.encode("utf-8")
        elif kind == "data":
            try:
                d = json_format.MessageToDict(part.data)
                s = json.dumps(d, sort_keys=True, separators=(",", ":"), allow_nan=False)
                content = s.encode("utf-8")
            except Exception as e:
                raise UnapprovableTask(f"Failed to serialize data part: {e}") from e
        header = f"{kind}\0{media_type}\0{len(content)}\0".encode()
        hasher.update(header + content)
    return hasher.hexdigest()
