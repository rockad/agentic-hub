"""The `coord` block of a task's metadata (spec 5.3).

Server-set only. A client's `coord.*` metadata is dropped on the way in (spec 3.3), except
`coord.to` which is read from the request and never copied to the task. Everything here is a
string or a bool, so a `Struct` round trip (which turns integers into floats) cannot change it,
with one exception: `unread`, a follow-up counter, which is read back with `int()`.

Stored in the task (`Task.metadata.coord`):

- `from`: the sender, for display (a handle when the sender is a session, else the card or `peer:<id>`)
- `origin`: `local`, `remote` or `import`
- `hold`: `quarantine` while held
- `to`: the addressed handle, when the sender addressed one
- `reason`: constant code once rejected (spec 5.3 table)
- `createdAt`: ISO 8601 in UTC with a `Z` suffix (`iso_z`)
- `unread`: unread follow-up messages for the recipient (spec 6.4)
- `reviewed`: how many messages the last human release covered (set by `release_hold`)
- `reviewView`: while a task is held or awaiting local approval, which pages of its review/approval scope a
  reviewer was shown (#144, Z36): `{"historyLen", "totalPages", "pages": [...]}`. Written only by
  `record_review_page`, wiped by `release_hold`, `approve`, and a RE-HELD follow-up, never shown to a caller
  (`CoordinationService._view`). A `Struct` round trip turns its integers into floats, so it is read back only
  through `review_view_pages`, which validates every number.

Computed when a task is shown (`CoordinationService` views): `delivery`, `recipientListening`,
`expiresAt`, `orphaned`. Keys are camelCase like the A2A protocol fields (decision Z16). They are never stored, so they cannot go stale.
"""

from __future__ import annotations

from collections.abc import Mapping
from datetime import UTC, datetime
from typing import Any

from google.protobuf import json_format

from a2a.types import a2a_pb2 as pb

KEY = "coord"


def iso_z(moment: datetime) -> str:
    """ISO 8601 in UTC with a `Z` suffix, the form A2A 1.0.1 section 5.6.1 asks for in a task
    (`2026-11-16T10:00:00.123456Z`). The TCK's DM-SERIAL-003 checks it on `createdAt`."""
    return moment.astimezone(UTC).isoformat().replace("+00:00", "Z")

# Constant reason codes (spec 5.3).
REASON_NOT_ALLOWED = "not_allowed"
REASON_DENIED = "denied_by_human"
REASON_QUARANTINE_EXPIRED = "quarantine_expired"
REASON_EXPIRED = "expired"
REASON_RECIPIENT_DECLINED = "recipient_declined"
REASON_QUOTA = "quota"

#: The one status text a held task shows (spec 6.1). A constant: never the body.
HOLD_STATUS_TEXT = "Held for human review by the recipient. No action needed."
#: The one status text of a refused task: the same for "not allowed", "unknown" and "ended".
NOT_AVAILABLE_TEXT = "Not available."


def coord_get(task: pb.Task) -> dict[str, Any]:
    """The task's `coord` block as a plain dict (empty if there is none)."""
    if KEY not in task.metadata:
        return {}
    value = json_format.MessageToDict(task.metadata).get(KEY)
    return dict(value) if isinstance(value, dict) else {}


def coord_set(task: pb.Task, **fields: Any) -> None:
    """Set fields of the `coord` block; a value of None removes the field."""
    block = coord_get(task)
    for key, value in fields.items():
        if value is None:
            block.pop(key, None)
        else:
            block[key] = value
    task.metadata.update({KEY: block})


def coord_unread(task: pb.Task) -> int:
    return int(coord_get(task).get("unread", 0) or 0)


def sanitize_message_metadata(
    message: pb.Message, to: str | None, *, from_handle: str | None = None
) -> None:
    """Drop every `coord.*` a client put on a message, then keep only server-set `coord` fields."""
    if KEY in message.metadata:
        del message.metadata[KEY]
    coord_block: dict[str, Any] = {}
    if to is not None:
        coord_block["to"] = to
    if from_handle is not None:
        coord_block["fromHandle"] = from_handle
    if coord_block:
        message.metadata.update({KEY: coord_block})


def message_from_handle(message: pb.Message) -> str | None:
    """Server-stamped sender handle on a stored message (`coord.fromHandle`), if present."""
    if KEY not in message.metadata:
        return None
    value = json_format.MessageToDict(message.metadata).get(KEY)
    if isinstance(value, dict) and isinstance(value.get("fromHandle"), str):
        return value["fromHandle"]
    return None


def client_coord_to(*metadata_sources: Mapping[str, Any] | None) -> str | None:
    """`coord.to` from request or message metadata (nested form `{"coord": {"to": ...}}`).

    The first source that carries one wins. Anything that is not a string is returned as it is,
    so the caller's format check refuses it (a non-string `coord.to` is `InvalidParams`).
    """
    for source in metadata_sources:
        if not source:
            continue
        block = source.get(KEY)
        if isinstance(block, Mapping) and "to" in block:
            return block["to"]  # type: ignore[no-any-return]
    return None


def _whole(value: Any) -> int | None:
    """`value` as an int when it is a finite whole number (a `Struct` returns floats), else None. A bool is not one."""
    if isinstance(value, bool) or not isinstance(value, int | float):
        return None
    try:
        return int(value) if value == int(value) else None
    except (ValueError, OverflowError):  # NaN or infinity
        return None


def review_view_pages(task: pb.Task, history_len: int, total_pages: int) -> frozenset[int]:
    """The pages of the current hold that a reviewer was shown: the recorded set when it is a genuine record for
    exactly `history_len` messages and `total_pages` pages, else EMPTY. Anything damaged or stale (a page outside
    1..`total_pages`, a number that is not whole, another history length or page count, a metadata block that
    does not serialise) is no view at all, so a damaged record can make a reviewer look again, never less."""
    try:
        block = coord_get(task).get("reviewView")
    except (ValueError, OverflowError):
        return frozenset()
    if not isinstance(block, dict) or _whole(block.get("historyLen")) != history_len or _whole(block.get("totalPages")) != total_pages:
        return frozenset()
    raw = block.get("pages")
    if not isinstance(raw, list):
        return frozenset()
    pages = [_whole(p) for p in raw]
    if any(p is None or not 1 <= p <= total_pages for p in pages):
        return frozenset()
    return frozenset(p for p in pages if p is not None)


def message_from_unbound(message: pb.Message) -> bool:
    """True when the server stamped this message as written by a session that only named its handle
    (the `handle` argument fallback), not one that proved it by a binding (`coord.fromUnbound`, #170 point 1)."""
    if KEY not in message.metadata:
        return False
    value = json_format.MessageToDict(message.metadata).get(KEY)
    return isinstance(value, dict) and value.get("fromUnbound") is True
