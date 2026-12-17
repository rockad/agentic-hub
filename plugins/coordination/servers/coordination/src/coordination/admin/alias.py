"""`a2a-coord alias list|set|rebind|release`, server side (WS1; spec 4.2, 5.1)."""

from __future__ import annotations

from collections.abc import Mapping
from datetime import datetime
from typing import Any

from coordination.admin.protocol import AdminError, alias_release_phrase
from coordination.identity.aliases import (
    ERR_INVALID_ALIAS,
    AliasError,
    AliasRegistry,
    valid_alias,
)
from coordination.text_sanitize import sanitize_preview


def _iso(value: datetime | None) -> str | None:
    return value.isoformat() if value is not None else None


def _require_str(args: Mapping[str, Any], name: str) -> str:
    value = args.get(name)
    if not isinstance(value, str) or not value:
        raise AdminError("invalid_request", f"{name} is required and must be a string")
    return value


def _serialize_entry(entry: Mapping[str, Any], *, include_previous: bool = False, include_created: bool = False) -> dict[str, Any]:
    out: dict[str, Any] = {
        "alias": sanitize_preview(str(entry["alias"])),
        "card_id": sanitize_preview(str(entry["card_id"])),
        "handle": sanitize_preview(str(entry["handle"])),
        "liveness": sanitize_preview(str(entry["liveness"])),
        "state": sanitize_preview(str(entry["state"])),
        "state_at": _iso(entry.get("state_at")),
    }
    if "bound_at" in entry:
        out["bound_at"] = _iso(entry.get("bound_at"))
    if include_previous:
        out["previous_handle"] = sanitize_preview(str(entry["previous_handle"]))
    if include_created:
        out["created_at"] = _iso(entry.get("created_at"))
        out["created_by"] = sanitize_preview(str(entry["created_by"]))
    return out


class AliasAdmin:
    """Admin-socket handlers for `alias.*` commands."""

    def __init__(self, registry: AliasRegistry) -> None:
        self._registry = registry

    async def list_aliases(self, _args: Mapping[str, Any], _actor: str) -> dict[str, Any]:
        rows = await self._registry.list_aliases()
        return {"aliases": [_serialize_entry(row, include_created=True) for row in rows]}

    async def set_alias(self, args: Mapping[str, Any], actor: str) -> dict[str, Any]:
        alias = _require_str(args, "alias")
        handle = _require_str(args, "handle")
        try:
            res = await self._registry.set_alias(alias, handle, actor=actor)
        except AliasError as exc:
            raise AdminError(exc.code, exc.message) from None
        return _serialize_entry(res)

    async def rebind_alias(self, args: Mapping[str, Any], actor: str) -> dict[str, Any]:
        alias = _require_str(args, "alias")
        handle = _require_str(args, "handle")
        try:
            res = await self._registry.rebind_alias(alias, handle, actor=actor)
        except AliasError as exc:
            raise AdminError(exc.code, exc.message) from None
        return _serialize_entry(res, include_previous=True)

    async def release_alias(self, args: Mapping[str, Any], actor: str) -> dict[str, Any]:
        alias = _require_str(args, "alias")
        if not valid_alias(alias):
            raise AdminError(ERR_INVALID_ALIAS, "Invalid alias.")
        if args.get("phrase") != alias_release_phrase(alias):
            raise AdminError("refused", "the typed phrase does not match; nothing was released")
        try:
            res = await self._registry.release_alias(alias, actor=actor)
        except AliasError as exc:
            raise AdminError(exc.code, exc.message) from None
        out = _serialize_entry(res)
        out["released"] = True
        return out
