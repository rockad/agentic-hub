"""SQLAlchemy Core store for task approvals (spec 1.3, 4.3)."""

from __future__ import annotations

import dataclasses
from datetime import datetime

import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from coordination.store.tables import task_approvals


@dataclasses.dataclass(frozen=True)
class ApprovalRow:
    task_id: str
    body_sha256: str
    scope: str
    bound_handle: str
    peer_principal: str
    peer_handle: str | None
    origin: str
    mode: str
    covered_messages: int
    covered_user_messages: int
    approved_at: datetime
    expires_at: datetime
    max_followups: int
    approved_by: str
    ended_at: datetime | None
    end_reason: str | None
    #: #170 point 4: `sessions.bind_epoch` of the bound session, and of the original sender (None: no sender handle,
    #: or no session row), as read under the row locks of `approve`. The live predicate checks equality.
    bound_epoch: int
    peer_epoch: int | None


def _from_row(row: sa.Row | sa.RowMapping) -> ApprovalRow:
    return ApprovalRow(
        task_id=row.task_id,
        body_sha256=row.body_sha256,
        scope=row.scope,
        bound_handle=row.bound_handle,
        peer_principal=row.peer_principal,
        peer_handle=row.peer_handle,
        origin=row.origin,
        mode=row.mode,
        covered_messages=row.covered_messages,
        covered_user_messages=row.covered_user_messages,
        approved_at=row.approved_at,
        expires_at=row.expires_at,
        max_followups=row.max_followups,
        approved_by=row.approved_by,
        ended_at=row.ended_at,
        end_reason=row.end_reason,
        bound_epoch=row.bound_epoch,
        peer_epoch=row.peer_epoch,
    )


class ApprovalStore:
    def __init__(self, engine: AsyncEngine) -> None:
        self._engine = engine

    async def get(self, task_id: str) -> ApprovalRow | None:
        async with self._engine.connect() as conn:
            return await self.get_in(conn, task_id)

    async def get_in(self, conn: AsyncConnection, task_id: str) -> ApprovalRow | None:
        stmt = sa.select(task_approvals).where(task_approvals.c.task_id == task_id)
        row = (await conn.execute(stmt)).first()
        return _from_row(row) if row is not None else None

    async def insert_in(self, conn: AsyncConnection, row: ApprovalRow) -> None:
        """FIRST DELETE any prior ended row for task_id, then INSERT. NEVER update grant fields."""
        await conn.execute(
            sa.delete(task_approvals).where(
                task_approvals.c.task_id == row.task_id,
                task_approvals.c.ended_at.is_not(None),
            )
        )
        values = dataclasses.asdict(row)
        await conn.execute(sa.insert(task_approvals).values(**values))

    async def mark_ended_in(
        self, conn: AsyncConnection, task_id: str, ended_at: datetime, end_reason: str
    ) -> bool:
        stmt = (
            sa.update(task_approvals)
            .where(task_approvals.c.task_id == task_id, task_approvals.c.ended_at.is_(None))
            .values(ended_at=ended_at, end_reason=end_reason)
        )
        res = await conn.execute(stmt)
        return res.rowcount > 0

    async def mark_ended(
        self, task_id: str, ended_at: datetime, end_reason: str
    ) -> bool:
        async with self._engine.begin() as conn:
            return await self.mark_ended_in(conn, task_id, ended_at, end_reason)

    async def end_by_principal_in(
        self, conn: AsyncConnection, principal: str, ended_at: datetime, end_reason: str
    ) -> list[str]:
        stmt = (
            sa.update(task_approvals)
            .where(
                task_approvals.c.peer_principal == principal,
                task_approvals.c.ended_at.is_(None),
            )
            .values(ended_at=ended_at, end_reason=end_reason)
            .returning(task_approvals.c.task_id)
        )
        result = await conn.execute(stmt)
        await conn.commit()
        return [r[0] for r in result.all()]

    async def count_active_for_session_in(
        self, conn: AsyncConnection, bound_handle: str, now: datetime
    ) -> int:
        stmt = (
            sa.select(sa.func.count())
            .select_from(task_approvals)
            .where(
                task_approvals.c.bound_handle == bound_handle,
                task_approvals.c.ended_at.is_(None),
                task_approvals.c.expires_at > now,
            )
        )
        return int((await conn.execute(stmt)).scalar_one())

    async def list_active(
        self,
        now: datetime,
        limit: int = 200,
        *,
        after: tuple[datetime, str] | None = None,
    ) -> list[ApprovalRow]:
        stmt = (
            sa.select(task_approvals)
            .where(
                task_approvals.c.ended_at.is_(None),
                task_approvals.c.expires_at > now,
            )
            .order_by(task_approvals.c.approved_at.asc(), task_approvals.c.task_id.asc())
            .limit(limit)
        )
        if after is not None:
            after_at, after_id = after
            stmt = stmt.where(
                sa.or_(
                    task_approvals.c.approved_at > after_at,
                    sa.and_(task_approvals.c.approved_at == after_at, task_approvals.c.task_id > after_id),
                )
            )
        async with self._engine.connect() as conn:
            return [_from_row(r) for r in (await conn.execute(stmt)).all()]

    async def expired_unclosed(self, now: datetime, limit: int = 500) -> list[str]:
        stmt = (
            sa.select(task_approvals.c.task_id)
            .where(
                task_approvals.c.ended_at.is_(None),
                task_approvals.c.expires_at <= now,
            )
            .limit(limit)
        )
        async with self._engine.connect() as conn:
            return [r[0] for r in (await conn.execute(stmt)).all()]
