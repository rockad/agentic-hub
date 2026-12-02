"""`a2a-coord review list|show|release|deny`, server side (S1-ADMIN; spec 8.3, decision D19).

A held task is a remote peer's task that waits for a human. This module is the ONLY caller of
`CoordinationService.release_hold` in the server: `tests/test_admin_release_path.py` searches the
source for any other caller and fails if there is one. No rule, no timer, no read and no agent
releases a task. The TTL sweep expires an unreleased one to `REJECTED`, which is a refusal.

Typed decision (D19, spec 8.3): `release` needs the exact phrase `release <last 6 characters of the
task id>` and `deny` needs `deny <last 6 characters>` [design: the spec fixes only the first]. The
CLI reads the phrase from `/dev/tty`, but this module checks it as well, so a request without the
right phrase (a hand-written one on the socket, a stale client) does nothing. There is one task per
call: no list argument, no `all`, no skip flag.

`show` returns the held body inside the untrusted frame of spec 4.1 (the S1-MCP frame, reused, so a
terminal escape sequence in a body is stripped and the size is capped before it is printed).
"""

from __future__ import annotations

from datetime import UTC
from collections.abc import Mapping
from typing import Any

from a2a.types import a2a_pb2 as pb
from coordination.admin.protocol import PHRASE_CHARS, AdminError, phrase_for
from coordination.mcp.frame import build_frame, task_to_dict
from coordination.service import CoordinationService
from coordination.service import coord as C
from coordination.store.task_store import CoordTaskStore, IndexRow
from coordination.text_sanitize import sanitize_preview

#: Held tasks `show` looks through. The quota is 20 held per peer (spec 3.3.2), so this is not a limit
#: anyone reaches in practice; the list says how many were returned.
HELD_LIMIT = 200


def _coord(task: pb.Task) -> tuple[dict[str, Any], bool]:
    """The `coord` block and whether it could not be read: a NaN or infinite number in it does not serialise,
    and one such task must not break `review list` for every other task."""
    try:
        return C.coord_get(task), False
    except (ValueError, OverflowError):
        return {}, True


def _released(task: pb.Task) -> tuple[int, bool]:
    """(messages a human already released, whether the record is damaged).

    `coord.reviewed` is set by `release_hold` and absent on a first hold (0). A task that is held again
    always has at least one message past the released ones, so a value that is not a whole number, is
    negative, or reaches the end of the history cannot be genuine. It is reported as DAMAGED, and the
    caller then shows the FULL history: a damaged record must make the human see more, never less."""
    block, unreadable = _coord(task)
    if unreadable:
        return 0, True
    raw = block.get("reviewed")
    if raw is None:
        return 0, False
    if isinstance(raw, bool) or not isinstance(raw, int | float):
        return 0, True
    try:
        whole = raw == int(raw)
        count = int(raw)
    except (ValueError, OverflowError):  # NaN or infinity: a number that is no count at all
        return 0, True
    if not whole or not 0 <= count < len(task.history):
        return 0, True
    return count, False


def _released_count(task: pb.Task) -> int:
    return _released(task)[0]


def _unreviewed(task: pb.Task) -> list[pb.Message]:
    """The messages added since the last release (a remote follow-up put the task back on hold, M1).
    All of them when the release record is damaged."""
    return list(task.history)[_released_count(task) :]


def _part_bytes(part: pb.Part) -> int:
    """The size of one part's content. A data part counts its protobuf size, which never raises (a NaN in a
    peer's JSON must not break `review list`); it is close to, not equal to, its JSON text."""
    kind = part.WhichOneof("content")
    if kind == "text":
        return len(part.text.encode())
    if kind == "data":
        return part.data.ByteSize()
    if kind == "raw":
        return len(part.raw)
    if kind == "url":
        return len(part.url.encode())
    return 0


def _body_bytes(task: pb.Task) -> int:
    """What the human decides on: every part of the unreviewed messages, not only the text (#144: a task of
    data parts alone used to show as 0 bytes)."""
    return sum(_part_bytes(p) for m in _unreviewed(task) for p in m.parts)


def _summary(task: pb.Task, index: IndexRow) -> dict[str, Any]:
    block, _ = _coord(task)
    released, damaged = _released(task)
    return {
        "already_released": released,
        "new_messages": len(task.history) - released,
        "reviewed_damaged": damaged,
        "task_id": task.id,
        "peer": sanitize_preview(index.from_principal),
        "card": sanitize_preview(index.to_card) if index.to_card is not None else None,
        "to_handle": sanitize_preview(index.to_handle) if index.to_handle is not None else None,
        "received_at": block.get("createdAt"),  # the first message
        # When the CURRENT hold began: the status stamp, which a re-hold rewrites (a held task is not otherwise written).
        "held_at": task.status.timestamp.ToDatetime(tzinfo=UTC).isoformat() if task.status.HasField("timestamp") else None,
        "expires_at": index.expires_at.isoformat() if index.expires_at else None,
        "size_bytes": _body_bytes(task),
    }


class ReviewAdmin:
    def __init__(self, service: CoordinationService, tasks: CoordTaskStore) -> None:
        self._service = service
        self._tasks = tasks

    @staticmethod
    def _task_id(args: Mapping[str, Any]) -> str:
        task_id = args.get("task_id")
        if not isinstance(task_id, str) or not (PHRASE_CHARS <= len(task_id) <= 64):
            raise AdminError("invalid_args", "task_id is required (the full task id)")
        return task_id

    async def _held(self) -> list[tuple[pb.Task, IndexRow]]:
        return await self._tasks.held_tasks(limit=HELD_LIMIT)

    async def list_held(self) -> dict[str, Any]:
        return {"held": [_summary(t, i) for t, i in await self._held()]}

    async def show(self, args: Mapping[str, Any]) -> dict[str, Any]:
        task_id = self._task_id(args)
        for task, index in await self._held():
            if task.id == task_id:
                every = args.get("all")
                if every is not None and not isinstance(every, bool):
                    raise AdminError("invalid_args", "all is true or false")
                # `all`: the full history, so a follow-up is read in the context of what was released before.
                shown = len(task.history) if every else len(_unreviewed(task))
                try:
                    frame = build_frame([task_to_dict(task, history_length=shown)])
                except (ValueError, OverflowError):  # the metadata does not serialise (see `_coord`)
                    raise AdminError("damaged", "the stored task metadata does not serialise; the task cannot be shown") from None
                return {**_summary(task, index), "all": bool(every), "frame": frame}
        raise AdminError("not_found", f"no held task {task_id}")

    async def release(self, args: Mapping[str, Any], actor: str) -> dict[str, Any]:
        """`QUARANTINED` to `SUBMITTED`. The one call to `release_hold` in the server."""
        task_id = self._task_id(args)
        if args.get("phrase") != phrase_for("release", task_id):
            raise AdminError("phrase_mismatch", "the typed phrase does not match; nothing was released")
        task = await self._service.release_hold(task_id, actor=actor)
        return {"task_id": task.id, "state": pb.TaskState.Name(task.status.state), "released": True}

    async def deny(self, args: Mapping[str, Any], actor: str) -> dict[str, Any]:
        """`QUARANTINED` to `REJECTED` with reason `denied_by_human`."""
        task_id = self._task_id(args)
        if args.get("phrase") != phrase_for("deny", task_id):
            raise AdminError("phrase_mismatch", "the typed phrase does not match; nothing was denied")
        task = await self._service.deny_hold(task_id, actor=actor)
        return {"task_id": task.id, "state": pb.TaskState.Name(task.status.state), "denied": True}
