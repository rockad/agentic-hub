"""Admin-managed unique alias registry (Z36, WS1; spec 4.2)."""

from __future__ import annotations

import logging
import re
from collections.abc import Collection
from typing import Any

import sqlalchemy as sa
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncEngine

from coordination import tunables
from coordination.audit import AuditLog
from coordination.clock import Clock
from coordination.identity.handles import HANDLE_RE
from coordination.identity.liveness import ENDED, liveness_state
from coordination.identity.state import ENDED as STATE_ENDED
from coordination.identity.state import display_state
from coordination.service import ListenerView, NoListeners
from coordination.store.tables import alias_registry, cards, sessions

log = logging.getLogger("coordination.identity.aliases")

#: Grammar: lowercase alphanumerics plus `.`, `_`, `-`, 1..32 chars; no `/`, `~`, or `@`.
ALIAS_RE = re.compile(r"^[a-z0-9][a-z0-9._-]{0,31}$")

ERR_INVALID_ALIAS = "invalid_alias"
ERR_EXISTS = "exists"
ERR_UNKNOWN_HANDLE = "unknown_handle"
ERR_ENDED_HANDLE = "ended_handle"
ERR_WRONG_CARD = "wrong_card"
ERR_HAS_ALIAS = "has_alias"
ERR_QUOTA = "quota"
ERR_HOLDER_LIVE = "holder_live"
ERR_NOT_FOUND = "not_found"


class AliasError(Exception):
    """Refused alias operation with a constant error code."""

    def __init__(self, code: str, message: str) -> None:
        self.code = code
        self.message = message
        super().__init__(message)


def valid_alias(value: object) -> bool:
    """Return True if `value` is a syntactically valid alias (rejecting trailing newlines)."""
    return isinstance(value, str) and ALIAS_RE.fullmatch(value) is not None


class AliasRegistry:
    """Durable admin-managed alias-to-handle registry (`alias_registry`)."""

    def __init__(
        self,
        engine: AsyncEngine,
        clock: Clock,
        *,
        audit: AuditLog | None = None,
        listeners: ListenerView | None = None,
    ) -> None:
        self._engine = engine
        self._clock = clock
        self._audit = audit
        self._listeners: ListenerView = listeners if listeners is not None else NoListeners()

    @staticmethod
    def valid_alias(value: object) -> bool:
        return valid_alias(value)

    async def resolve(self, alias: str) -> str | None:
        if not valid_alias(alias):
            return None
        stmt = sa.select(alias_registry.c.handle).where(alias_registry.c.alias == alias)
        async with self._engine.connect() as conn:
            return (await conn.execute(stmt)).scalar_one_or_none()

    async def alias_of(self, handle: str) -> str | None:
        stmt = sa.select(alias_registry.c.alias).where(alias_registry.c.handle == handle)
        async with self._engine.connect() as conn:
            return (await conn.execute(stmt)).scalar_one_or_none()

    async def for_handles(self, handles: Collection[str]) -> dict[str, str]:
        if not handles:
            return {}
        stmt = sa.select(alias_registry.c.handle, alias_registry.c.alias).where(
            alias_registry.c.handle.in_(list(handles))
        )
        async with self._engine.connect() as conn:
            rows = (await conn.execute(stmt)).all()
        return {r.handle: r.alias for r in rows}

    async def list_aliases(self) -> list[dict[str, Any]]:
        now = self._clock.now()
        stmt = (
            sa.select(
                alias_registry.c.alias,
                alias_registry.c.card_id,
                alias_registry.c.handle,
                alias_registry.c.created_at,
                alias_registry.c.bound_at,
                alias_registry.c.created_by,
                sessions.c.handle.label("session_handle"),
                sessions.c.ended_at,
                sessions.c.last_seen_at,
                sessions.c.state,
                sessions.c.state_at,
            )
            .select_from(alias_registry.outerjoin(sessions, alias_registry.c.handle == sessions.c.handle))
            .order_by(alias_registry.c.alias)
        )
        async with self._engine.connect() as conn:
            rows = (await conn.execute(stmt)).all()
        out: list[dict[str, Any]] = []
        for r in rows:
            liveness, state, state_at = self._holder_status(r, now)
            out.append(
                {
                    "alias": r.alias,
                    "card_id": r.card_id,
                    "handle": r.handle,
                    "liveness": liveness,
                    "state": state,
                    "state_at": state_at,
                    "created_at": r.created_at,
                    "bound_at": r.bound_at,
                    "created_by": r.created_by,
                }
            )
        return out

    async def set_alias(
        self, alias: str, handle: str, *, actor: str, card_id: str | None = None
    ) -> dict[str, Any]:
        if not valid_alias(alias):
            raise AliasError(ERR_INVALID_ALIAS, "Invalid alias.")
        if not isinstance(handle, str) or not HANDLE_RE.match(handle):
            raise AliasError(ERR_UNKNOWN_HANDLE, "Unknown handle.")
        now = self._clock.now()
        async with self._engine.begin() as conn:
            srow = (
                await conn.execute(sa.select(sessions).where(sessions.c.handle == handle).with_for_update())
            ).one_or_none()
            if srow is None:
                raise AliasError(ERR_UNKNOWN_HANDLE, "Unknown handle.")
            if srow.ended_at is not None:
                raise AliasError(ERR_ENDED_HANDLE, "Handle has ended.")
            if card_id is not None and srow.card_id != card_id:
                raise AliasError(ERR_WRONG_CARD, "Handle belongs to another card.")
            existing_alias = (
                await conn.execute(
                    sa.select(alias_registry.c.alias)
                    .where(alias_registry.c.alias == alias)
                    .with_for_update()
                )
            ).scalar_one_or_none()
            if existing_alias is not None:
                raise AliasError(ERR_EXISTS, "Alias already exists.")
            existing_handle = (
                await conn.execute(
                    sa.select(alias_registry.c.alias)
                    .where(alias_registry.c.handle == handle)
                    .with_for_update()
                )
            ).scalar_one_or_none()
            if existing_handle is not None:
                raise AliasError(ERR_HAS_ALIAS, "Handle already has an alias.")
            await conn.execute(sa.select(cards.c.card_id).where(cards.c.card_id == srow.card_id).with_for_update())
            card_count = (
                await conn.execute(
                    sa.select(sa.func.count())
                    .select_from(alias_registry)
                    .where(alias_registry.c.card_id == srow.card_id)
                )
            ).scalar_one()
            if card_count >= tunables.get().alias_max_per_card:
                raise AliasError(ERR_QUOTA, "Alias quota exceeded for card.")
            try:
                async with conn.begin_nested():
                    await conn.execute(
                        sa.insert(alias_registry).values(
                            alias=alias,
                            card_id=srow.card_id,
                            handle=handle,
                            created_at=now,
                            bound_at=now,
                            created_by=actor,
                        )
                    )
            except IntegrityError as exc:
                raise self._classify_integrity_error(exc) from None

        if self._audit is not None:
            try:
                await self._audit.alias_registered(
                    actor=actor, alias=alias, card_id=srow.card_id, handle=handle
                )
            except Exception as exc:  # noqa: BLE001 - the alias stands; only its log line failed
                log.warning("alias_registered audit failed", extra={"fields": {"error": type(exc).__name__}})

        listening = self._listeners.is_listening(handle)
        liveness = liveness_state(ended=False, last_seen_at=srow.last_seen_at, now=now, listening=listening)
        state = display_state(ended=False, state=srow.state, state_at=srow.state_at, now=now)
        return {
            "alias": alias,
            "card_id": srow.card_id,
            "handle": handle,
            "liveness": liveness,
            "state": state,
            "state_at": srow.state_at,
            "bound_at": now,
        }

    async def rebind_alias(self, alias: str, handle: str, *, actor: str) -> dict[str, Any]:
        if not valid_alias(alias):
            raise AliasError(ERR_INVALID_ALIAS, "Invalid alias.")
        if not isinstance(handle, str) or not HANDLE_RE.match(handle):
            raise AliasError(ERR_UNKNOWN_HANDLE, "Unknown handle.")
        now = self._clock.now()
        async with self._engine.begin() as conn:
            row = (
                await conn.execute(
                    sa.select(alias_registry).where(alias_registry.c.alias == alias).with_for_update()
                )
            ).one_or_none()
            if row is None:
                raise AliasError(ERR_NOT_FOUND, "Alias not found.")
            target = (
                await conn.execute(sa.select(sessions).where(sessions.c.handle == handle).with_for_update())
            ).one_or_none()
            if target is None:
                raise AliasError(ERR_UNKNOWN_HANDLE, "Unknown handle.")
            if target.ended_at is not None:
                raise AliasError(ERR_ENDED_HANDLE, "Handle has ended.")
            if target.card_id != row.card_id:
                raise AliasError(ERR_WRONG_CARD, "Handle belongs to another card.")
            other_alias = (
                await conn.execute(
                    sa.select(alias_registry.c.alias).where(
                        alias_registry.c.handle == handle, alias_registry.c.alias != alias
                    )
                )
            ).scalar_one_or_none()
            if other_alias is not None:
                raise AliasError(ERR_HAS_ALIAS, "Handle already has an alias.")

            old_handle = row.handle
            if old_handle != handle:
                holder = (
                    await conn.execute(
                        sa.select(sessions).where(sessions.c.handle == old_handle).with_for_update()
                    )
                ).one_or_none()
            else:
                holder = target
            if holder is not None and holder.ended_at is None:
                listening = self._listeners.is_listening(holder.handle)
                stale = (not listening) and (
                    (now - holder.last_seen_at).total_seconds() > tunables.get().alias_stale_after_s
                )
                if not stale:
                    raise AliasError(ERR_HOLDER_LIVE, "Current alias holder is still live.")

            try:
                async with conn.begin_nested():
                    await conn.execute(
                        sa.update(alias_registry)
                        .where(alias_registry.c.alias == alias)
                        .values(handle=handle, bound_at=now)
                    )
            except IntegrityError as exc:
                raise self._classify_integrity_error(exc) from None

        if self._audit is not None:
            try:
                await self._audit.alias_rebound(
                    actor=actor, alias=alias, from_handle=old_handle, to_handle=handle
                )
            except Exception as exc:  # noqa: BLE001 - the rebind stands; only its log line failed
                log.warning("alias_rebound audit failed", extra={"fields": {"error": type(exc).__name__}})

        listening = self._listeners.is_listening(handle)
        liveness = liveness_state(ended=False, last_seen_at=target.last_seen_at, now=now, listening=listening)
        state = display_state(ended=False, state=target.state, state_at=target.state_at, now=now)
        return {
            "alias": alias,
            "card_id": row.card_id,
            "handle": handle,
            "previous_handle": old_handle,
            "liveness": liveness,
            "state": state,
            "state_at": target.state_at,
            "bound_at": now,
        }

    async def release_alias(self, alias: str, *, actor: str) -> dict[str, Any]:
        if not valid_alias(alias):
            raise AliasError(ERR_INVALID_ALIAS, "Invalid alias.")
        now = self._clock.now()
        async with self._engine.begin() as conn:
            row = (
                await conn.execute(
                    sa.select(alias_registry).where(alias_registry.c.alias == alias).with_for_update()
                )
            ).one_or_none()
            if row is None:
                raise AliasError(ERR_NOT_FOUND, "Alias not found.")
            holder = (
                await conn.execute(sa.select(sessions).where(sessions.c.handle == row.handle))
            ).one_or_none()
            await conn.execute(sa.delete(alias_registry).where(alias_registry.c.alias == alias))

        if self._audit is not None:
            try:
                await self._audit.alias_released(actor=actor, alias=alias, handle=row.handle)
            except Exception as exc:  # noqa: BLE001 - the release stands; only its log line failed
                log.warning("alias_released audit failed", extra={"fields": {"error": type(exc).__name__}})

        if holder is None:
            liveness, state, state_at = ENDED, STATE_ENDED, None
        else:
            ended = holder.ended_at is not None
            listening = (not ended) and self._listeners.is_listening(holder.handle)
            liveness = liveness_state(ended=ended, last_seen_at=holder.last_seen_at, now=now, listening=listening)
            state = display_state(ended=ended, state=holder.state, state_at=holder.state_at, now=now)
            state_at = holder.state_at
        return {
            "alias": alias,
            "card_id": row.card_id,
            "handle": row.handle,
            "liveness": liveness,
            "state": state,
            "state_at": state_at,
        }

    def _holder_status(self, row: Any, now: Any) -> tuple[str, str, Any]:
        if row.session_handle is None:
            return ENDED, STATE_ENDED, None
        ended = row.ended_at is not None
        listening = (not ended) and self._listeners.is_listening(row.handle)
        liveness = liveness_state(ended=ended, last_seen_at=row.last_seen_at, now=now, listening=listening)
        state = display_state(ended=ended, state=row.state, state_at=row.state_at, now=now)
        return liveness, state, row.state_at

    @staticmethod
    def _classify_integrity_error(exc: IntegrityError) -> AliasError:
        orig = getattr(exc, "orig", None)
        constraint = getattr(orig, "constraint_name", None) or ""
        msg = f"{constraint} {orig or exc}".lower()
        if "uq_alias_registry_handle" in msg or "handle" in constraint.lower():
            return AliasError(ERR_HAS_ALIAS, "Handle already has an alias.")
        return AliasError(ERR_EXISTS, "Alias already exists.")
