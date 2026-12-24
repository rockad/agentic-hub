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

import logging
import secrets
from collections import deque
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

import sqlalchemy as sa
from a2a.types import a2a_pb2 as pb
from coordination import tunables
from coordination.admin.protocol import PHRASE_CHARS, AdminError, phrase_for
from coordination.approval import SCOPES, UnapprovableTask, first_message_digest, valid_scope
from coordination.clock import Clock, SystemClock
from coordination.mcp.frame import (
    PageOutOfRange,
    PageResult,
    ScanBudget,
    build_paged_frame,
    task_to_dict,
)
from coordination.service import ApproveGate, CoordinationService, ReleaseGate
from coordination.service import coord as C
from coordination.service.states import State, logical_state
from coordination.service.types import HANDLE_RE, card_of
from coordination.store.tables import alias_registry, cards, sessions
from coordination.store.task_store import CoordTaskStore, IndexRow
from coordination.text_sanitize import sanitize_preview

log = logging.getLogger("coordination.admin")

#: 32-symbol alphabet (no 0, O, 1, I, l) for view-bound single-use approve nonces (spec 5.3).
NONCE_ALPHABET = "23456789ABCDEFGHJKLMNPQRSTUVWXYZ"
NONCE_LEN = 6
PHRASE_WINDOW_S = 60.0
PHRASE_LOCK_LIMIT = 5
PHRASE_LOCK_S = 60.0
PERMISSION_MODE_NOTICE = (
    "The server cannot see this session's permission mode; an approval is advisory text only "
    "and never overrides harness permission prompts or the never-list."
)
NOT_CONNECTED_MESSAGE = (
    "the session has not reconnected since the server started or its binding expired; "
    "wake it, let it call a2a_inbox, then approve"
)

#: Held tasks `show` looks through. The quota is 20 held per peer (spec 3.3.2), so this is not a limit
#: anyone reaches in practice; the list says how many were returned.
HELD_LIMIT = 200


def _as_utc(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    return value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)


def _digest_match(phrase: Any, expected: str) -> bool:
    if not isinstance(phrase, str):
        return False
    try:
        return secrets.compare_digest(phrase.encode("utf-8"), expected.encode("utf-8"))
    except (TypeError, ValueError):
        return False


def _any_unbound_agent_message(task: pb.Task) -> bool:
    """True when any agent message in the task was written by a session that only named its handle (#170 point 1).
    The whole history, not the tail: a text-less `input_required` can follow an unbound note, and the sender may
    answer the unbound question before the session asks again. A false positive only adds a warning."""
    return any(m.role == pb.Role.ROLE_AGENT and C.message_from_unbound(m) for m in task.history)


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


@dataclass
class _ApprovalView:
    history_len: int
    total_pages: int
    bound_mcp_sid_sha256: str
    bind_epoch: int
    created_at_m: float
    pages: set[int] = field(default_factory=set)
    nonce: str | None = None


class ReviewAdmin:
    def __init__(
        self,
        service: CoordinationService,
        tasks: CoordTaskStore,
        *,
        engine: Any = None,
        clock: Clock | None = None,
        aliases: Any = None,
        is_connected: Callable[[str, str], bool] | None = None,
    ) -> None:
        self._service = service
        self._tasks = tasks
        self._engine = engine if engine is not None else getattr(getattr(service, "_dir", None), "_engine", None)
        self._clock: Clock = clock if clock is not None else (getattr(service, "_clock", None) or SystemClock())
        self._aliases = aliases
        self._is_connected = (
            is_connected if is_connected is not None else getattr(service, "_is_connected", None)
        )
        self._views: dict[str, _ApprovalView] = {}
        self._wrong_attempts: deque[float] = deque()
        self._locked_until: float | None = None

    @staticmethod
    def _task_id(args: Mapping[str, Any]) -> str:
        task_id = args.get("task_id")
        if not isinstance(task_id, str) or not (PHRASE_CHARS <= len(task_id) <= 64):
            raise AdminError("invalid_args", "task_id is required (the full task id)")
        return task_id

    async def _held(self) -> list[tuple[pb.Task, IndexRow]]:
        return await self._tasks.held_tasks(limit=HELD_LIMIT)

    def _check_approve_lock(self) -> None:
        now_m = self._clock.monotonic()
        if self._locked_until is not None:
            if now_m < self._locked_until:
                raise AdminError("phrase_locked", "too many wrong approve phrases; try again in 60 seconds")
            self._locked_until = None

    def _record_wrong_approve(self, task_id: str) -> None:
        self._views.pop(task_id, None)
        now_m = self._clock.monotonic()
        while self._wrong_attempts and now_m - self._wrong_attempts[0] > PHRASE_WINDOW_S:
            self._wrong_attempts.popleft()
        self._wrong_attempts.append(now_m)
        if len(self._wrong_attempts) >= PHRASE_LOCK_LIMIT:
            self._locked_until = now_m + PHRASE_LOCK_S
            self._wrong_attempts.clear()
            log.warning("approve phrase locked after repeated failures", extra={"fields": {"task_id": task_id}})

    def _active_view(
        self,
        task_id: str,
        *,
        history_len: int | None = None,
        sid_sha: str | None = None,
        bind_epoch: int | None = None,
    ) -> _ApprovalView | None:
        view = self._views.get(task_id)
        if view is None:
            return None
        ttl_s = float(tunables.get().approval_view_ttl_s)
        if self._clock.monotonic() - view.created_at_m > ttl_s:
            self._views.pop(task_id, None)
            return None
        if history_len is not None and view.history_len != history_len:
            self._views.pop(task_id, None)
            return None
        if sid_sha is not None and view.bound_mcp_sid_sha256 != sid_sha:
            self._views.pop(task_id, None)
            return None
        if bind_epoch is not None and view.bind_epoch != bind_epoch:  # a bind or revive since `show` (#170 point 4)
            self._views.pop(task_id, None)
            return None
        return view

    async def _approvable_context(self, task: pb.Task, index: IndexRow) -> dict[str, Any]:
        bound_handle = index.to_handle
        srow = None
        harness = None
        alias = None
        if bound_handle and self._engine is not None:
            bound_card = card_of(bound_handle) or index.to_card
            async with self._engine.connect() as conn:
                srow = (await conn.execute(sa.select(sessions).where(sessions.c.handle == bound_handle))).one_or_none()
                if bound_card:
                    harness = (
                        await conn.execute(sa.select(cards.c.harness).where(cards.c.card_id == bound_card))
                    ).scalar_one_or_none()
                alias = (
                    await conn.execute(sa.select(alias_registry.c.alias).where(alias_registry.c.handle == bound_handle))
                ).scalar_one_or_none()
        sid_sha = srow.bound_mcp_sid_sha256 if srow is not None else None
        revived_at = _as_utc(srow.revived_at) if srow is not None else None
        rebound_at = _as_utc(srow.rebound_at) if srow is not None else None
        bind_epoch = srow.bind_epoch if srow is not None else None

        blocker: str | None = None
        if not bound_handle:
            blocker = "task has no bound session"
        elif harness == "antigravity" or bound_handle.startswith("antigravity@"):
            blocker = "antigravity sessions cannot be approved yet"
        elif srow is None or srow.ended_at is not None:
            blocker = "bound session is not live"
        elif srow.state != "awaiting_human":
            blocker = "bound session is not awaiting_human"
        elif not sid_sha:
            blocker = "bound session has no persisted Mcp-Session-Id"
        elif self._is_connected is None or not self._is_connected(bound_handle, sid_sha):
            blocker = NOT_CONNECTED_MESSAGE
        else:
            try:
                first_message_digest(task)
            except UnapprovableTask as exc:
                blocker = str(exc)

        return {
            "bound_handle": bound_handle,
            "sid_sha": sid_sha or "",
            "revived_at": revived_at,
            "rebound_at": rebound_at,
            "bind_epoch": bind_epoch,
            "alias": alias,
            "blocker": blocker,
        }

    async def list_held(self) -> dict[str, Any]:
        return {"held": [_summary(t, i) for t, i in await self._held()]}

    async def list_approvals(self) -> dict[str, Any]:
        rows = await self._service.list_approvals()
        if rows and self._engine is not None:
            handles = [r["bound_handle"] for r in rows if r.get("bound_handle")]
            if handles:
                async with self._engine.connect() as conn:
                    alias_rows = (
                        await conn.execute(
                            sa.select(alias_registry.c.handle, alias_registry.c.alias).where(
                                alias_registry.c.handle.in_(handles)
                            )
                        )
                    ).all()
                aliases = {r.handle: sanitize_preview(r.alias) for r in alias_rows}
                for row in rows:
                    row["alias"] = aliases.get(row["bound_handle"])
        return {"approvals": rows}

    async def show(self, args: Mapping[str, Any]) -> dict[str, Any]:
        """One page of a held or approvable task's body inside the untrusted frame. An oversized body is split
        into pages (`page`, from 1; the default is page 1) and nothing is cut inside the page bound (#144).

        Each page of the DECISION scope (the unreviewed messages, not `all`) is recorded as viewed, after it was
        built and before it is returned, so the release/approve can be refused until every page was served. `all`
        is context and is never recorded. `peek` answers with status (pages, viewed, blockers, has_nonce) and no
        body or nonce, and records nothing."""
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

        stored = await self._tasks.get(task_id)
        index = await self._tasks.get_index(task_id)
        if (
            stored is None
            or index is None
            or index.origin != "local"
            or index.hold is not None
            or logical_state(stored.task) is not State.INPUT_REQUIRED
        ):
            raise AdminError("not_found", f"no held task (or approvable local question) {task_id}")

        task = stored.task
        ctx_info = await self._approvable_context(task, index)
        shown = len(task.history)
        paged = _frames_of(task, shown, 1 if peek else page)
        decision = paged
        blocker = ctx_info["blocker"]
        if blocker is None and not decision.complete:
            blocker = "part of this task cannot be shown whole within the page limit; it cannot be approved"

        sid_sha: str = ctx_info["sid_sha"]
        revived_at: datetime | None = ctx_info["revived_at"]
        bind_epoch: int | None = ctx_info["bind_epoch"]
        view = self._active_view(task.id, history_len=len(task.history), sid_sha=sid_sha, bind_epoch=bind_epoch)
        if not every and not peek:
            if view is None:
                view = _ApprovalView(
                    history_len=len(task.history),
                    total_pages=decision.total_pages,
                    bound_mcp_sid_sha256=sid_sha,
                    bind_epoch=bind_epoch if bind_epoch is not None else 0,
                    created_at_m=self._clock.monotonic(),
                )
                self._views[task.id] = view
            view.pages.add(paged.page)
            if paged.total_pages > 1:
                await self._service.record_review_page(
                    task.id, history_len=len(task.history), page=page, total_pages=paged.total_pages
                )
            if decision.complete and len(view.pages) == decision.total_pages and (
                view.nonce is None or paged.page == decision.total_pages
            ):
                view.nonce = "".join(secrets.choice(NONCE_ALPHABET) for _ in range(NONCE_LEN))

        viewed_pages = sorted(view.pages) if view is not None else []
        block, _ = _coord(task)
        out = {
            "already_released": 0,
            "new_messages": len(task.history),
            "reviewed_damaged": False,
            "task_id": task.id,
            "peer": sanitize_preview(index.from_principal),
            "origin": index.origin,
            "card": sanitize_preview(index.to_card) if index.to_card is not None else None,
            "to_handle": sanitize_preview(index.to_handle) if index.to_handle is not None else None,
            "bound_handle": sanitize_preview(ctx_info["bound_handle"]) if ctx_info["bound_handle"] else None,
            "alias": sanitize_preview(ctx_info["alias"]) if ctx_info["alias"] else None,
            "rebound_at": ctx_info["rebound_at"].isoformat() if ctx_info["rebound_at"] is not None else None,
            "revived_at": revived_at.isoformat() if revived_at is not None else None,
            "received_at": block.get("createdAt"),
            "held_at": None,
            "expires_at": index.expires_at.isoformat() if index.expires_at else None,
            "size_bytes": sum(_part_bytes(p) for m in task.history for p in m.parts),
            "approvable": True,
            "approve_blocker": blocker,
            "permission_mode_notice": PERMISSION_MODE_NOTICE,
            "question_written_by_unbound_session": _any_unbound_agent_message(task),
            "has_nonce": bool(view is not None and view.nonce is not None),
            "all": bool(every),
            "page": paged.page,
            "total_pages": paged.total_pages,
            "review_pages": decision.total_pages,
            "pages_viewed": viewed_pages,
            "unviewable_parts": decision.unviewable_parts,
            "omitted_parts": decision.omitted_parts,
            "omitted_tasks": decision.omitted_tasks,
            "unexamined_parts": decision.unexamined_parts,
            "unexamined_blocks": decision.unexamined_blocks,
        }
        if not peek:
            out["frame"] = paged.frame
            if not every and view is not None and view.nonce is not None:
                out["nonce"] = view.nonce
        return out

    async def _resolve_to_handle(self, target: str) -> str:
        if "/" in target or "~" in target or "@" in target:
            if not HANDLE_RE.match(target):
                raise AdminError("invalid_args", "target must be a valid handle or alias")
            return target
        if self._engine is None:
            raise AdminError("unknown_handle", f"no handle or alias {target}")
        async with self._engine.connect() as conn:
            resolved = (
                await conn.execute(sa.select(alias_registry.c.handle).where(alias_registry.c.alias == target))
            ).scalar_one_or_none()
        if resolved is None:
            raise AdminError("unknown_handle", f"no handle or alias {target}")
        return resolved

    async def approve(self, args: Mapping[str, Any], actor: str) -> dict[str, Any]:
        """`INPUT_REQUIRED` (local, unheld) to `SUBMITTED`, granting a scoped task approval (spec 5.3)."""
        self._check_approve_lock()
        task_id = self._task_id(args)
        scope = args.get("scope")
        if not isinstance(scope, str) or not valid_scope(scope):
            raise AdminError("invalid_args", f"scope must be one of {', '.join(SCOPES)}")
        target = args.get("to")
        if target is not None and (not isinstance(target, str) or not target.strip()):
            raise AdminError("invalid_args", "to must be a handle or alias")

        stored = await self._tasks.get(task_id)
        history_len = len(stored.task.history) if stored is not None else None
        bind_epoch: int | None = None
        if stored is not None and self._engine is not None:
            index = await self._tasks.get_index(task_id)
            if index is not None and index.to_handle:
                async with self._engine.connect() as conn:
                    bind_epoch = (
                        await conn.execute(
                            sa.select(sessions.c.bind_epoch).where(sessions.c.handle == index.to_handle)
                        )
                    ).scalar_one_or_none()
        # A bind by another Mcp-Session-Id or a revive since `show` drops the view, and with it the nonce: the
        # administrator approves the session they looked at or nothing (#170 point 4, B4). The same counter is
        # compared again inside the approve transaction (`ApproveGate`), under the session row lock.
        view = self._active_view(task_id, history_len=history_len, bind_epoch=bind_epoch)
        phrase = args.get("phrase")
        if view is None or view.nonce is None or len(view.pages) < view.total_pages:
            if isinstance(phrase, str):
                self._record_wrong_approve(task_id)
            raise AdminError(
                "review_incomplete",
                "no valid view-bound nonce; view every page with 'a2a-coord review show <task_id>' first",
            )
        expected = f"approve {task_id[-PHRASE_CHARS:]} {scope} {view.nonce}"
        if not _digest_match(phrase, expected):
            self._record_wrong_approve(task_id)
            raise AdminError("phrase_mismatch", "the typed phrase, scope, or nonce does not match; nothing was approved")

        # Single-use: consume view + nonce before executing service transition.
        consumed = self._views.pop(task_id)
        to_handle = await self._resolve_to_handle(target) if target is not None else None
        gate = ApproveGate(
            history_len=consumed.history_len,
            total_pages=consumed.total_pages,
            bound_mcp_sid_sha256=consumed.bound_mcp_sid_sha256,
            bind_epoch=consumed.bind_epoch,
        )
        task_view, row = await self._service.approve(
            task_id, scope=scope, to_handle=to_handle, actor=actor, gate=gate
        )
        return {
            "task_id": task_view.id,
            "state": pb.TaskState.Name(task_view.status.state),
            "approved": True,
            "scope": row.scope,
            "bound_handle": sanitize_preview(row.bound_handle),
            "expires_at": row.expires_at.isoformat(),
        }

    async def revoke(self, args: Mapping[str, Any], actor: str) -> dict[str, Any]:
        """End an active task approval (`end_reason = revoked`). Never attempt-locked (spec 5.4)."""
        task_id = self._task_id(args)
        if args.get("phrase") != phrase_for("revoke", task_id):
            raise AdminError("phrase_mismatch", "the typed phrase does not match; nothing was revoked")
        row = await self._service.revoke_approval(task_id, actor=actor)
        self._views.pop(task_id, None)
        return {
            "task_id": row.task_id,
            "revoked": True,
            "scope": row.scope,
            "end_reason": row.end_reason,
        }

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
