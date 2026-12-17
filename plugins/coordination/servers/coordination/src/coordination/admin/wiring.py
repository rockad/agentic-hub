"""`build_admin`: the admin plane wired for one server process (S1-ADMIN).

`coordination.app.build_server_app` calls it and starts the socket with the app's lifespan. Revoking
a key drops its MCP sessions (S1-MCP's `McpSessions.drop_key`); the parked-listener hook is
registered by S1-WAKE on `server.hooks`, and `listener_count` is likewise WAKE's, for `status`.
"""

from __future__ import annotations

from collections.abc import Callable

from sqlalchemy.ext.asyncio import AsyncEngine

from coordination.a2a.cards import CardRegistry
from coordination.admin.alias import AliasAdmin
from coordination.admin.hooks import RevokeHooks
from coordination.admin.keyadmin import KeyAdmin
from coordination.admin.keystore import KeyAdminStore, SqlKeyAdminStore
from coordination.admin.ops import AdminOps
from coordination.admin.review import ReviewAdmin
from coordination.admin.server import AdminServer
from coordination.admin.status import StatusAdmin
from coordination.approval import ApprovalStore, has_active_key_for_principal
from coordination.audit import SYSTEM_ACTOR, AuditLog
from coordination.clock import Clock
from coordination.config import Config
from coordination.identity.aliases import AliasRegistry
from coordination.mcp import McpEndpoint
from coordination.service import CoordinationService, Directory, ListenerView
from coordination.store.task_store import CoordTaskStore


def build_admin(
    config: Config,
    clock: Clock,
    engine: AsyncEngine,
    service: CoordinationService,
    task_store: CoordTaskStore,
    audit: AuditLog,
    directory: Directory,
    registry: CardRegistry,
    *,
    keys: KeyAdminStore | None = None,
    mcp: McpEndpoint | None = None,
    listener_count: Callable[[], int] | None = None,
    rate_limiter: object | None = None,
    guess_counter: object | None = None,
    public_listener_bind: Callable[[], str | None] | None = None,
    aliases: AliasRegistry | None = None,
    listeners: ListenerView | None = None,
) -> AdminServer:
    """The admin socket for one server process. Revoking a key drops its MCP sessions (S1-MCP's
    `McpSessions.drop_key`); the parked-listener hook is registered by S1-WAKE on
    `server.hooks`. `listener_count` is likewise WAKE's, for `status`.

    `expose check` measures what it is given (m2): `service` is its quarantine probe, and
    `rate_limiter`, `guess_counter` and `public_listener_bind` are the objects the server was built
    with, the SAME ones the middleware and the listener use. `None` means not installed, which the
    check reports as FAIL; there is no value that makes an item pass by itself."""
    keys = keys if keys is not None else SqlKeyAdminStore(engine)
    approvals = ApprovalStore(engine)

    async def _drop_approvals(key_id: str) -> int:
        rec = await keys.get(key_id)
        if rec is None:
            return 0
        if rec.scope == "remote-peer" and rec.peer_id:
            principal = f"peer:{rec.peer_id}"
        elif rec.scope == "local-harness" and rec.card_id:
            principal = rec.card_id
        else:
            return 0
        now = clock.now()
        async with engine.connect() as conn:
            if await has_active_key_for_principal(conn, principal, now):
                return 0
            ended = await approvals.end_by_principal_in(conn, principal, now, "key_revoked")
        for task_id in ended:
            await audit.approval_ended(actor=SYSTEM_ACTOR, task_id=task_id, end_reason="key_revoked")
        return len(ended)

    hooks = RevokeHooks()
    if mcp is not None:
        hooks.register("mcp", mcp.sessions.drop_key)
    hooks.register("approvals", _drop_approvals)
    key_admin = KeyAdmin(config, clock, keys, audit, hooks, directory.card_exists)
    alias_registry = aliases if aliases is not None else AliasRegistry(engine, clock, audit=audit, listeners=listeners)
    review = ReviewAdmin(
        service,
        task_store,
        engine=engine,
        clock=clock,
        aliases=alias_registry,
        is_connected=(mcp.sessions.has_bound_session if mcp is not None else None),
    )
    status = StatusAdmin(
        config,
        clock,
        engine,
        keys,
        registry,
        mcp_session_count=(lambda: len(mcp.sessions)) if mcp is not None else None,
        listener_count=listener_count,
        quarantine_probe=service,
        rate_limiter=rate_limiter,
        guess_counter=guess_counter,
        public_listener_bind=public_listener_bind,
    )
    alias_admin = AliasAdmin(alias_registry)
    return AdminServer(
        config.admin_socket,
        AdminOps(key_admin, review, status, alias_admin),
        hooks,
        read_timeout_s=config.admin_read_timeout_s,
    )


__all__ = ["build_admin"]
