"""Sessions and cards, as the state machine reads them (tables `sessions` and `cards`, spec 1.3).

Reads, plus the one write the TTL sweep owns: marking an idle session ended. Registering sessions
and loading the cards file belong to S1-ID and S1-AUTH; this module never inserts either.

Liveness (spec 5.5): `ended` when `ended_at` is set; `active` when not ended and `last_seen_at` is
within `server.active_window_min` minutes (15 by default); `listening` is the in-memory `ListenerView`,
not stored.
"""

from __future__ import annotations

from collections.abc import Collection
from dataclasses import dataclass
from datetime import datetime, timedelta

import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncEngine

from coordination import tunables
from coordination.store.tables import cards, sessions


def active_window() -> timedelta:
    """A session with an authenticated call inside this window is `active` (spec 5.5) [design]:
    `server.active_window_min` minutes (15 by default)."""
    return timedelta(minutes=tunables.get().active_window_min)


@dataclass(frozen=True)
class Session:
    handle: str
    card_id: str
    registered_at: datetime
    last_seen_at: datetime
    ended_at: datetime | None
    #: AW1 (Z23): when the session first parked an opt-in listener; None if it never did or turned it off.
    wake_opted_in: datetime | None = None
    state: str | None = None
    state_at: datetime | None = None
    revived_at: datetime | None = None
    rebound_at: datetime | None = None
    bound_mcp_sid_sha256: str | None = None
    #: #170 point 4: the bind counter the approval predicate compares (see `sessions.bind_epoch`).
    bind_epoch: int = 0

    @property
    def ended(self) -> bool:
        return self.ended_at is not None

    def active(self, now: datetime) -> bool:
        return self.ended_at is None and now - self.last_seen_at <= active_window()


class Directory:
    def __init__(self, engine: AsyncEngine) -> None:
        self._engine = engine

    async def card_exists(self, card_id: str) -> bool:
        async with self._engine.connect() as conn:
            return (await conn.execute(sa.select(cards.c.card_id).where(cards.c.card_id == card_id))).first() is not None

    async def session(self, handle: str) -> Session | None:
        async with self._engine.connect() as conn:
            row = (await conn.execute(sa.select(sessions).where(sessions.c.handle == handle))).one_or_none()
        return _session(row) if row is not None else None

    async def sessions(self, handles: Collection[str]) -> dict[str, Session]:
        if not handles:
            return {}
        async with self._engine.connect() as conn:
            rows = (await conn.execute(sa.select(sessions).where(sessions.c.handle.in_(list(handles))))).all()
        return {r.handle: _session(r) for r in rows}

    async def newest_active(self, card_id: str, now: datetime, *, exclude: str | None = None) -> Session | None:
        """The newest registered `active` session under the card (the D29 second choice), other
        than `exclude` (B9: the sender of a card task is never its recipient)."""
        stmt = (
            sa.select(sessions)
            .where(
                sessions.c.card_id == card_id,
                sessions.c.ended_at.is_(None),
                sessions.c.last_seen_at >= now - active_window(),
            )
            .order_by(sessions.c.registered_at.desc(), sessions.c.handle)
            .limit(1)
        )
        if exclude is not None:
            stmt = stmt.where(sessions.c.handle != exclude)
        async with self._engine.connect() as conn:
            row = (await conn.execute(stmt)).one_or_none()
        return _session(row) if row is not None else None

    async def end_idle(self, last_seen_before: datetime, now: datetime) -> int:
        """Mark sessions with no call since `last_seen_before` as ended (`server.session_idle_ttl_h`)."""
        stmt = (
            sa.update(sessions)
            .where(sessions.c.ended_at.is_(None), sessions.c.last_seen_at < last_seen_before)
            .values(ended_at=now)
        )
        async with self._engine.begin() as conn:
            return (await conn.execute(stmt)).rowcount

    async def set_respond_state(self, handle: str, new_state: str, now: datetime) -> bool:
        """Update session state from `a2a_respond` (`awaiting_human` or `working`)."""
        if new_state == "awaiting_human":
            stmt = (
                sa.update(sessions)
                .where(
                    sessions.c.handle == handle,
                    sessions.c.ended_at.is_(None),
                    sessions.c.state.is_distinct_from("awaiting_human"),
                )
                .values(state="awaiting_human", state_at=now)
            )
        elif new_state == "working":
            stmt = (
                sa.update(sessions)
                .where(
                    sessions.c.handle == handle,
                    sessions.c.ended_at.is_(None),
                    sa.or_(sessions.c.state.is_(None), sessions.c.state.in_(("idle", "awaiting_human"))),
                )
                .values(state="working", state_at=now)
            )
        else:
            return False
        async with self._engine.begin() as conn:
            result = await conn.execute(stmt)
        return bool(result.rowcount)


def _session(row: sa.Row) -> Session:
    return Session(
        handle=row.handle,
        card_id=row.card_id,
        registered_at=row.registered_at,
        last_seen_at=row.last_seen_at,
        ended_at=row.ended_at,
        wake_opted_in=row.wake_opted_in,
        state=row.state,
        state_at=row.state_at,
        revived_at=getattr(row, "revived_at", None),
        rebound_at=getattr(row, "rebound_at", None),
        bound_mcp_sid_sha256=getattr(row, "bound_mcp_sid_sha256", None),
        bind_epoch=getattr(row, "bind_epoch", 0),
    )
