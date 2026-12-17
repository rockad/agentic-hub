"""Approval service helpers: active keys check and live predicate evaluation (spec 4.3)."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import TYPE_CHECKING

import sqlalchemy as sa
from a2a.types import a2a_pb2 as pb
from sqlalchemy.ext.asyncio import AsyncConnection

from coordination.approval.digest import first_message_digest
from coordination.approval.store import ApprovalRow
from coordination.store.tables import api_keys

if TYPE_CHECKING:
    from coordination.service.directory import Session
    from coordination.store.task_store import IndexRow


async def has_active_key_for_principal(
    conn: AsyncConnection, principal: str, now: datetime
) -> bool:
    if now.tzinfo is None:
        now = now.replace(tzinfo=UTC)
    if principal.startswith("peer:"):
        peer_id = principal[5:]
        where_clause = sa.and_(api_keys.c.scope == "remote-peer", api_keys.c.peer_id == peer_id)
    else:
        where_clause = sa.and_(api_keys.c.scope == "local-harness", api_keys.c.card_id == principal)

    stmt = (
        sa.select(api_keys.c.key_id)
        .where(
            where_clause,
            api_keys.c.revoked_at.is_(None),
            api_keys.c.expires_at > now,
        )
        .limit(1)
    )
    row = (await conn.execute(stmt)).first()
    return row is not None


def evaluate_live_predicate(
    row: ApprovalRow,
    *,
    task: pb.Task,
    index: IndexRow,
    session: Session | None,
    active_key: bool,
    now: datetime,
) -> str | None:
    if now.tzinfo is None:
        now = now.replace(tzinfo=UTC)

    # 1. Cap / expiration
    if now >= row.expires_at:
        return "cap"

    # 2. Task terminal
    from coordination.service.states import TERMINAL, logical_state

    try:
        log_state = logical_state(task)
        if log_state in TERMINAL:
            return "task_end"
    except Exception:  # noqa: BLE001
        return "task_end"

    # 3. Session exists and not ended
    if session is None or session.ended_at is not None:
        return "session_ended"

    # 4. Session revived or rebound after approval (F14, M-1)
    if hasattr(session, "revived_at") and session.revived_at is not None and session.revived_at > row.approved_at:
        return "rebound"
    if hasattr(session, "rebound_at") and session.rebound_at is not None and session.rebound_at > row.approved_at:
        return "rebound"

    # 5. Handle matching
    if index.to_handle != row.bound_handle:
        return "session_ended"

    # 6. Principal matching
    if index.from_principal != row.peer_principal:
        return "key_revoked"

    # 7. Active key check (R-m2)
    if not active_key:
        return "key_revoked"

    # 8. First body digest check
    try:
        digest = first_message_digest(task)
        if digest != row.body_sha256:
            return "body_mismatch"
    except Exception:  # noqa: BLE001
        return "body_mismatch"

    # 9. Max followups range check (0..50)
    if not (0 <= row.max_followups <= 50):
        return "cap"

    return None
