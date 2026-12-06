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
terminal escape sequence in a body is stripped and the size is capped before it is printed). A body that
does not fit one 64 KiB frame is split into pages, never cut (#144): `show --page N` serves page N and
records it as viewed (`coord.reviewView`, by `CoordinationService.record_review_page`), and `release` is
refused here, and again inside the release itself, until every page of the current hold was viewed. A body
with a part that cannot be shown whole (a JSON value larger than a page) can only be denied. Both refusals
leave `deny` untouched: a human can always say no.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC
from typing import Any

from a2a.types import a2a_pb2 as pb
from coordination import tunables
from coordination.admin.protocol import PHRASE_CHARS, AdminError, phrase_for
from coordination.mcp.frame import (
    PageOutOfRange,
    PageResult,
    ScanBudget,
    build_paged_frame,
    task_to_dict,
)
from coordination.service import CoordinationService, ReleaseGate
from coordination.service import coord as C
from coordination.service.states import State, logical_state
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


@dataclass(frozen=True)
class _Review:
    """What a human deciding on a held task has to see, and how much of it they have seen (#144): the pages of the
    unreviewed content, which of them the server recorded as viewed, and whether any of it cannot be shown whole."""

    pages: PageResult
    viewed: frozenset[int]

    @property
    def total_pages(self) -> int:
        return self.pages.total_pages

    @property
    def shown_whole(self) -> bool:
        """Every byte the peer sent is on some page, whole: nothing was cut, summarised or left beyond the bound."""
        return self.pages.complete

    @property
    def all_viewed(self) -> bool:
        return self.total_pages == 1 or len(self.viewed) == self.total_pages


def _page_arg(args: Mapping[str, Any]) -> int:
    page = args.get("page", 1)
    if isinstance(page, bool) or not isinstance(page, int) or page < 1:
        raise AdminError("invalid_args", "page is a whole number from 1")
    return page


def _frames_of(task: pb.Task, shown: int, page: int, *, released: int | None = None) -> PageResult:
    """Page `page` of the first `shown`-from-the-end messages of `task`. `released` (the `--all` view only) marks
    each message `released_earlier` by its POSITION in the history, so a screen never has to compare ids. The call
    converts at most one `ScanBudget`; what it leaves out makes the body unviewable and blocks the release."""
    try:
        shown_task = task_to_dict(task, history_length=shown, max_data_bytes=tunables.get().max_result_bytes, budget=ScanBudget())
        if released is not None:  # `--all` shows the whole history, so message i of the dict is message i of it
            for number, message in enumerate(shown_task["messages"]):
                message["released_earlier"] = number < released
        return build_paged_frame([shown_task], page=page)
    except (ValueError, OverflowError) as exc:  # the metadata does not serialise (see `_coord`), or a page out of range
        if isinstance(exc, PageOutOfRange):
            raise AdminError("invalid_args", f"page {exc.page} is out of range (1..{exc.total_pages})") from None
        raise AdminError("damaged", "the stored task metadata does not serialise; the task cannot be shown") from None


def _review_of(task: pb.Task) -> _Review:
    """The decision scope of `task`: its unreviewed messages, as the pages `review show` serves."""
    pages = _frames_of(task, len(_unreviewed(task)), 1)
    return _Review(pages, C.review_view_pages(task, len(task.history), pages.total_pages))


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
        """One page of a held task's body inside the untrusted frame. An oversized body is split into pages
        (`page`, from 1; the default is page 1) and nothing is cut inside the page bound (#144).

        Each page of the DECISION scope (the unreviewed messages, not `all`) is recorded as viewed, after it was
        built and before it is returned, so the release can be refused until every page was served. `all` is
        context and is never recorded. `peek` answers with the status (pages, viewed, what cannot be shown) and
        no body, and records nothing: the CLI asks it before the release prompt, which is not a view."""
        task_id = self._task_id(args)
        every, peek = args.get("all"), args.get("peek")
        for flag in (every, peek):
            if flag is not None and not isinstance(flag, bool):
                raise AdminError("invalid_args", "all and peek are true or false")
        page = _page_arg(args)
        for task, index in await self._held():
            if task.id != task_id:
                continue
            # `all`: the full history, so a follow-up is read in the context of what was released before.
            shown = len(task.history) if every else len(_unreviewed(task))
            paged = _frames_of(task, shown, 1 if peek else page, released=_released(task)[0] if every else None)
            decision = paged if not every else _frames_of(task, len(_unreviewed(task)), 1)
            viewed = C.review_view_pages(task, len(task.history), decision.total_pages)
            if not every and not peek and paged.total_pages > 1:
                await self._service.record_review_page(
                    task.id, history_len=len(task.history), page=page, total_pages=paged.total_pages
                )
                viewed = viewed | {page}
            out = {
                **_summary(task, index),
                "all": bool(every),
                "page": paged.page,
                "total_pages": paged.total_pages,
                "review_pages": decision.total_pages,
                "pages_viewed": sorted(viewed),
                "unviewable_parts": decision.unviewable_parts,
                "omitted_parts": decision.omitted_parts,
                "omitted_tasks": decision.omitted_tasks,
                "unexamined_parts": decision.unexamined_parts,
                "unexamined_blocks": decision.unexamined_blocks,
            }
            if not peek:
                out["frame"] = paged.frame
            return out
        raise AdminError("not_found", f"no held task {task_id}")

    async def release(self, args: Mapping[str, Any], actor: str) -> dict[str, Any]:
        """`QUARANTINED` to `SUBMITTED`. The one call to `release_hold` in the server.

        Refused (#144) when the human has not been shown everything: content that cannot be shown whole within
        the page bound (`refused`, the task can only be denied), or a body of several pages that were not all
        viewed (`review_incomplete`). The same check runs again inside the release's own compare-and-swap
        (`ReleaseGate`), so a follow-up that re-holds the task in between cannot be released unseen."""
        task_id = self._task_id(args)
        if args.get("phrase") != phrase_for("release", task_id):
            raise AdminError("phrase_mismatch", "the typed phrase does not match; nothing was released")
        stored = await self._tasks.get(task_id)
        if stored is not None and logical_state(stored.task) is State.QUARANTINED:
            task = stored.task
            review = _review_of(task)
            if not review.shown_whole:
                raise AdminError(
                    "refused",
                    "part of this task cannot be shown whole within the page limit; it cannot be released, "
                    "deny it and ask the peer to resend it smaller",
                )
            if not review.all_viewed:
                raise AdminError(
                    "review_incomplete",
                    f"{len(review.viewed)} of {review.total_pages} pages were viewed; view every page with "
                    f"'a2a-coord review show {task_id} --page <n>' before releasing",
                )
            gate = ReleaseGate(history_len=len(task.history), total_pages=review.total_pages)
        else:
            # Not held, or not there: the service refuses as before (invalid_transition for a task that was
            # released, denied or expired; not found for none). The release has no ungated form, so a gate is
            # given anyway: it matches the history as read here, and a follow-up that holds the task in between
            # adds a message, which it does not match.
            gate = ReleaseGate(history_len=len(stored.task.history) if stored is not None else 0, total_pages=1)
        released = await self._service.release_hold(task_id, actor=actor, gate=gate)
        return {"task_id": released.id, "state": pb.TaskState.Name(released.status.state), "released": True}

    async def deny(self, args: Mapping[str, Any], actor: str) -> dict[str, Any]:
        """`QUARANTINED` to `REJECTED` with reason `denied_by_human`."""
        task_id = self._task_id(args)
        if args.get("phrase") != phrase_for("deny", task_id):
            raise AdminError("phrase_mismatch", "the typed phrase does not match; nothing was denied")
        task = await self._service.deny_hold(task_id, actor=actor)
        return {"task_id": task.id, "state": pb.TaskState.Name(task.status.state), "denied": True}
