"""`CoordinationService`: all task behaviour, called identically by `/a2a/v1` and `/mcp` (S1-STATE).

A plain async API. It knows nothing of HTTP, MCP sessions or JSON-RPC: the bindings authenticate,
build a `Caller` from the API key (never from the body), call a method here, and translate the
`ServiceError` it raises. Nothing here is wired into `app.py`.

Where each rule of the spec lives:

- State machine (6.2): `states.TRANSITIONS`; every state change goes through `_transition`, which
  checks the (from, to, actor) triple against that table INSIDE the compare-and-swap, so a race
  cannot sneak a change past it. A transition, its `task_index` change and its audit rows are one
  database transaction (decision Z6): see `CoordTaskStore.transition`.
- Trust by origin (6.3, D10, D19): local gives `SUBMITTED`; a remote-peer key gives a held task
  (`QUARANTINED`, stored as `INPUT_REQUIRED` plus `coord.hold`); the only way out of a hold is
  `release_hold` or `deny_hold`, called by the admin socket with a human actor, or the TTL sweep
  (expiry goes to `REJECTED`, never released). No agent, rule or timer releases a hold.
- Routing (5.2, D29, D38): a handle goes to that session only; a card goes to the newest
  `listening` session, then the newest `active` one, else it waits in the card queue; a
  card-routed task whose offer window runs out unconfirmed goes back to the queue, and the first
  session whose `inbox` sees it claims it (an atomic compare-and-set on `task_index.to_handle`).
- Offers (6.3): see `offers`. Listing a task in `inbox` records an offer only when it is really
  (re-)offered: never offered, or its window ran out (a repeat read inside the window is idempotent).
- Visibility (3.3.3): originator or recipient card; a held task is never visible to the recipient
  side; a remote peer sees only its own; `coord.origin = import` is visible to local keys only.
  Enforced in SQL by `CoordTaskStore`, the one place a viewer filter lives.
- `message_id` idempotency (3.3): a new task's id is derived from (sender, card, context,
  message_id), so a repeat hits `TaskExists` and returns the first task; a follow-up is checked
  against the task's own history.

Not here, on purpose: the handle-guess counter (built with S2-LISTEN; the "not available" refusal
below is the path it will count), the blocking wait of `SendMessage` and `a2a_wait` (a binding
concern over `get_task`), the per-client-IP limit (the public listener), session registration
(S1-ID) and the wake endpoint (S1-WAKE; this layer only answers its two questions, `pending_count`
and `has_wake_pending`).
"""

from __future__ import annotations

import asyncio
import hashlib
import logging
import uuid
from collections.abc import Awaitable, Callable, Collection, Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import datetime, timedelta
from typing import Any

import sqlalchemy as sa
from google.protobuf import json_format

from a2a.types import a2a_pb2 as pb
from coordination import tunables
from coordination.approval.digest import UnapprovableTask, first_message_digest
from coordination.approval.scopes import scope_text, valid_scope
from coordination.approval.service import evaluate_live_predicate, has_active_key_for_principal
from coordination.approval.store import ApprovalRow, ApprovalStore
from coordination.audit.events import AuditRow
from coordination.audit.log import SYSTEM_ACTOR, AuditLog
from coordination.clock import Clock
from coordination.service import coord as C
from coordination.service import offers
from coordination.service.directory import Directory, Session
from coordination.service.errors import (
    AlreadyClaimed,
    ApprovalRefused,
    CardNotAllowed,
    ContentTypeNotSupported,
    Forbidden,
    InvalidParams,
    InvalidTransition,
    QuotaExceeded,
    ReviewIncomplete,
    ReviewStale,
    ServiceError,
    SessionNotLive,
    TaskNotCancelable,
    TaskNotFound,
    UnsupportedOperation,
)
from coordination.service.ports import ListenerView, NoListeners
from coordination.service.quotas import SlidingWindowLimiter
from coordination.service.states import (
    AUDIT_NAME,
    HOLD_QUARANTINE,
    RAW,
    TERMINAL,
    Actor,
    State,
    is_allowed,
    logical_state,
    sources,
)
from coordination.service.types import (
    CARD_RE,
    CONTEXT_ID_RE,
    HANDLE_RE,
    REMOTE_PEER,
    Caller,
    ApproveGate,
    InboxItem,
    InboxResult,
    ReleaseGate,
    SentCounter,
    SentItem,
    SentResult,
    ServiceSettings,
    SweepResult,
    WakeSnapshot,
    card_of,
    derive_task_id,
)
from coordination.store.tables import cards, sessions, task_approvals
from coordination.store.task_store import (
    CoordTaskStore,
    HeldCap,
    HeldCapReached,
    IndexConflict,
    IndexEntry,
    IndexRow,
    TaskExists,
    TransitionRefused,
    version_number,
)
from coordination.store.task_store import TaskNotFound as StoreTaskNotFound
from coordination.text_sanitize import sanitize_preview
from coordination.wake.protocol import Notifier

log = logging.getLogger("coordination.service")

S = pb.TaskState

# Limits of spec 3.3 [design]: the tunable ones (parts, part bytes, history, reason bytes, the held-task
# Retry-After) are `server.*` keys of config.json, read with `tunables.get()` at the time of use.
MAX_MESSAGE_ID = 128

_ACCEPTED_MEDIA = frozenset({"", "text/plain", "application/json"})
_RESPOND_STATES = {
    "working": State.WORKING,
    "input_required": State.INPUT_REQUIRED,
    "completed": State.COMPLETED,
    "failed": State.FAILED,
    "rejected": State.REJECTED,
}


@dataclass(frozen=True)
class _Admission:
    """The first state of a new task and where it is addressed."""

    state: State
    to_card: str | None
    to_handle: str | None
    addressing: str | None  # "handle" or "card"
    hold: str | None = None
    reason: str | None = None
    next_offer_at: datetime | None = None
    expires_at: datetime | None = None


def _struct_dict(struct: Any) -> dict[str, Any]:
    return json_format.MessageToDict(struct) if struct is not None and len(struct) else {}


IdleEnder = Callable[[datetime], Awaitable[Sequence[Any]]]
"""Ends every live session idle since the given time and returns what it ended
(`IdentityService.end_idle`): by name, so the end hooks fire and the audit row is written."""


class CoordinationService:
    def __init__(
        self,
        store: CoordTaskStore,
        directory: Directory,
        audit: AuditLog,
        clock: Clock,
        settings: ServiceSettings | None = None,
        *,
        listeners: ListenerView | None = None,
        notifier: Notifier | None = None,
        limiter: SlidingWindowLimiter | None = None,
        idle_ender: IdleEnder | None = None,
        approvals: ApprovalStore | None = None,
        is_connected: Callable[[str, str], bool] | None = None,
    ) -> None:
        self._store = store
        self._dir = directory
        self._audit = audit
        self._clock = clock
        self._s = settings if settings is not None else ServiceSettings.from_config(tunables.get())
        self._listeners: ListenerView = listeners if listeners is not None else NoListeners()
        self._notifier = notifier
        self._limiter = limiter if limiter is not None else SlidingWindowLimiter(clock)
        self._idle_ender = idle_ender
        engine = getattr(directory, "_engine", None)
        self._approvals = (
            approvals if approvals is not None else (ApprovalStore(engine) if engine is not None else None)
        )
        self._is_connected = is_connected

    def bind_idle_ender(self, idle_ender: IdleEnder) -> None:
        """Hand the sweep the function that ends idle sessions by name (Z18). The identity service
        is built after this one (it takes `pending_count`), so the app binds it here, as it binds
        the wake service."""
        self._idle_ender = idle_ender

    def bind_is_connected(self, is_connected: Callable[[str, str], bool]) -> None:
        """Hand the live-binding check from `McpSessions.has_bound_session` (WS2, R2-m1)."""
        self._is_connected = is_connected

    # ======================================================================================
    # SendMessage
    # ======================================================================================

    async def send_message(
        self,
        caller: Caller,
        tenant: str,
        message: pb.Message,
        *,
        metadata: Mapping[str, Any] | None = None,
    ) -> pb.Task:
        """`SendMessage` (spec 3.3.2) and `a2a_send`: create a task, or continue one (6.4).

        `tenant` is the card the request is addressed to; `metadata` is the request's metadata
        as a plain dict (the message's own metadata is read from `message`). Only `coord.to` is
        taken from either; every other `coord.*` a client supplied is dropped.
        """
        if not isinstance(tenant, str) or not CARD_RE.match(tenant):
            raise InvalidParams("tenant must be a card id")
        to = C.client_coord_to(metadata, _struct_dict(message.metadata))
        if to is not None and (not isinstance(to, str) or not HANDLE_RE.match(to)):
            raise InvalidParams("coord.to must be a handle: <card>/<name>~<sid8>")
        self._validate_message(message)
        if caller.local:
            if not await self._dir.card_exists(tenant):
                raise InvalidParams("unknown card")
        else:
            await self._require_peer_card_grant(caller, tenant)
        if message.task_id:
            return await self._follow_up(caller, message)
        return await self._new_task(caller, tenant, message, to)

    def _validate_message(self, message: pb.Message) -> None:
        if message.role != pb.Role.ROLE_USER:
            raise InvalidParams("a client message has role ROLE_USER")
        if not message.message_id or len(message.message_id) > MAX_MESSAGE_ID:
            raise InvalidParams("message_id is required")
        # Client-chosen and shown to models and humans: the charset and the 36-character column limit (m1).
        # The value is never echoed in the refusal.
        if message.context_id and not CONTEXT_ID_RE.fullmatch(message.context_id):
            raise InvalidParams(
                "context_id must be 1 to 36 characters: letters, digits and _ . : -, starting with a letter or digit"
            )
        if not 1 <= len(message.parts) <= tunables.get().max_parts:
            raise InvalidParams(f"a message has 1 to {tunables.get().max_parts} parts")
        for part in message.parts:
            kind = part.WhichOneof("content")
            if kind not in ("text", "data") or part.media_type not in _ACCEPTED_MEDIA:
                raise ContentTypeNotSupported("only text/plain and application/json parts are accepted")
            size = len(part.text.encode()) if kind == "text" else part.data.ByteSize()
            if size > tunables.get().max_part_bytes:
                raise InvalidParams(f"a part is at most {tunables.get().max_part_bytes} bytes")

    async def _require_peer_card_grant(self, caller: Caller, card_id: str | None) -> None:
        """X3 / revoked card-grant policy: a remote-peer caller cannot read, repeat, follow up, or
        cancel a task addressed to a card outside its `cards_allowed` (or one that no longer exists)."""
        if caller.local or card_id is None:
            return
        if card_id not in caller.cards_allowed or not await self._dir.card_exists(card_id):
            raise CardNotAllowed("card not allowed")

    async def _new_task(self, caller: Caller, tenant: str, message: pb.Message, to: str | None) -> pb.Task:
        await self._require_peer_card_grant(caller, tenant)
        principal = caller.principal
        task_id = derive_task_id(principal, tenant, message.context_id, message.message_id)

        # A repeated `message_id` returns the first task and costs no quota.
        existing = await self._store.get(task_id, caller.viewer)
        if existing is not None:
            return await self._view_of(existing.task)

        if message.context_id:
            others = await self._store.context_owners(message.context_id) - {(principal, tenant)}
            if others:
                raise TaskNotFound("no such task or context")  # a context of someone else: not found

        now = self._clock.now()
        try:
            admission = await self._admit(caller, tenant, to, now)
        except QuotaExceeded:
            # The same message sent at once: the first request may have committed after the lookup above, taking
            # the last slot, so this one's early quota check refuses. A repeat is the first task and costs no quota.
            again = await self._store.get(task_id, caller.viewer)
            if again is None:
                raise
            return await self._view_of(again.task)

        context_id = message.context_id or str(uuid.uuid4())
        task = pb.Task(id=task_id, context_id=context_id)
        task.status.state = RAW[admission.state]
        first = pb.Message()
        first.CopyFrom(message)
        first.task_id, first.context_id = task_id, context_id
        C.sanitize_message_metadata(first, to if admission.state is not State.REJECTED else None)
        task.history.append(first)
        if admission.state is State.QUARANTINED:
            task.status.message.CopyFrom(_agent_text(task_id, context_id, C.HOLD_STATUS_TEXT))
        elif admission.state is State.REJECTED:
            task.status.message.CopyFrom(_agent_text(task_id, context_id, C.NOT_AVAILABLE_TEXT))
        C.coord_set(
            task,
            **{
                "from": caller.sender_label,
                "origin": caller.origin,
                "hold": admission.hold,
                "to": to if admission.state is not State.REJECTED else None,
                "reason": admission.reason,
                "createdAt": C.iso_z(now),
            },
        )

        rows = [
            self._audit.state_transition_row(
                actor=caller.actor, task_id=task_id, from_state=None, to_state=AUDIT_NAME[admission.state]
            )
        ]
        if admission.state is State.QUARANTINED:
            rows.append(self._audit.hold_entered_row(actor=caller.actor, task_id=task_id, origin=caller.origin))
        entry = IndexEntry(
            from_principal=principal,
            origin=caller.origin,
            to_card=admission.to_card,
            to_handle=admission.to_handle,
            addressing=admission.addressing,
            hold=admission.hold,
            expires_at=admission.expires_at,
            next_offer_at=admission.next_offer_at,
        )
        held_cap = HeldCap(principal, tunables.get().held_per_peer_max) if admission.state is State.QUARANTINED else None
        try:
            # `held_cap`: the quota is checked again inside the insert, atomically (the count in `_admit_remote` is only the early exit).
            await self._store.create(task, entry, audit_rows=rows, held_cap=held_cap)
        except HeldCapReached:
            # A concurrent repeat of this same message_id may have just taken the last slot: the cap check runs
            # before the insert can meet the primary key, so look for the task first (as `TaskExists` does). A
            # repeat costs no quota; only a genuinely new task over the cap is refused.
            again = await self._store.get(task_id, caller.viewer)
            if again is not None:
                return await self._view_of(again.task)
            raise QuotaExceeded("held-task quota for this peer", tunables.get().held_quota_retry_after_s) from None
        except TaskExists:  # a concurrent repeat of the same message_id won the insert
            again = await self._store.get(task_id, caller.viewer)
            if again is None:
                raise
            return await self._view_of(again.task)
        index = await self._store.get_index(task_id)
        # The view is built before the wake machinery is told: `recipientListening` says whether
        # the recipient was parked when the task arrived (it is about to be woken, which takes it
        # out of the table), not whether it is parked a moment after its own wake (S1-WAKE).
        view = await self._view(task, index)
        if admission.state is State.SUBMITTED:
            await self._notify(index, task)
        return view

    async def _admit(self, caller: Caller, tenant: str, to: str | None, now: datetime) -> _Admission:
        """Decide the first state and routing of a new task from the caller and the address."""
        if not caller.local:
            return await self._admit_remote(caller, tenant, to, now)
        if not await self._dir.card_exists(tenant):
            raise InvalidParams("unknown card")
        submitted_expiry = now + timedelta(hours=self._s.submitted_ttl_h)
        if to is not None:
            if card_of(to) != tenant:
                raise InvalidParams("coord.to is not a session of the addressed card")
            if to == caller.handle:
                raise InvalidParams("a session cannot send to its own handle")
            if await self._dir.session(to) is None:
                raise InvalidParams("unknown handle")
            # An ended session is allowed: the task is orphaned (offered to nobody, never
            # redirected) and leaves by TTL or cancel (spec 5.2).
            return _Admission(State.SUBMITTED, tenant, to, "handle", expires_at=submitted_expiry)
        routed, next_offer = await self._route_card(tenant, now, exclude=caller.handle)
        return _Admission(
            State.SUBMITTED, tenant, routed, "card", next_offer_at=next_offer, expires_at=submitted_expiry
        )

    async def _admit_remote(self, caller: Caller, tenant: str, to: str | None, now: datetime) -> _Admission:
        # X3: a card outside `cards_allowed`, and a card that does not exist, are one answer.
        if tenant not in caller.cards_allowed or not await self._dir.card_exists(tenant):
            raise CardNotAllowed("card not allowed")
        wait = self._limiter.hit(caller.principal)
        if wait is not None:
            raise QuotaExceeded("SendMessage rate limit for this peer", wait)
        if to is not None:
            session = await self._dir.session(to)
            if session is None or session.ended or session.card_id != tenant:
                # D-H: unknown, ended and out-of-card handles are one constant refusal. The
                # guess counter (built with S2-LISTEN) counts exactly this path.
                return _Admission(
                    State.REJECTED, None, None, "handle", reason=C.REASON_NOT_ALLOWED
                )
        if await self._store.count_held(caller.principal) >= tunables.get().held_per_peer_max:
            raise QuotaExceeded("held-task quota for this peer", tunables.get().held_quota_retry_after_s)
        return _Admission(
            State.QUARANTINED,
            tenant,
            to,
            "handle" if to else "card",
            hold=HOLD_QUARANTINE,
            expires_at=now + timedelta(hours=self._s.quarantine_ttl_h),
        )

    async def probe_remote_quarantine(self, card_id: str) -> bool:
        """`a2a-coord expose check` (m2): does a remote peer's first message to `card_id` land held?

        Runs the real `_admit_remote` for a synthetic peer and answers True only if the decision is
        `QUARANTINED` with the hold marker. A removed hold, a card the peer may not reach, or any refusal is
        False, so the check cannot say PASS for a rule the service no longer enforces. Nothing is written:
        `_admit_remote` only reads (the card row, the peer's held count) and counts one hit on a limiter
        bucket named for the synthetic peer, which is new on every call so the probe never meets the 10 a
        minute limit and never touches a real peer's bucket. The follow-up hold (6.4) and the recipient-side
        visibility are the security suite's, not this probe's.
        """
        peer = Caller(
            REMOTE_PEER,
            "expose-probe",
            peer_id=f"expose-probe-{uuid.uuid4().hex[:12]}",
            cards_allowed=frozenset({card_id}),
        )
        try:
            admission = await self._admit_remote(peer, card_id, None, self._clock.now())
        except ServiceError:
            return False
        return admission.state is State.QUARANTINED and admission.hold == HOLD_QUARANTINE

    async def _route_card(
        self, card_id: str, now: datetime, *, exclude: str | None = None
    ) -> tuple[str | None, datetime]:
        """D29: the newest `listening` session of the card, then the newest `active` one, else the
        card queue. Returns (handle or None, `next_offer_at`): for a routed task the end of the
        offer window (after which it goes back to the queue), for a queued one `now` (claimable)."""
        handle = self._listeners.newest_listening(card_id, exclude=exclude)
        if handle is None:
            active = await self._dir.newest_active(card_id, now, exclude=exclude)
            handle = active.handle if active is not None else None
        if handle is None:
            return None, now
        return handle, now + timedelta(seconds=self._s.reoffer_after_s)

    # -- follow-ups (6.4) ----------------------------------------------------------------

    async def _follow_up(self, caller: Caller, message: pb.Message) -> pb.Task:
        stored = await self._store.get(message.task_id, caller.viewer)
        if stored is None:
            raise TaskNotFound(message.task_id)
        index = await self._store.get_index(message.task_id)
        if index is None or index.from_principal != caller.principal:
            raise Forbidden("only the originator may send a follow-up")
        await self._require_peer_card_grant(caller, index.to_card)
        task = stored.task
        if message.context_id and message.context_id != task.context_id:
            raise InvalidParams("context_id does not match the task")
        state = logical_state(task)
        if state not in TERMINAL and any(m.message_id == message.message_id for m in task.history):
            return await self._view(task, index)  # idempotent repeat (also of a follow-up that re-held the task)
        if state in TERMINAL or state is State.QUARANTINED:
            raise UnsupportedOperation("the task is held or finished")
        if len(task.history) >= tunables.get().max_history:
            raise InvalidParams(f"a task keeps at most {tunables.get().max_history} messages")
        if not caller.local:
            wait = self._limiter.hit(caller.principal)
            if wait is not None:
                raise QuotaExceeded("SendMessage rate limit for this peer", wait)
        # M1 (2026-11-29 review, spec 6.4): a remote peer's follow-up is unreviewed content, so the task goes
        # back on hold whatever state it is in. One human release covered the messages that existed then.
        rehold = index.origin == "remote"
        if rehold and await self._store.count_held(caller.principal) >= tunables.get().held_per_peer_max:
            raise QuotaExceeded("held-task quota for this peer", tunables.get().held_quota_retry_after_s)

        now = self._clock.now()
        appended = pb.Message()
        appended.CopyFrom(message)
        appended.task_id, appended.context_id = task.id, task.context_id
        C.sanitize_message_metadata(appended, None, from_handle=caller.handle)
        reoffer = state is State.INPUT_REQUIRED and not rehold

        def mutate(t: pb.Task) -> None:
            cur = logical_state(t)
            if cur in TERMINAL or cur is State.QUARANTINED:
                raise UnsupportedOperation("the task is held or finished")
            if len(t.history) >= tunables.get().max_history:
                raise InvalidParams(f"a task keeps at most {tunables.get().max_history} messages")
            t.history.append(appended)
            if rehold:
                if not is_allowed(cur, State.QUARANTINED, Actor.ORIGINATOR):
                    raise InvalidTransition(f"{cur.value} to QUARANTINED by originator")
                t.status.state = RAW[State.QUARANTINED]
                t.status.message.CopyFrom(_agent_text(t.id, t.context_id, C.HOLD_STATUS_TEXT))
                # the views of the hold that ended belong to messages that are now only part of what is held
                C.coord_set(t, hold=HOLD_QUARANTINE, unread=None, reviewView=None)
            elif cur is State.WORKING:
                C.coord_set(t, unread=C.coord_unread(t) + 1)
            elif cur is State.INPUT_REQUIRED:
                # The originator answered a real question: back to SUBMITTED, offered again.
                if not is_allowed(cur, State.SUBMITTED, Actor.ORIGINATOR):
                    raise InvalidTransition("INPUT_REQUIRED to SUBMITTED by originator")
                t.status.state = RAW[State.SUBMITTED]
                t.status.ClearField("message")

        def index_update(before: pb.Task, after: pb.Task) -> Mapping[str, Any]:
            if logical_state(after) is State.QUARANTINED:
                # Back on hold: nothing is offered, routed or woken until a human releases it again, and
                # an unreleased hold expires like a first one (spec 1.5).
                return {
                    "hold": HOLD_QUARANTINE,
                    "offer_count": 0,
                    "last_offered_at": None,
                    "next_offer_at": None,
                    "expires_at": now + timedelta(hours=self._s.quarantine_ttl_h),
                }
            if logical_state(after) is not State.SUBMITTED or logical_state(before) is State.SUBMITTED:
                return {}
            routed = index.addressing == "card" and index.to_handle is not None
            return {
                "offer_count": 0,
                "last_offered_at": None,
                "next_offer_at": now + timedelta(seconds=self._s.reoffer_after_s) if routed else None,
                "expires_at": now + timedelta(hours=self._s.submitted_ttl_h),
            }

        def audit(before: pb.Task, after: pb.Task) -> Sequence[AuditRow]:
            if logical_state(before) is logical_state(after):
                return ()
            rows = [self._state_row(caller.actor, task.id, before, after)]
            if logical_state(after) is State.QUARANTINED:
                rows.append(self._audit.hold_entered_row(actor=caller.actor, task_id=task.id, origin=caller.origin))
            return rows

        async def tx_post(session: Any, before: pb.Task, after: pb.Task) -> Sequence[AuditRow]:
            if rehold or self._approvals is None:
                return ()
            locked = (
                await session.execute(
                    sa.select(task_approvals).where(task_approvals.c.task_id == task.id).with_for_update()
                )
            ).first()
            if locked is None or locked.ended_at is not None:
                return ()
            row = await self._approvals.get_in(session, task.id)
            if row is None or row.ended_at is not None:
                return ()
            bound_sess = await self._dir.session(row.bound_handle)
            active_key = await has_active_key_for_principal(session, row.peer_principal, now)
            end_reason = evaluate_live_predicate(
                row,
                task=before,
                index=index,
                session=bound_sess,
                active_key=active_key,
                now=now,
            )
            if end_reason is None:
                sender_handle = caller.handle
                if (
                    row.peer_handle is None
                    or sender_handle != row.peer_handle
                    or sender_handle == row.bound_handle
                    or not caller.handle_bound
                ):
                    end_reason = "foreign_followup"
                else:
                    sender_sess = await self._dir.session(sender_handle)
                    # the epoch the sender session had when the approval was created (#170 point 4)
                    if sender_sess is None or sender_sess.bind_epoch != row.peer_epoch:
                        end_reason = "peer_rebound"
                    else:
                        user_msgs = sum(1 for m in after.history if m.role == pb.Role.ROLE_USER)
                        if user_msgs - row.covered_user_messages > row.max_followups:
                            end_reason = "followup_limit"
            if end_reason is None:
                return ()
            changed = await self._approvals.mark_ended_in(session, task.id, now, end_reason)
            if not changed:
                return ()
            return [self._audit.approval_ended_row(actor=caller.actor, task_id=task.id, end_reason=end_reason)]

        try:
            result = await self._guarded_transition(
                task.id,
                allowed_from={S.TASK_STATE_SUBMITTED, S.TASK_STATE_WORKING, S.TASK_STATE_INPUT_REQUIRED},
                mutate=mutate,
                viewer=caller.viewer,
                index_update=index_update if (reoffer or rehold) else None,
                audit=audit,
                # The check above is only the early exit: this one runs inside the write, under a per-peer lock.
                held_cap=HeldCap(caller.principal, tunables.get().held_per_peer_max) if rehold else None,
                tx_post=tx_post,
            )
        except HeldCapReached:
            raise QuotaExceeded("held-task quota for this peer", tunables.get().held_quota_retry_after_s) from None
        fresh = await self._store.get_index(task.id)
        after = logical_state(result.task)
        if after is State.WORKING or (after is State.SUBMITTED and reoffer):
            await self._notify(fresh, result.task)
        return await self._view(result.task, fresh)

    # ======================================================================================
    # Reads
    # ======================================================================================

    async def get_task(
        self,
        caller: Caller,
        task_id: str,
        *,
        history_length: int | None = None,
        mark_seen: bool = False,
        _unseen_sent: list[bool] | None = None,
    ) -> pb.Task:
        """`GetTask` / `a2a_get`. A task the caller may not see is `TaskNotFound`, never a hint.
        A remote-peer caller whose card grant for the task's card was removed gets `CardNotAllowed`.

        `mark_seen` (WS2 of Z25: `a2a_get` and `a2a_wait` pass it) records that the session that sent
        the task has read it at the version just read, which clears it from the sender's "has an
        answer" count. It does nothing for a reader that is not the sender session, so a sibling
        session of the same card reading the task leaves the sender's count alone."""
        stored = await self._store.get(task_id, caller.viewer)
        if stored is None:
            raise TaskNotFound(task_id)
        index = await self._store.get_index(task_id)
        await self._require_peer_card_grant(caller, index.to_card if index is not None else None)
        view = await self._view(stored.task, index)
        if mark_seen:
            ver = version_number(stored.version)
            cur_state = logical_state(stored.task)
            if (
                _unseen_sent is not None
                and index is not None
                and index.hold is None
                and caller.local
                and caller.handle is not None
                and _sent_by(stored.task, caller.handle)
                and index.from_principal == caller.principal
                and (cur_state in TERMINAL or cur_state is State.INPUT_REQUIRED)
                and ver is not None
                and (index.sender_seen_version is None or index.sender_seen_version < ver)
            ):
                _unseen_sent.append(True)
            await self._mark_seen(caller, stored.task, index, ver)
        if history_length is not None and history_length >= 0 and len(view.history) > history_length:
            kept = list(view.history)[len(view.history) - history_length :] if history_length else []
            del view.history[:]
            view.history.extend(kept)
        return view

    async def list_tasks(self, caller: Caller, request: pb.ListTasksRequest) -> pb.ListTasksResponse:
        """`ListTasks`: only what the caller may see (excluding revoked card grants for remote
        peers), newest first, with the SDK's page token."""
        page = request.page_size
        if page and page > 100:
            raise InvalidParams("page_size is at most 100")
        allowed_cards: frozenset[str] | None = None
        if not caller.local:
            allowed = [c for c in caller.cards_allowed if await self._dir.card_exists(c)]
            allowed_cards = frozenset(allowed)
        response = await self._store.list(request, caller.viewer, cards_allowed=allowed_cards)
        indexes = await self._store.get_indexes([t.id for t in response.tasks])
        views = [await self._view(t, indexes.get(t.id)) for t in response.tasks]
        del response.tasks[:]
        response.tasks.extend(views)
        return response

    async def held_tasks(self, card_id: str | None = None) -> list[pb.Task]:
        """Held tasks for the admin review (`a2a-coord review`), oldest first. Admin socket only:
        it is a method of its own, not a `Caller` read, so no API key can reach a held task of
        someone else through it."""
        rows = await self._store.held_tasks(card_id)
        return [await self._view(task, index) for task, index in rows]

    # ======================================================================================
    # Inbox, offers, claims
    # ======================================================================================

    async def inbox(self, caller: Caller, *, limit: int = 10, include_followups: bool = True) -> InboxResult:
        """`a2a_inbox` (spec 4.3): this session's `SUBMITTED` tasks, then the card queue, then
        unread follow-ups. Listing a new task records an offer only when it is really (re-)offered (`offers.offer_due`:
        never offered, or its window ran out), so a repeat read is idempotent; listing a queued card task claims
        it first (D29: the first session to call `a2a_inbox` claims it). Held tasks are never
        listed, only counted."""
        handle, card = await self._live_session(caller)
        if not 1 <= limit <= 50:
            raise InvalidParams("limit is 1 to 50")
        now = self._clock.now()
        rows = await self._store.inbox_rows(handle, card)
        own = [(t, i) for t, i in rows if t.status.state == S.TASK_STATE_SUBMITTED and i.to_handle == handle]
        queued = [(t, i) for t, i in rows if t.status.state == S.TASK_STATE_SUBMITTED and i.to_handle is None]
        followups = (
            [(t, i) for t, i in rows if t.status.state == S.TASK_STATE_WORKING and C.coord_unread(t) > 0]
            if include_followups
            else []
        )
        items: list[InboxItem] = []
        for task, index in [*own, *queued, *followups]:
            if len(items) >= limit:
                break
            kind = "followup" if task.status.state == S.TASK_STATE_WORKING else "new"
            if kind == "new":
                values: dict[str, Any] = {}
                expect: dict[str, Any] = {"offer_count": index.offer_count, "hold": None}
                offered = offers.on_listing(
                    index.offer_count, index.next_offer_at, now, self._s.reoffer_after_s, self._s.reoffer_max
                )
                if offered is not None:
                    # A real (re-)offer. A listing inside the offer window changes no count (B11).
                    n, next_at = offered
                    values.update({"offer_count": n, "last_offered_at": now, "next_offer_at": next_at})
                    index = replace(index, offer_count=n, last_offered_at=now, next_offer_at=next_at)
                if index.to_handle is None:
                    values["to_handle"] = handle  # the claim
                    expect["to_handle"] = None
                    index = replace(index, to_handle=handle)
                if values and not await self._store.update_index(task.id, values, expect=expect):
                    continue  # another session claimed it or recorded the offer first
            items.append(
                InboxItem(
                    task=await self._view(task, index),
                    kind=kind,
                    addressed_to=index.addressing or "handle",
                    offer_count=index.offer_count,
                    received_at=C.coord_get(task).get("createdAt"),
                    expires_at=index.expires_at,
                )
            )
        return InboxResult(
            items=items,
            pending_total=await self.pending_count(handle),
            held_for_review=await self._store.count_held_for_card(card),
        )

    async def claim(self, caller: Caller, task_id: str) -> pb.Task:
        """Claim an unclaimed card-addressed task for the calling session, atomically. One of two
        concurrent claims wins; the other gets `AlreadyClaimed`. `respond` and `inbox` use the same
        compare-and-set."""
        handle, card = await self._live_session(caller)
        stored = await self._store.get(task_id, caller.viewer)
        index = await self._store.get_index(task_id)
        if stored is None or index is None or index.to_card != card:
            raise TaskNotFound(task_id)
        if index.addressing != "card":
            raise Forbidden("only card-addressed tasks are claimed")
        if index.to_handle == handle:
            return await self._view(stored.task, index)
        if _sent_by(stored.task, handle):
            raise Forbidden("a session cannot claim a task it sent")  # B9
        if stored.task.status.state != S.TASK_STATE_SUBMITTED:
            raise InvalidTransition("only a SUBMITTED task is claimed")
        won = await self._store.update_index(
            task_id, {"to_handle": handle}, expect={"to_handle": None, "hold": None}
        )
        if not won:
            raise AlreadyClaimed(task_id)
        return await self._view(stored.task, await self._store.get_index(task_id))

    async def pending_count(self, handle: str) -> int:
        """Tasks waiting for `handle`, no bodies (spec 7.5): its `SUBMITTED` tasks, the unclaimed
        tasks of its card, and its `WORKING` tasks with unread follow-ups. An unknown or ended
        session has none: its tasks are orphaned and offered to nobody."""
        card = card_of(handle)
        session = await self._dir.session(handle) if card else None
        if card is None or session is None or session.ended:
            return 0
        counts = await self._store.count_pending(handle, card, self._clock.now(), self._s.reoffer_max)
        unread = sum(1 for t in await self._store.working_for_handle(handle) if C.coord_unread(t) > 0)
        return counts.own_submitted + counts.queued_card + unread

    async def has_wake_pending(self, handle: str) -> bool:
        """Spec 7.4: does `handle` have a wake pending. True for a `SUBMITTED` task bound to it
        that is new or due for a re-offer under `server.reoffer_max`, an unread follow-up, or an
        unclaimed due card task when `handle` is the newest parked listener of its card. Held,
        orphaned and expired tasks are never wakeable. The anti-loop rule and the budget are the
        wake endpoint's."""
        card = card_of(handle)
        session = await self._dir.session(handle) if card else None
        if card is None or session is None or session.ended:
            return False
        include_queued, only_from = self._queued_wake_role(card, handle)
        counts = await self._store.count_pending(
            handle, card, self._clock.now(), self._s.reoffer_max, queued_only_from=only_from
        )
        if counts.own_wakeable > 0:
            return True
        if any(C.coord_unread(t) > 0 for t in await self._store.working_for_handle(handle)):
            return True
        if include_queued and counts.queued_wakeable > 0:
            return True
        return (await self._store.count_sent_answered(handle, card)) > 0

    def _queued_wake_role(self, card: str, handle: str) -> tuple[bool, str | None]:
        """Which queued card tasks wake `handle` (spec 5.2, B9). The wake target of a queued task is
        `newest_listening(card, exclude=<the task's sender>)`. With N the newest parked listener of
        the card and N2 the newest other than N, that is N for every task not sent by N, and N2 for
        the tasks N sent. So: N is woken for all queued tasks (the store already drops the ones it
        sent itself); N2 only for the tasks sent by N; anybody else for none. Returns
        (any queued task wakes `handle`, narrow to the tasks sent by this handle or None)."""
        newest = self._listeners.newest_listening(card)
        if newest is None:
            return False, None
        if newest == handle:
            return True, None
        if self._listeners.newest_listening(card, exclude=newest) == handle:
            return True, newest
        return False, None

    async def wake_snapshot(self, handle: str) -> WakeSnapshot:
        """What the wake endpoint needs to decide one wake, in as few queries as it can: the ids of
        the tasks that make a wake pending for `handle` (spec 7.4, the same rule as
        `has_wake_pending`, but naming the tasks so the anti-loop rule can tell whether the pending
        set changed; empty means nothing is wakeable) and `pending_count`. Ids and a count only, no
        content. The ids query runs only when the counts say something is wakeable."""
        card = card_of(handle)
        session = await self._dir.session(handle) if card else None
        if card is None or session is None or session.ended:
            return WakeSnapshot(frozenset(), 0)
        include_queued, only_from = self._queued_wake_role(card, handle)
        counts = await self._store.count_pending(
            handle, card, self._clock.now(), self._s.reoffer_max, queued_only_from=only_from
        )
        unread = {t.id for t in await self._store.working_for_handle(handle) if C.coord_unread(t) > 0}
        raw_ids = set(unread)
        if counts.own_wakeable > 0 or (include_queued and counts.queued_wakeable > 0):
            raw_ids.update(
                await self._store.wakeable_task_ids(
                    handle,
                    card,
                    self._clock.now(),
                    self._s.reoffer_max,
                    include_queued=include_queued,
                    queued_only_from=only_from,
                )
            )
        sent_pairs = await self._store.sent_unseen(handle, card)
        ids = set(raw_ids)
        ids.update(f"sent:{tid}" for tid, _ in sent_pairs)
        time_ids = raw_ids | {tid for tid, _ in sent_pairs}
        changed_at = await self._store.last_changed(time_ids) if time_ids else None
        return WakeSnapshot(
            frozenset(ids),
            counts.own_submitted + counts.queued_card + len(unread),
            changed_at,
            sent_answered=len(sent_pairs),
        )

    async def wake_pending_set(self, handle: str) -> frozenset[str]:
        """The ids of the tasks that make a wake pending for `handle` (see `wake_snapshot`)."""
        return (await self.wake_snapshot(handle)).ids

    async def held_count(self, card_id: str) -> int:
        """Held tasks waiting for a human on `card_id` (the `held_for_review` count), no bodies."""
        return await self._store.count_held_for_card(card_id)

    # ======================================================================================
    # Sender: the update counter (WS2 of Z25)
    # ======================================================================================

    async def sent_counter(self, handle: str) -> SentCounter:
        """How many tasks `handle` sent have an answer it has not read (completed, failed, rejected,
        input_required or cancelled; `a2a_get` or `a2a_wait` on the task, or cancelling it, clears
        it; a later change of state brings the task back), plus a fingerprint of the unread set (its
        (task id, version) pairs), so the announce memory can tell a NEW answer from the same one even
        when the count is unchanged: the sender read task A, then task B was answered, and the count is
        still 1. A number and a hash only: no ids, no text, no wake, and the fingerprint is never shown
        to anybody. An unknown or ended session has none."""
        card = card_of(handle)
        session = await self._dir.session(handle) if card else None
        if card is None or session is None or session.ended:
            return SentCounter(0, "")
        limit = 1000
        # Above 1000 unread answers the fingerprint covers only the first 1000 by task id; the count stays
        # exact. Acceptable: a new answer still raises the count, so only a swap, or a re-answer of an unread task, past the first 1000 goes
        # unannounced, and a session holding a thousand unread answers is not a real case.
        pairs = await self._store.sent_unseen(handle, card, limit)
        count = len(pairs) if len(pairs) < limit else await self._store.count_sent_answered(handle, card)
        digest = hashlib.sha256(";".join(f"{task_id}:{version}" for task_id, version in pairs).encode())
        return SentCounter(count, digest.hexdigest()[:16] if pairs else "")

    async def sent_tasks(self, caller: Caller, *, limit: int = 10) -> SentResult:
        """The `sent` listing of `a2a_inbox` (B16): the tasks this session sent, most recently changed first, each
        flagged `answer_unseen`. Read only: it records nothing, so only `a2a_get` and `a2a_wait` on
        a task clear its flag."""
        handle, card = await self._live_session(caller)
        if not 1 <= limit <= 50:
            raise InvalidParams("limit is 1 to 50")
        rows = await self._store.sent_rows(handle, card, limit)
        handles = {r.index.to_handle for r in rows if r.index.to_handle is not None}
        sessions_by_handle = await self._dir.sessions(handles)
        items: list[SentItem] = []
        for r in rows:
            task_view = await self._view(r.task, r.index, sessions=sessions_by_handle)
            sess = sessions_by_handle.get(r.index.to_handle) if r.index.to_handle is not None else None
            items.append(
                SentItem(
                    task=task_view,
                    sent_to=r.index.to_handle or r.index.to_card,
                    answer_unseen=r.unseen,
                    recipient=self._build_recipient_summary(caller, task_view, r.index, sess),
                )
            )
        return SentResult(items, await self._store.count_sent_answered(handle, card))

    async def _mark_seen(self, caller: Caller, task: pb.Task, index: IndexRow | None, version: int | None) -> None:
        """Record that the sender session read `task` at `version` (see `get_task`). A failure is
        logged and swallowed: the read has already succeeded."""
        if index is None or version is None or not caller.local or not caller.handle:
            return
        if not _sent_by(task, caller.handle) or index.from_principal != caller.principal:
            return
        if index.sender_seen_version is not None and index.sender_seen_version >= version:
            return
        try:
            await self._store.mark_sender_seen(task.id, version)
        except Exception as exc:  # noqa: BLE001
            log.warning("mark seen failed: %s", type(exc).__name__)

    # ======================================================================================
    # Recipient: respond
    # ======================================================================================

    async def respond(
        self,
        caller: Caller,
        task_id: str,
        state: str,
        *,
        text: str | None = None,
        artifacts: Sequence[Mapping[str, str]] = (),
    ) -> pb.Task:
        """`a2a_respond` (spec 4.9). `working` on a `SUBMITTED` task is the confirmation; any other
        state from `SUBMITTED` confirms and moves in one step. The caller must be the session the
        task is bound to, or, for an unclaimed card task, a live session of that card, which
        claims it in the same transaction. A pair not in the table is `invalid_transition`."""
        to_state = _RESPOND_STATES.get(state)
        if to_state is None:
            raise InvalidParams("state is one of working, input_required, completed, failed, rejected")
        if len(artifacts) > 8:
            raise InvalidParams("at most 8 artifacts")
        handle, card = await self._live_session(caller)
        stored = await self._store.get(task_id, caller.viewer)
        if stored is None:
            raise TaskNotFound(task_id)
        index = await self._store.get_index(task_id)
        if index is None:
            raise Forbidden("not a task of this session")
        claim = False
        if index.to_handle == handle:
            pass
        elif index.to_handle is None and index.addressing == "card" and index.to_card == card:
            if _sent_by(stored.task, handle):
                raise Forbidden("a session cannot claim a task it sent")  # B9
            claim = True
        elif index.addressing == "card" and index.to_handle is not None and index.to_card == card:
            raise AlreadyClaimed(task_id)
        else:
            raise Forbidden("the task is bound to another session")

        message = _agent_message(task_id, stored.task.context_id, text) if text else None
        if message is not None and not caller.handle_bound:
            # Anything written by a session that only named its handle is stamped, whatever the state, so the
            # administrator is told even when a text-less input_required follows an unbound note (#170 point 1).
            message.metadata.update({C.KEY: {"fromUnbound": True}})
        art = [_artifact(a) for a in artifacts]
        current = logical_state(stored.task)
        if to_state is State.WORKING and current is State.WORKING:
            return await self._progress(caller, handle, task_id, message, art)

        def extra(task: pb.Task, _was: State) -> None:
            if message is not None:
                if len(task.history) >= tunables.get().max_history:
                    raise InvalidParams(f"a task keeps at most {tunables.get().max_history} messages")
                task.history.append(message)
                task.status.message.CopyFrom(message)
            task.artifacts.extend(art)
            C.coord_set(task, unread=None)
            if to_state is State.REJECTED:
                C.coord_set(task, reason=C.REASON_RECIPIENT_DECLINED)

        values: dict[str, Any] = {"expires_at": None, "next_offer_at": None}
        if claim:
            values["to_handle"] = handle
        try:
            result = await self._transition(
                task_id,
                to=to_state,
                actor=Actor.RECIPIENT,
                who=caller.actor,
                expect_from=sources(to_state, Actor.RECIPIENT),
                viewer=caller.viewer,
                mutate=extra,
                index_update=lambda _b, _a: values,
                index_expect={"to_handle": None} if claim else None,
            )
        except InvalidTransition:
            if claim:
                # A concurrent claimer won the compare-and-swap and moved the task on, so the
                # state check failed first; a lost claim race is `already_claimed` (spec 4.9).
                after = await self._store.get_index(task_id)
                if after is not None and after.to_handle is not None and after.to_handle != handle:
                    raise AlreadyClaimed(task_id) from None
            raise
        fresh = await self._store.get_index(task_id)
        if to_state is State.INPUT_REQUIRED:
            await self._dir.set_respond_state(handle, "awaiting_human", self._clock.now())
        elif to_state is State.WORKING:
            await self._dir.set_respond_state(handle, "working", self._clock.now())
        if to_state in (State.COMPLETED, State.FAILED, State.REJECTED, State.INPUT_REQUIRED):
            await self._notify_sender(result.task, exclude=handle)
        return await self._view(result.task, fresh)

    async def _progress(
        self, caller: Caller, handle: str, task_id: str, message: pb.Message | None, art: list[pb.Artifact]
    ) -> pb.Task:
        """`working` on a `WORKING` task: a progress message, and the follow-ups are confirmed."""

        def mutate(task: pb.Task) -> None:
            if message is not None:
                if len(task.history) >= tunables.get().max_history:
                    raise InvalidParams(f"a task keeps at most {tunables.get().max_history} messages")
                task.history.append(message)
                task.status.message.CopyFrom(message)
            task.artifacts.extend(art)
            C.coord_set(task, unread=None)

        try:
            result = await self._store.transition(
                task_id, allowed_from={S.TASK_STATE_WORKING}, mutate=mutate, viewer=caller.viewer
            )
        except TransitionRefused as exc:
            raise InvalidTransition(f"task is {S.Name(exc.state)}") from None
        except StoreTaskNotFound:
            raise TaskNotFound(task_id) from None
        await self._dir.set_respond_state(handle, "working", self._clock.now())
        return await self._view(result.task, await self._store.get_index(task_id))

    async def recipient_summary(
        self, caller: Caller, task: pb.Task, index: IndexRow | None = None
    ) -> tuple[bool, dict[str, Any] | None]:
        """Return `(include_recipient, recipient_dict_or_none)` for an originator local caller."""
        if not caller.local:
            return False, None
        if index is None:
            index = await self._store.get_index(task.id)
        if not self._recipient_eligible(caller, task, index):
            return False, None
        assert index is not None
        if index.to_handle is None:
            return True, None
        sess = await self._dir.session(index.to_handle)
        return self._build_recipient_summary(caller, task, index, sess)

    @staticmethod
    def _recipient_eligible(caller: Caller, task: pb.Task, index: IndexRow | None) -> bool:
        if not caller.local or index is None or index.origin == "import":
            return False
        if caller.handle is not None and caller.handle == index.to_handle:
            return False
        if index.from_principal != caller.principal:
            return False
        sender = C.coord_get(task).get("from")
        return not (caller.handle is not None and isinstance(sender, str) and "/" in sender and sender != caller.handle)

    def _build_recipient_summary(
        self, caller: Caller, task: pb.Task, index: IndexRow | None, sess: Session | None
    ) -> tuple[bool, dict[str, Any] | None]:
        if not self._recipient_eligible(caller, task, index):
            return False, None
        assert index is not None
        if index.to_handle is None:
            return True, None

        from coordination.identity.state import display_state

        now = self._clock.now()
        ended = sess is None or sess.ended
        listening = (not ended) and self._listeners.is_listening(index.to_handle)
        if ended:
            liveness = "ended"
        elif listening:
            liveness = "listening"
        elif sess is not None and sess.active(now):
            liveness = "active"
        else:
            liveness = "registered"
        state = display_state(
            ended=ended,
            state=sess.state if sess is not None else None,
            state_at=sess.state_at if sess is not None else None,
            now=now,
        )
        card = sess.card_id if sess is not None else (card_of(index.to_handle) or index.to_card or "")
        return True, {
            "handle": sanitize_preview(index.to_handle),
            "card": sanitize_preview(card),
            "alias": None,
            "state": state,
            "state_at": sess.state_at.isoformat() if (sess is not None and sess.state_at is not None) else None,
            "liveness": liveness,
        }

    # ======================================================================================
    # Originator: cancel
    # ======================================================================================

    async def cancel_task(self, caller: Caller, task_id: str, *, reason: str | None = None) -> pb.Task:
        """`CancelTask` / `a2a_cancel` (spec 4.10): originator only; allowed on a held task, which
        it ends; a remote-peer caller without a grant for the task's card gets `CardNotAllowed`;
        a finished task is `TaskNotCancelable`."""
        if reason is not None and len(reason.encode()) > tunables.get().max_reason_bytes:
            raise InvalidParams("reason is at most 1 KiB")
        stored = await self._store.get(task_id, caller.viewer)
        if stored is None:
            raise TaskNotFound(task_id)
        index = await self._store.get_index(task_id)
        if index is None or index.from_principal != caller.principal:
            raise Forbidden("only the originator may cancel")
        await self._require_peer_card_grant(caller, index.to_card)
        if logical_state(stored.task) in TERMINAL:
            raise TaskNotCancelable(task_id)

        def extra(task: pb.Task, _was: State) -> None:
            C.coord_set(task, unread=None)
            if reason:
                task.status.message.CopyFrom(_agent_text(task.id, task.context_id, reason))

        try:
            result = await self._transition(
                task_id,
                to=State.CANCELED,
                actor=Actor.ORIGINATOR,
                who=caller.actor,
                expect_from=sources(State.CANCELED, Actor.ORIGINATOR),
                viewer=caller.viewer,
                mutate=extra,
                index_update=lambda _b, _a: {"expires_at": None, "next_offer_at": None},
            )
        except InvalidTransition:
            raise TaskNotCancelable(task_id) from None  # it finished while we were cancelling
        # WS2 of Z25: the session that cancels its own task knows it; do not count it as an answer.
        index = await self._store.get_index(task_id)
        await self._mark_seen(caller, result.task, index, version_number(result.version))
        return await self._view(result.task, index)

    # ======================================================================================
    # Admin: the only release of a hold (D10, D19)
    # ======================================================================================

    async def record_review_page(self, task_id: str, *, history_len: int, page: int, total_pages: int) -> None:
        """Record that a reviewer was shown page `page` of `total_pages` of the review/approval scope of
        `task_id` — either a held task (`State.QUARANTINED`) or a local approvable question (`State.INPUT_REQUIRED`
        with `origin == "local"`), which has `history_len` messages (#144, Z36). Called by `ReviewAdmin.show`
        only, after it built the page it returns, so a page that was not served cannot be recorded.

        It is a write of the task's metadata and nothing else (`stamp=False`: the time the hold began, the state,
        the index and the audit are untouched), made by the same compare-and-swap as every other write, so a
        concurrent view of another page is merged and not lost, and a concurrent release, approve, or follow-up
        is seen by the check inside it: a task that is neither held nor awaiting local approval is
        `UnsupportedOperation`, and one whose message count is not `history_len` is `ReviewStale`. A view
        recorded for other dimensions replaces the record instead of adding to it."""
        if (
            any(isinstance(n, bool) or not isinstance(n, int) for n in (history_len, page, total_pages))
            or history_len < 1
            or not 1 <= total_pages <= tunables.get().max_pages
            or not 1 <= page <= total_pages
        ):
            raise InvalidParams("not a page of this task")

        def mutate(t: pb.Task) -> None:
            st = logical_state(t)
            if st is not State.QUARANTINED and not (
                st is State.INPUT_REQUIRED and C.coord_get(t).get("origin") == "local"
            ):
                raise UnsupportedOperation("the task is not held or awaiting approval")
            if len(t.history) != history_len:
                raise ReviewStale("the task changed since it was shown")
            pages = set(C.review_view_pages(t, history_len, total_pages))
            pages.add(page)
            C.coord_set(t, reviewView={"historyLen": history_len, "totalPages": total_pages, "pages": sorted(pages)})

        await self._guarded_transition(
            task_id, allowed_from={S.TASK_STATE_INPUT_REQUIRED}, mutate=mutate, stamp=False
        )

    async def release_hold(self, task_id: str, *, actor: str, gate: ReleaseGate) -> pb.Task:
        """`a2a-coord review release`: `QUARANTINED` to `SUBMITTED`. This is the ONLY way a held
        task becomes `SUBMITTED`. The caller is the admin socket after a typed human decision on a
        real TTY; this layer cannot check that and takes `actor` (the human) only for the audit.

        `gate` (#144, from `ReviewAdmin.release`, which computed it from the task the human was shown) is checked
        inside the release's own compare-and-swap, so nothing can slip in between the check and the write: the
        held task must still have `gate.history_len` messages (`ReviewStale` if it was released and held again
        with more in between), and when its unreviewed content spans several pages every one must be recorded
        as viewed (`ReviewIncomplete`). Nothing is changed when either refuses. The gate is REQUIRED: there is no
        ungated release, so a new caller cannot skip the check by leaving an argument out."""
        _require_actor(actor)
        stored = await self._store.get(task_id)
        index = await self._store.get_index(task_id)
        if stored is None or index is None:
            raise TaskNotFound(task_id)
        now = self._clock.now()
        handle, next_offer = index.to_handle, None
        if index.addressing == "card":
            handle, next_offer = await self._route_card(index.to_card or "", now)
        values = {
            "hold": None,
            "released_at": now,
            "expires_at": now + timedelta(hours=self._s.submitted_ttl_h),
            "to_handle": handle,
            "next_offer_at": next_offer,
            "offer_count": 0,
            "last_offered_at": None,
        }
        result = await self._transition(
            task_id,
            to=State.SUBMITTED,
            actor=Actor.ADMIN,
            who=actor,
            expect_from={State.QUARANTINED},
            # `reviewed`: how many messages this release covered, so `review show` of a later re-hold
            # (a remote follow-up, M1) shows only what was added since.
            mutate=lambda t, _was: self._release_mutate(t, gate),
            index_update=lambda _b, _a: values,
            extra_rows=lambda: [self._audit.hold_released_row(actor=actor, task_id=task_id)],
        )
        fresh = await self._store.get_index(task_id)
        await self._notify(fresh, result.task)
        return await self._view(result.task, fresh)

    @staticmethod
    def _release_mutate(t: pb.Task, gate: ReleaseGate) -> None:
        if len(t.history) != gate.history_len:
            raise ReviewStale("the task changed since it was shown")
        seen = C.review_view_pages(t, gate.history_len, gate.total_pages)
        if gate.total_pages > 1 and len(seen) != gate.total_pages:
            raise ReviewIncomplete(f"the reviewer has viewed {len(seen)} of {gate.total_pages} pages")
        C.coord_set(t, reviewed=len(t.history), reviewView=None)

    async def deny_hold(self, task_id: str, *, actor: str) -> pb.Task:
        """`a2a-coord review deny`: `QUARANTINED` to `REJECTED`, reason `denied_by_human`. The index
        keeps `hold`, so the task stays invisible to the recipient side."""
        _require_actor(actor)
        if await self._store.get(task_id) is None:
            raise TaskNotFound(task_id)
        result = await self._transition(
            task_id,
            to=State.REJECTED,
            actor=Actor.ADMIN,
            who=actor,
            expect_from={State.QUARANTINED},
            mutate=lambda t, _was: C.coord_set(t, reason=C.REASON_DENIED, reviewView=None),
            index_update=lambda _b, _a: {"expires_at": None},
            extra_rows=lambda: [self._audit.hold_denied_row(actor=actor, task_id=task_id)],
        )
        return await self._view(result.task, await self._store.get_index(task_id))

    async def approve(
        self,
        task_id: str,
        *,
        scope: str,
        to_handle: str | None = None,
        actor: str,
        gate: ApproveGate,
    ) -> tuple[pb.Task, ApprovalRow]:
        """`a2a-coord review approve`: `INPUT_REQUIRED` to `SUBMITTED` (WS2, spec 5.3, F7, X-1)."""
        _require_actor(actor)
        if not valid_scope(scope):
            raise ApprovalRefused("invalid_scope", f"unsupported approval scope {scope!r}")
        stored = await self._store.get(task_id)
        index = await self._store.get_index(task_id)
        if stored is None or index is None:
            raise TaskNotFound(task_id)
        if index.origin != "local":
            raise ApprovalRefused("remote_task", "remote tasks cannot be approved; use review release")
        if index.hold is not None or logical_state(stored.task) is not State.INPUT_REQUIRED:
            raise ApprovalRefused("invalid_state", "task is not in INPUT_REQUIRED")
        bound_handle = index.to_handle
        if not bound_handle:
            raise ApprovalRefused("not_bound", "task has no bound session")
        if to_handle is not None and to_handle != bound_handle:
            raise ApprovalRefused("wrong_recipient", f"task is bound to {bound_handle}, not {to_handle}")
        bound_card = card_of(bound_handle) or index.to_card
        async with self._dir._engine.connect() as conn:  # noqa: SLF001
            harness = (
                await conn.execute(sa.select(cards.c.harness).where(cards.c.card_id == bound_card))
            ).scalar_one_or_none()
        if harness == "antigravity" or bound_handle.startswith("antigravity@"):
            raise ApprovalRefused("unsupported_harness", "antigravity sessions cannot be approved yet")
        try:
            body_sha256 = first_message_digest(stored.task)
        except UnapprovableTask as exc:
            raise ApprovalRefused("unapprovable", str(exc)) from None

        now = self._clock.now()
        cfg = tunables.get()
        expires_at = now + timedelta(hours=cfg.approval_ttl_h)
        max_followups = cfg.approval_max_followups
        raw_from = C.coord_get(stored.task).get("from")
        peer_handle = raw_from if (isinstance(raw_from, str) and "/" in raw_from) else None
        granted_row: ApprovalRow | None = None
        bound_epoch: int | None = None
        peer_epoch: int | None = None

        async def tx_pre(session: Any, before: pb.Task) -> None:
            nonlocal bound_epoch, peer_epoch
            # One statement, rows in handle order: the bound session and the original sender are locked together, so
            # a bind of either waits until this transaction ends and its epoch bump is seen by the predicate (#170
            # point 4). Two approvals that name each other's sessions cannot lock them in opposite orders.
            wanted = {bound_handle} if peer_handle is None else {bound_handle, peer_handle}
            locked_rows = {
                r.handle: r
                for r in (
                    await session.execute(
                        sa.select(sessions).where(sessions.c.handle.in_(wanted)).order_by(sessions.c.handle).with_for_update()
                    )
                ).all()
            }
            srow = locked_rows.get(bound_handle)
            if srow is None or srow.ended_at is not None:
                raise ApprovalRefused("session_ended", "bound session is not live")
            if srow.state != "awaiting_human":
                raise ApprovalRefused("invalid_state", "bound session is not awaiting_human")
            if not srow.bound_mcp_sid_sha256:
                raise ApprovalRefused("not_bound_since_upgrade", "bound session has no persisted Mcp-Session-Id")
            if self._is_connected is None or not self._is_connected(bound_handle, srow.bound_mcp_sid_sha256):
                raise ApprovalRefused(
                    "not_connected",
                    "the session has not reconnected since the server started or its binding expired; "
                    "wake it, let it call a2a_inbox, then approve",
                )
            if (
                len(before.history) != gate.history_len
                or srow.bound_mcp_sid_sha256 != gate.bound_mcp_sid_sha256
                or srow.bind_epoch != gate.bind_epoch
            ):
                raise ReviewStale("the task or session binding changed since it was shown")
            bound_epoch = srow.bind_epoch
            peer_row = locked_rows.get(peer_handle) if peer_handle is not None else None
            peer_epoch = peer_row.bind_epoch if peer_row is not None else None
            if gate.total_pages > 1:
                seen = C.review_view_pages(before, gate.history_len, gate.total_pages)
                if len(seen) != gate.total_pages:
                    raise ReviewIncomplete(f"the reviewer has viewed {len(seen)} of {gate.total_pages} pages")
            existing = await self._approvals.get_in(session, task_id)
            if existing is not None and existing.ended_at is None:
                raise ApprovalRefused("already_approved", "task already has an active approval")
            active_count = await self._approvals.count_active_for_session_in(session, bound_handle, now)
            if active_count >= cfg.approval_max_active_per_session:
                raise ApprovalRefused("quota", "active approval quota exceeded for bound session")

        async def tx_post(session: Any, before: pb.Task, _after: pb.Task) -> Sequence[AuditRow]:
            nonlocal granted_row
            assert bound_epoch is not None  # set by `tx_pre`, which runs first in the same transaction
            row = ApprovalRow(
                task_id=task_id,
                body_sha256=body_sha256,
                scope=scope,
                bound_handle=bound_handle,
                peer_principal=index.from_principal,
                peer_handle=peer_handle,
                origin=index.origin,
                mode="approve",
                covered_messages=len(before.history),
                covered_user_messages=sum(1 for m in before.history if m.role == pb.Role.ROLE_USER),
                approved_at=now,
                expires_at=expires_at,
                max_followups=max_followups,
                approved_by=actor,
                ended_at=None,
                end_reason=None,
                bound_epoch=bound_epoch,
                peer_epoch=peer_epoch,
            )
            await self._approvals.insert_in(session, row)
            granted_row = row
            return [
                self._audit.approval_granted_row(
                    actor=actor,
                    task_id=task_id,
                    scope=scope,
                    mode="approve",
                    bound_handle=bound_handle,
                    origin=index.origin,
                    expires_at=expires_at.isoformat(),
                )
            ]

        result = await self._transition(
            task_id,
            to=State.SUBMITTED,
            actor=Actor.ADMIN,
            who=actor,
            expect_from={State.INPUT_REQUIRED},
            index_expect={"hold": None},
            mutate=lambda t, _was: C.coord_set(
                t, reviewView=None, approvalAuditedAt=None, approvalAuditedN=None
            ),
            index_update=lambda _b, _a: {
                "offer_count": 0,
                "last_offered_at": None,
                # Offered afresh: a window to list it, as a follow-up gets (#170 point 3). `now` made the task due
                # for requeue at once, so a session that did not list within one sweep lost it to a sibling.
                "next_offer_at": (
                    now + timedelta(seconds=self._s.reoffer_after_s)
                    if index.addressing == "card" and index.to_handle is not None
                    else None
                ),
                "expires_at": now + timedelta(hours=self._s.submitted_ttl_h),
            },
            tx_pre=tx_pre,
            tx_post=tx_post,
        )
        fresh = await self._store.get_index(task_id)
        await self._notify(fresh, result.task)
        assert granted_row is not None
        return await self._view(result.task, fresh), granted_row

    async def revoke_approval(self, task_id: str, *, actor: str) -> ApprovalRow:
        """`a2a-coord review revoke`: end an active approval with `end_reason = revoked`."""
        _require_actor(actor)
        now = self._clock.now()
        async with self._dir._engine.begin() as conn:  # noqa: SLF001
            row = await self._approvals.get_in(conn, task_id)
            if row is None or row.ended_at is not None:
                raise ApprovalRefused("not_found", f"no active approval for task {task_id}", http_status=404)
            changed = await self._approvals.mark_ended_in(conn, task_id, now, "revoked")
            if not changed:
                raise ApprovalRefused("not_found", f"no active approval for task {task_id}", http_status=404)
        await self._audit.approval_ended(actor=actor, task_id=task_id, end_reason="revoked")
        return replace(row, ended_at=now, end_reason="revoked")

    async def list_approvals(self) -> list[dict[str, Any]]:
        """Read-only active approvals listing for `a2a-coord review approvals` (spec 5.5)."""
        now = self._clock.now()
        if self._approvals is None:
            return []
        rows = await self._approvals.list_active(now)
        if not rows:
            return []
        handles = {r.bound_handle for r in rows}
        sess_map = await self._dir.sessions(handles)
        out: list[dict[str, Any]] = []
        for row in rows:
            stored = await self._store.get(row.task_id)
            user_count = (
                sum(1 for m in stored.task.history if m.role == pb.Role.ROLE_USER) if stored is not None else row.covered_user_messages
            )
            sess = sess_map.get(row.bound_handle)
            from coordination.identity.state import display_state

            state = display_state(
                ended=sess is None or sess.ended,
                state=sess.state if sess is not None else None,
                state_at=sess.state_at if sess is not None else None,
                now=now,
            )
            connected = (
                sess is not None
                and not sess.ended
                and bool(sess.bound_mcp_sid_sha256)
                and self._is_connected is not None
                and self._is_connected(row.bound_handle, sess.bound_mcp_sid_sha256)
            )
            out.append(
                {
                    "task_id": row.task_id,
                    "scope": row.scope,
                    "bound_handle": sanitize_preview(row.bound_handle),
                    "alias": None,
                    "state": state,
                    "origin": row.origin,
                    "mode": row.mode,
                    "approved_at": row.approved_at.isoformat(),
                    "expires_at": row.expires_at.isoformat(),
                    "messages_after_approval": max(0, user_count - row.covered_user_messages),
                    "max_followups": row.max_followups,
                    "connected": connected,
                }
            )
        return out

    async def approval_stamp(
        self,
        task: pb.Task,
        index: IndexRow | None,
        *,
        viewer_handle: str,
        is_bound_session: bool,
        record_followup_audit: bool = False,
    ) -> tuple[dict[str, Any] | None, int | None]:
        """Evaluate live approval predicate & stamp binder rule (`R-M1`) for a delivered task."""
        if not is_bound_session or self._approvals is None:
            return None, None
        if index is None:
            index = await self._store.get_index(task.id)
        if index is None or index.to_handle != viewer_handle:
            return None, None
        row = await self._approvals.get(task.id)
        if row is None or row.ended_at is not None:
            return None, None
        if not valid_scope(row.scope):  # fail closed: a scope the code does not know has no text to show
            log.warning("approval with an unknown scope is not shown")
            return None, None
        now = self._clock.now()
        sess = await self._dir.session(row.bound_handle)
        async with self._dir._engine.connect() as conn:  # noqa: SLF001
            active_key = await has_active_key_for_principal(conn, row.peer_principal, now)
        end_reason = evaluate_live_predicate(
            row,
            task=task,
            index=index,
            session=sess,
            active_key=active_key,
            now=now,
        )
        if end_reason is not None:
            if await self._approvals.mark_ended(task.id, now, end_reason):
                await self._audit.approval_ended(actor=SYSTEM_ACTOR, task_id=task.id, end_reason=end_reason)
            return None, None
        user_count = sum(1 for m in task.history if m.role == pb.Role.ROLE_USER)
        follow_up = user_count > row.covered_user_messages
        if record_followup_audit and follow_up:
            await self._record_followup_delivered(task.id, row, user_count)
        return (
            {
                "scope": row.scope,
                # The words the administrator was shown for this scope (#170 point 2): a constant of
                # `approval/scopes.py` picked by the validated scope name, never text of a request or a message.
                "allows": scope_text(row.scope),
                "approved_by": row.approved_by,
                "mode": row.mode,
                "expires_at": row.expires_at.isoformat(),
                "follow_up": follow_up,
            },
            row.covered_user_messages,
        )

    async def _record_followup_delivered(self, task_id: str, row: ApprovalRow, user_count: int) -> None:
        cur_at = C.iso_z(row.approved_at)

        def mutate(t: pb.Task) -> None:
            block = C.coord_get(t)
            if block.get("approvalAuditedAt") != cur_at:
                prev_n = row.covered_user_messages
            else:
                prev_n = int(block.get("approvalAuditedN") or row.covered_user_messages)
            if user_count <= prev_n:
                return
            C.coord_set(t, approvalAuditedAt=cur_at, approvalAuditedN=user_count)

        def audit(before: pb.Task, after: pb.Task) -> Sequence[AuditRow]:
            b_block = C.coord_get(before)
            a_block = C.coord_get(after)
            prev_n = (
                int(b_block.get("approvalAuditedN") or row.covered_user_messages)
                if b_block.get("approvalAuditedAt") == cur_at
                else row.covered_user_messages
            )
            new_n = int(a_block.get("approvalAuditedN") or prev_n)
            return [
                self._audit.approval_followup_row(
                    actor=SYSTEM_ACTOR,
                    task_id=task_id,
                    after_approval_n=n - row.covered_user_messages,
                )
                for n in range(prev_n + 1, new_n + 1)
            ]

        try:
            await self._store.transition(
                task_id,
                allowed_from={S.TASK_STATE_SUBMITTED, S.TASK_STATE_WORKING, S.TASK_STATE_INPUT_REQUIRED},
                mutate=mutate,
                audit=audit,
                stamp=False,
            )
        except Exception as exc:  # noqa: BLE001 - read path stays resilient
            log.warning("approval_followup audit failed: %s", type(exc).__name__)

    # ======================================================================================
    # TTL sweeps
    # ======================================================================================

    async def sweep(self) -> SweepResult:
        """One pass of the TTL rules (spec 1.5, 6.2). Safe to run at any rate; each step is its own
        compare-and-swap, and a task that changed under the sweep is skipped, never forced.

        Idle sessions are ended through the bound idle ender (`IdentityService.end_idle`, Z18) so the
        end hooks fire and the audit row is written; a service built without one (a caller that
        builds the parts alone) falls back to `Directory.end_idle`, which does neither."""
        now = self._clock.now()
        idle_cutoff = now - timedelta(hours=self._s.session_idle_ttl_h)
        if self._idle_ender is not None:
            ended = len(await self._idle_ender(idle_cutoff))
        else:
            ended = await self._dir.end_idle(idle_cutoff, now)
        submitted = held = failed = 0
        for task_id, hold in await self._store.expired(now, 500):
            to_reason = C.REASON_QUARANTINE_EXPIRED if hold else C.REASON_EXPIRED
            if await self._system_transition(task_id, State.REJECTED, to_reason, expect_held=bool(hold)):
                if hold:
                    held += 1
                else:
                    submitted += 1
        cutoff = now - timedelta(hours=self._s.working_ttl_h)
        for task_id in await self._store.working_of_ended_sessions(cutoff, 500):
            if await self._system_transition(task_id, State.FAILED, C.REASON_EXPIRED, expect_held=False):
                failed += 1
        requeued = 0
        for task_id, handle in await self._store.requeue_due(now, 500):
            if await self._store.update_index(task_id, {"to_handle": None}, expect={"to_handle": handle, "hold": None}):
                requeued += 1
                stored = await self._store.get(task_id)
                await self._notify(await self._store.get_index(task_id), stored.task if stored else None)
        approvals_ended = 0
        if self._approvals is not None:
            for task_id in await self._approvals.expired_unclosed(now, 500):
                if await self._approvals.mark_ended(task_id, now, "cap"):
                    approvals_ended += 1
                    await self._audit.approval_ended(actor=SYSTEM_ACTOR, task_id=task_id, end_reason="cap")
            after: tuple[datetime, str] | None = None
            page_size = 500
            while True:
                batch = await self._approvals.list_active(now, limit=page_size, after=after)
                if not batch:
                    break
                for row in batch:
                    stored = await self._store.get(row.task_id)
                    if stored is None or logical_state(stored.task) in TERMINAL:
                        if await self._approvals.mark_ended(row.task_id, now, "task_end"):
                            approvals_ended += 1
                            await self._audit.approval_ended(actor=SYSTEM_ACTOR, task_id=row.task_id, end_reason="task_end")
                if len(batch) < page_size:
                    break
                last = batch[-1]
                after = (last.approved_at, last.task_id)
        self._limiter.forget_idle()
        return SweepResult(ended, submitted, held, failed, requeued, approvals_ended)

    async def _system_transition(self, task_id: str, to: State, reason: str, *, expect_held: bool) -> bool:
        def mutate(task: pb.Task, was: State) -> None:
            if (was is State.QUARANTINED) != expect_held:
                raise InvalidTransition("the task changed under the sweep")
            C.coord_set(task, reason=reason, unread=None)

        expect_from = {State.QUARANTINED} if expect_held else (sources(to, Actor.SYSTEM) - {State.QUARANTINED})
        try:
            await self._transition(
                task_id,
                to=to,
                actor=Actor.SYSTEM,
                who=SYSTEM_ACTOR,
                expect_from=expect_from,
                mutate=mutate,
                index_update=lambda _b, _a: {"expires_at": None, "next_offer_at": None},
            )
        except (InvalidTransition, TaskNotFound):
            return False
        return True

    async def run_forever(
        self, interval_s: float | None = None, *, sleep: Callable[[float], Any] = asyncio.sleep
    ) -> None:
        """Run `sweep` every `interval_s` seconds until cancelled. A failed pass is logged without
        task data and retried next round. `interval_s` unset: `server.sweep_interval_s`."""
        if interval_s is None:
            interval_s = tunables.get().sweep_interval_s
        while True:
            try:
                result = await self.sweep()
                if result.total:
                    log.info(
                        "sweep: %d sessions ended, %d submitted and %d held expired, %d working failed, %d requeued",
                        result.sessions_ended,
                        result.submitted_expired,
                        result.quarantine_expired,
                        result.working_failed,
                        result.requeued,
                    )
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # noqa: BLE001
                log.warning("sweep failed: %s", type(exc).__name__)
            await sleep(interval_s)

    # ======================================================================================
    # Internals
    # ======================================================================================

    async def _live_session(self, caller: Caller) -> tuple[str, str]:
        """(handle, card) of the calling session, which must be a registered, not-ended
        local-harness session."""
        if not caller.local or not caller.handle or caller.card_id is None:
            raise Forbidden("this needs a bound local session")
        session = await self._dir.session(caller.handle)
        if session is None or session.ended or session.card_id != caller.card_id:
            raise SessionNotLive(caller.handle)
        return caller.handle, caller.card_id

    def _state_row(self, who: str, task_id: str, before: pb.Task, after: pb.Task) -> AuditRow:
        return self._audit.state_transition_row(
            actor=who,
            task_id=task_id,
            from_state=AUDIT_NAME[logical_state(before)],
            to_state=AUDIT_NAME[logical_state(after)],
        )

    async def _transition(
        self,
        task_id: str,
        *,
        to: State,
        actor: Actor,
        who: str,
        expect_from: Collection[State],
        mutate: Callable[[pb.Task, State], None],
        index_update: Callable[[pb.Task, pb.Task], Mapping[str, Any]] | None = None,
        index_expect: Mapping[str, Any] | None = None,
        viewer: Any = None,
        extra_rows: Callable[[], Sequence[AuditRow]] | None = None,
        tx_pre: Callable[[Any, pb.Task], Awaitable[None]] | None = None,
        tx_post: Callable[[Any, pb.Task, pb.Task], Awaitable[Sequence[AuditRow]]] | None = None,
    ):
        """One state change, checked against the table of spec 6.2 and `expect_from` inside the
        compare-and-swap (spec F7 X-1).

        `mutate(task, was)` runs after the state, the status message and the hold marker have been
        set for the new state, with `was` the logical state the task had; it adds the rest.

        Never `to=QUARANTINED` (M1 review, minor 1): putting a task back on hold writes the hold in the
        task, the index (`hold`, `expires_at`, offers cleared) and a `hold_entered` row together, which
        only `_follow_up` does. The table of spec 6.2 keeps the three rows; this refuses them.
        """
        if to is State.QUARANTINED:
            raise InvalidTransition("a task goes back on hold only by a remote follow-up")
        expected = frozenset(expect_from)
        if not expected or not expected <= sources(to, actor):
            raise InvalidTransition(f"expect_from {[s.value for s in expected]} is not valid for {to.value} by {actor.value}")
        allowed_raw = {RAW[s] for s in expected}

        def do_mutate(task: pb.Task) -> None:
            current = logical_state(task)
            if current not in expected or not is_allowed(current, to, actor):
                raise InvalidTransition(f"{current.value} to {to.value} by {actor.value} is not allowed")
            task.status.state = RAW[to]
            task.status.ClearField("message")
            if current is State.QUARANTINED:
                C.coord_set(task, hold=None)
            mutate(task, current)

        def audit(before: pb.Task, after: pb.Task) -> Sequence[AuditRow]:
            return [self._state_row(who, task_id, before, after), *(extra_rows() if extra_rows else ())]

        try:
            return await self._store.transition(
                task_id,
                allowed_from=allowed_raw,
                mutate=do_mutate,
                viewer=viewer,
                index_update=index_update,
                index_expect=index_expect,
                audit=audit,
                tx_pre=tx_pre,
                tx_post=tx_post,
            )
        except TransitionRefused as exc:
            raise InvalidTransition(f"task is {S.Name(exc.state)}; {to.value} by {actor.value} is not allowed") from None
        except StoreTaskNotFound:
            raise TaskNotFound(task_id) from None
        except IndexConflict:
            raise AlreadyClaimed(task_id) from None

    async def _guarded_transition(self, task_id: str, **kwargs: Any):
        """`store.transition` with the store's errors turned into service errors."""
        try:
            return await self._store.transition(task_id, **kwargs)
        except TransitionRefused as exc:
            raise UnsupportedOperation(f"task is {S.Name(exc.state)}") from None
        except StoreTaskNotFound:
            raise TaskNotFound(task_id) from None

    async def _notify(self, index: IndexRow | None, task: pb.Task | None = None) -> None:
        """Tell the wake machinery work is pending. No content; a failure never fails the call.
        A queued card task wakes the newest parked listener other than the task's own sender
        (`coord.from` of `task`, B9), the same target `_queued_wake_role` computes for the wake
        endpoint, whoever made the call that led here (a follow-up, the sweep, a release)."""
        if self._notifier is None or index is None:
            return
        handle = index.to_handle
        if handle is None and index.addressing == "card" and index.to_card:
            sender = C.coord_get(task).get("from") if task is not None else None
            handle = self._listeners.newest_listening(index.to_card, exclude=sender)
        if handle is None:
            return
        try:
            await self._notifier.notify_pending(handle)
        except Exception as exc:  # noqa: BLE001
            log.warning("notify_pending failed: %s", type(exc).__name__)

    async def _notify_sender(self, task: pb.Task, *, exclude: str) -> None:
        """Z41: wake the originator when a task it sent receives an answer (`completed`, `failed`,
        `rejected`, `input_required`), unless the responder is the originator itself."""
        if self._notifier is None:
            return
        sender = C.coord_get(task).get("from")
        if not sender or sender == exclude:
            return
        try:
            await self._notifier.notify_pending(sender)
        except Exception as exc:  # noqa: BLE001
            log.warning("notify_sender failed: %s", type(exc).__name__)

    # -- views ---------------------------------------------------------------------------

    async def _view_of(self, task: pb.Task) -> pb.Task:
        return await self._view(task, await self._store.get_index(task.id))

    async def _view(
        self,
        task: pb.Task,
        index: IndexRow | None,
        *,
        sessions: Mapping[str, Session] | None = None,
    ) -> pb.Task:
        """The task as a caller sees it: the stored task plus the computed `coord` fields
        (`delivery`, `recipientListening`, `expiresAt`, `orphaned`); the internal follow-up
        counter is removed. An import task has no index row and is shown as stored."""
        out = pb.Task()
        out.CopyFrom(task)
        C.coord_set(out, unread=None, reviewed=None, reviewView=None, approvalAuditedAt=None, approvalAuditedN=None)
        if index is None:
            return out
        state = logical_state(out)
        delivery = None
        if state in (State.SUBMITTED, State.QUARANTINED):
            delivery = "queued" if index.offer_count == 0 else "offered"
        elif state in (State.WORKING, State.INPUT_REQUIRED, State.COMPLETED, State.FAILED):
            delivery = "accepted"
        listening = orphaned = None
        if state not in TERMINAL:
            if index.to_handle:
                listening = self._listeners.is_listening(index.to_handle)
            elif index.to_card:
                sender = C.coord_get(out).get("from")  # B9: the sender is not a recipient
                listening = self._listeners.newest_listening(index.to_card, exclude=sender) is not None
            if state is State.SUBMITTED and index.addressing == "handle" and index.to_handle:
                session = (
                    sessions.get(index.to_handle)
                    if sessions is not None
                    else await self._dir.session(index.to_handle)
                )
                orphaned = session is None or session.ended
        C.coord_set(
            out,
            delivery=delivery,
            recipientListening=listening,
            expiresAt=C.iso_z(index.expires_at) if index.expires_at else None,
            orphaned=True if orphaned else None,
        )
        return out


# -- message builders ---------------------------------------------------------------------


def _sent_by(task: pb.Task, handle: str) -> bool:
    """B9: `handle` is the session that sent `task` (`coord.from`, set by the server from the bound
    handle). Only ever used to keep a session away from its own card task."""
    return C.coord_get(task).get("from") == handle


def _agent_text(task_id: str, context_id: str, text: str) -> pb.Message:
    return _agent_message(task_id, context_id, text)


def _agent_message(task_id: str, context_id: str, text: str) -> pb.Message:
    msg = pb.Message(
        message_id=str(uuid.uuid4()), context_id=context_id, task_id=task_id, role=pb.Role.ROLE_AGENT
    )
    msg.parts.add(text=text)
    return msg


def _artifact(spec: Mapping[str, str]) -> pb.Artifact:
    name, text = spec.get("name"), spec.get("text")
    if not isinstance(name, str) or not isinstance(text, str) or not name:
        raise InvalidParams("an artifact needs a name and text")
    if len(text.encode()) > tunables.get().max_part_bytes:
        raise InvalidParams(f"artifact text is at most {tunables.get().max_part_bytes} bytes")
    artifact = pb.Artifact(artifact_id=str(uuid.uuid4()), name=name)
    artifact.parts.add(text=text)
    return artifact


def _require_actor(actor: str) -> None:
    if not isinstance(actor, str) or not actor.strip():
        raise InvalidParams("an admin action names its human actor")
