"""ASGI application entry point. Serves `/healthz`; later streams mount routers here.

`main` checks that the database answers (S1-PG) before it serves. `create_app` does not touch it.

S1-OBS adds, here:

- the `Authorization` redaction middleware, outermost, so no later layer or log line sees the
  header value (`coordination.logging.middleware`);
- `POST /status`, registered only when `server.status_enabled` (spec 3.6). It answers with the
  `dump_age_h` field and fails closed (401) until an authorizer is installed. The status
  intake itself (body schema, `status_runs`) is a later stream, so no body is read or stored.

S1-AUTH adds, here:

- the access-control middleware (`coordination.auth.middleware`), second in the list, right
  behind the redaction, when `create_app` is given a `key_store`. Without a key store no
  middleware is installed and the app serves what it always served (tests, and any caller that
  builds an app only to probe a handler). `main` always passes one, so the running server
  authenticates every request but `/healthz` and the public root card;
- the real `/status` authorizer: the caller's key must have the `status-client` scope;
- the start-up checks of spec 1.6 in `main`, as one call (`coordination.auth.startup`).

S1-MCP adds, here:

- `/mcp`, the streamable-HTTP MCP app (`coordination.mcp`), mounted as one more route of this
  Starlette app, so the same redaction and access-control middleware runs in front of it. It is
  only mounted when `create_app` is given an `mcp` endpoint; a bare `create_app` serves what it
  always served. `main` builds one over the service layer (`build_server_app`);
- the wiring `build_server_app` needed for that: the SQL audit store (so the service and the
  middleware write the `audit` table, which S1-AUTH's doc listed as not wired) and the S1-STATE
  `CoordinationService`. The service's TTL sweep loop is not started here: neither stream owns it.

S1-A2A adds, here:

- `/a2a/v1` (JSON-RPC and REST) and the Agent Cards (`coordination.a2a`): the root front-desk card
  (public), `/agents/<card>/.well-known/agent-card.json` (any valid key), and the 11 operations
  over the same service layer `/mcp` uses. Routes are only added when `create_app` is given an
  `a2a` endpoint; `main` builds one in `build_server_app`, which also writes the cards file into
  the `cards` table when the app starts (the service layer reads that table).

S1-ADMIN adds, here (wiring only; the admin plane is `coordination.admin`):

- the admin socket (`A2A_ADMIN_SOCKET`, mode 0600, an `AF_UNIX` listener and nothing else). It is
  not an HTTP route and has no scope: `create_app` takes an `admin` server only to keep it on
  `app.state.admin`, where S1-WAKE reaches `admin.hooks` to register what a key revocation must
  close. `main` builds it in `build_server_app`, whose lifespan starts and stops it. A socket that
  cannot be opened stops the server from starting.

S1-ID adds, here (wiring only; the identity code is `coordination.identity`):

- `POST /sessions`, `GET /sessions` and `POST /sessions/end` (spec 3.5), added only when
  `create_app` is given an `identity` service; `main` passes the one `/mcp` uses, so the tools and
  the routes share one registry. `app.state.identity.end_hooks` is where S1-WAKE registers
  what closes a parked listener with `410` when a session ends.

S1-WAKE adds, here (wiring only; the wake path is `coordination.wake`):

- `POST /wake/listen` and `GET|POST /wake/pending` (spec 7), added only when `create_app` is given a
  `wake` service. `main` builds one in `build_server_app` and wires it three ways: the listener
  table is the `ListenerView` of the task service, the MCP tools, `GET /sessions` and the A2A
  session lister; the wake service is the task service's `notifier` and the MCP tools' wake
  confirmation; and its table closes parked listeners on a key revocation (`403`, the admin revoke
  hook), on a session end (`410`, the identity end hook) and at shutdown (`503`, `Retry-After: 5`).
  The same table's size is the `listeners.parked` figure of the admin `status`.
- Shutdown: the app's lifespan answers parked listeners `503` as it stops, and `main` runs uvicorn
  through `WakeShutdownServer`, which does the same the moment SIGTERM arrives (uvicorn would
  otherwise wait for the parked requests to finish before it runs the lifespan shutdown).

Z18 adds, here: the lifespan starts the TTL sweep (`CoordinationService.run_forever`) and stops it
first on shutdown; the sweep ends idle sessions through `IdentityService.end_idle`, bound with
`service.bind_idle_ender`."""

from __future__ import annotations

import contextlib
import logging
import sys
from collections.abc import AsyncIterator, Awaitable, Callable

from starlette.applications import Starlette
from starlette.middleware import Middleware
from starlette.requests import Request
from starlette.responses import JSONResponse, Response
from starlette.routing import Route
from starlette.types import ASGIApp, Lifespan, Receive, Scope, Send

from coordination import tunables
from coordination.a2a import A2AEndpoint
from coordination.admin.server import AdminServer
from coordination.audit import AuditLog
from coordination.auth.middleware import (
    RAW_PEER_KEY,
    AccessControlMiddleware,
    IdentitySource,
    RateLimiter,
    principal_from_scope,
)
from coordination.auth.records import STATUS_CLIENT
from coordination.auth.store import ApiKeyStore
from coordination.backup_status import is_stale, status_fields
from coordination.clock import Clock, SystemClock
from coordination.config import Config, load
from coordination.identity import IdentityService, SessionsEndpoint
from coordination.logging import AuthorizationRedactionMiddleware, configure_logging
from coordination.mcp import McpEndpoint
from coordination.wake.routes import WakeEndpoint
from coordination.wake.service import WakeService

logger = logging.getLogger("coordination.app")

#: Exactly one worker is a requirement (spec 1.1): listeners and rate counters live in memory.
#: `main` hands this to uvicorn and to the start-up check, so the two cannot disagree.
WORKERS = 1

#: Decides whether a `/status` caller may use the endpoint (a `status-client` API key, spec 3.6).
#: With a key store, `create_app` installs `status_client_authorizer`; without an authorizer
#: `/status` answers 401 to everybody.
StatusAuthorizer = Callable[[Request], Awaitable[bool]]


async def status_client_authorizer(request: Request) -> bool:
    """True if the access-control middleware accepted a key with the `status-client` scope."""
    principal = principal_from_scope(request.scope)
    return principal is not None and principal.scope == STATUS_CLIENT


def _problem(status: int, title: str, detail: str, headers: dict[str, str] | None = None) -> Response:
    """`application/problem+json` (RFC 9457), the error shape of spec 2.1."""
    response = JSONResponse(
        {"type": "about:blank", "title": title, "status": status, "detail": detail},
        status_code=status,
        media_type="application/problem+json",
    )
    response.headers.update(headers or {})
    return response


async def healthz(request: Request) -> JSONResponse:
    """Unauthenticated, no Host check, returns `{"ok":true}` and nothing else (spec 3.7)."""
    return JSONResponse({"ok": True})


async def status(request: Request) -> Response:
    """`POST /status`: today only the `dump_age_h` field of the response (spec 3.6)."""
    authorizer: StatusAuthorizer | None = request.app.state.status_authorizer
    if authorizer is None or not await authorizer(request):
        return _problem(
            401,
            "Unauthorized",
            "Authentication required.",
            {"WWW-Authenticate": "Bearer", "Cache-Control": "no-store"},
        )
    config: Config = request.app.state.config
    clock: Clock = request.app.state.clock
    fields = status_fields(config.dump_last_ok_file, clock.now())
    if is_stale(fields["dump_age_h"], config.stale_dump_after_h):
        logger.warning(
            "database dump is stale",
            extra={"fields": {"dump_age_h": fields["dump_age_h"], "stale_after_h": config.stale_dump_after_h}},
        )
    return JSONResponse(fields, headers={"Cache-Control": "no-store"})


def create_app(
    config: Config | None = None,
    *,
    clock: Clock | None = None,
    audit: AuditLog | None = None,
    status_authorizer: StatusAuthorizer | None = None,
    key_store: ApiKeyStore | None = None,
    rate_limiter: RateLimiter | None = None,
    identity_source: IdentitySource | None = None,
    mcp: McpEndpoint | None = None,
    a2a: A2AEndpoint | None = None,
    admin: AdminServer | None = None,
    identity: IdentityService | None = None,
    wake: WakeService | None = None,
    lifespan: Lifespan[Starlette] | None = None,
) -> Starlette:
    config = config if config is not None else load()
    tunables.install(config)
    clock = clock if clock is not None else SystemClock()
    routes = [Route("/healthz", healthz, methods=["GET"])]
    if config.status_enabled:
        routes.append(Route("/status", status, methods=["POST"]))
    if mcp is not None:
        # The ASGI app of `/mcp` as a route, not a `Mount`: a `Mount("/mcp")` answered 307 and then
        # 404 in the SP5 D12 spike. The scope check (`local-harness` only) is in the middleware.
        routes.append(Route("/mcp", mcp, methods=["GET", "POST", "DELETE"]))
    if a2a is not None:
        routes.extend(a2a.routes())
    if identity is not None:
        routes.extend(SessionsEndpoint(identity).routes())  # `/sessions` and `/sessions/end`, local-harness only
    if wake is not None:
        routes.extend(WakeEndpoint(wake, round_s=config.wake_round_s).routes())  # `/wake/*`, local-harness only
    # First in the list = outermost: the redaction runs before every other layer, the access
    # control included, so the access control only ever sees the masked header and the Credential.
    middleware = [Middleware(AuthorizationRedactionMiddleware)]
    if key_store is not None:
        middleware.append(
            Middleware(
                AccessControlMiddleware,
                config=config,
                keys=key_store,
                clock=clock,
                audit=audit,
                rate_limiter=rate_limiter,
                identity_source=identity_source,
            )
        )
        if status_authorizer is None:
            status_authorizer = status_client_authorizer
    app = Starlette(routes=routes, middleware=middleware, lifespan=lifespan)
    app.state.config = config
    app.state.clock = clock
    app.state.audit = audit  # None until a store that implements append_audit is wired in
    app.state.status_authorizer = status_authorizer
    app.state.a2a = a2a
    app.state.mcp = mcp  # S1-ADMIN reaches `mcp.sessions.drop_key` through it when it revokes a key
    app.state.admin = admin  # not a route: the Unix socket, started by `build_server_app`'s lifespan
    app.state.identity = identity  # `build_server_app` registers `identity.end_hooks.register("wake", ...)`
    app.state.wake = wake
    return app


def build_server_app(
    config: Config,
    *,
    clock: Clock | None = None,
    wake_recheck_s: float | None = None,
    sweep_interval_s: float | None = None,
) -> Starlette:
    """The app `main` serves: `create_app` with the Postgres-backed key store, so every request
    but `/healthz` and the public root card is authenticated. The engine connects on first use
    and is disposed when the app shuts down. `clock`, `wake_recheck_s` and `sweep_interval_s` exist
    so a test can run the real wiring against a hand-moved clock, a short wake re-check and a short
    sweep interval; `main` passes none of them.

    The lifespan runs the TTL sweep (`CoordinationService.run_forever`, every 60 s unless
    `sweep_interval_s` says otherwise) and stops it first on shutdown (Z18). The sweep ends idle
    sessions through `IdentityService.end_idle`, so the end hooks fire and the audit row is written."""
    import asyncio

    # The parts below read their limits at construction (and some at use), so the config is installed before
    # the first of them is built; `create_app` below installs the same object again.
    tunables.install(config)

    from coordination.a2a import build_a2a, load_cards_or_empty, sync_cards
    from coordination.admin.keystore import SqlKeyAdminStore
    from coordination.admin.wiring import build_admin
    from coordination.audit import SqlAuditStore
    from coordination.identity import IdentityService, SessionRegistry
    from coordination.mcp import build_endpoint
    from coordination.service import CoordinationService, Directory, ServiceSettings
    from coordination.store.engine import make_engine
    from coordination.store.task_store import CoordTaskStore
    from coordination.wake.build import build_wake

    engine = make_engine(config)
    clock = clock if clock is not None else SystemClock()
    audit = AuditLog(SqlAuditStore(engine), clock, auth_failure_window_s=config.auth_failure_window_s)
    task_store = CoordTaskStore(engine, clock=clock)
    directory = Directory(engine)
    # S1-WAKE: one registry and one listener table for everybody. The table is the `ListenerView`
    # of the task service, the identity service (`GET /sessions`), the MCP tools and the A2A
    # session lister; the wake service is the task service's notifier (spec 7.4) and the MCP
    # tools' wake confirmation (spec 7.5).
    registry = SessionRegistry(engine, clock)
    wake = build_wake(
        config, engine, clock, registry, audit=audit, **({} if wake_recheck_s is None else {"recheck_s": wake_recheck_s})
    )
    table = wake.table
    service = CoordinationService(
        task_store, directory, audit, clock, ServiceSettings.from_config(config), listeners=table, notifier=wake
    )
    wake.bind(service)
    identity = IdentityService(registry, clock, audit=audit, listeners=table, pending=service.pending_count)
    # Z18: the sweep ends idle sessions by name through the identity service (end hooks, the
    # `session_ended` audit row), not through `Directory.end_idle`, which does neither.
    service.bind_idle_ender(identity.end_idle)
    mcp = build_endpoint(
        config, service, engine, clock, audit=audit, listeners=table, identity=identity, confirm=wake.confirm
    )
    service.bind_is_connected(mcp.sessions.has_bound_session)
    cards = load_cards_or_empty(config.cards_file)
    a2a = build_a2a(config, service, task_store, directory, engine, clock, registry=cards, listeners=table)
    keys = SqlKeyAdminStore(engine)  # the S1-AUTH store, plus list and rotate for the admin commands
    # What `expose check` measures (m2) is what is built here, so each is one variable that goes to BOTH the
    # thing that uses it and the check. None is "not installed", and the check then FAILs, as it should at
    # s1: the per-key limiter (S3-LIMITS), the handle guess counter and the 8121 listener (S2-LISTEN) are not
    # built. Whoever installs one passes the real object or bind here, and the item flips by itself.
    rate_limiter: RateLimiter | None = None
    guess_counter: object | None = None
    public_listener_bind: Callable[[], str | None] | None = None
    admin = build_admin(
        config, clock, engine, service, task_store, audit, directory, cards,
        keys=keys, mcp=mcp, listener_count=table.count,
        rate_limiter=rate_limiter, guess_counter=guess_counter, public_listener_bind=public_listener_bind,
        listeners=table,
    )  # fmt: skip
    # The two hand-overs to S1-WAKE (admin.md section 6, identity.md section 6): a revoked key's
    # parked listeners are answered `403`, an ended session's `410`.
    admin.hooks.register("wake", table.close_key)
    identity.end_hooks.register("wake", table.close_session)

    @contextlib.asynccontextmanager
    async def lifespan(app: Starlette) -> AsyncIterator[None]:
        started = False
        sweep: asyncio.Task[None] | None = None
        try:
            # The service layer reads the `cards` table to decide whether a card exists; the cards
            # file is its source (spec 1.3). Written here, not at import, so building the app
            # never touches the database.
            await sync_cards(engine, cards)
            # The admin socket opens only after the cards are in the table, because `key create`
            # checks them. If it cannot open, the exception stops the server: no fallback.
            await admin.start()
            started = True
            # The TTL sweep (spec 1.5, 6.2; Z18). A failed pass is logged and retried by
            # `run_forever`; only cancellation ends it.
            sweep = asyncio.create_task(
                service.run_forever(**({} if sweep_interval_s is None else {"interval_s": sweep_interval_s})),
                name="coordination-sweep",
            )
            yield
        finally:
            # The sweep stops first: it uses the engine and may end sessions (and so close
            # listeners), which must not race the shutdown below.
            if sweep is not None:
                sweep.cancel()
                with contextlib.suppress(asyncio.CancelledError):
                    await sweep
            # Parked listeners are answered `503` with `Retry-After` (`server.wake_shutdown_retry_after_s`) before the engine goes.
            # `WakeShutdownServer` already did this at SIGTERM; this covers every other way the
            # lifespan ends (a test, a programmatic stop).
            table.begin_shutdown()
            if started:
                await admin.stop()
            await engine.dispose()

    app = create_app(
        config,
        clock=clock,
        audit=audit,
        key_store=keys,
        mcp=mcp,
        a2a=a2a,
        admin=admin,
        identity=identity,  # the service the `/mcp` tools use, so the routes and the tools share one registry
        wake=wake,
        rate_limiter=rate_limiter,
        lifespan=lifespan,
    )
    app.state.engine = engine  # so a test that does not run the lifespan can dispose it
    app.state.service = service  # the task service the bindings share (tests send through it)
    return app


class _RawPeerMiddleware:
    """Preserves the raw TCP peer `scope["client"]` before uvicorn's `ProxyHeadersMiddleware`
    rewrites `scope["client"]` from `X-Forwarded-For`, so `is_trusted_peer` checks the real TCP
    connection rather than a forwarded header value."""

    def __init__(self, app: ASGIApp) -> None:
        self._app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] in ("http", "websocket"):
            scope = {**scope, RAW_PEER_KEY: scope.get("client")}
        await self._app(scope, receive, send)


def make_server(app: Starlette, uvicorn_config):
    """A uvicorn `Server` that answers parked wake listeners `503` (`Retry-After`, `server.wake_shutdown_retry_after_s`) the moment
    SIGTERM or SIGINT arrives (spec 7.2, S1-WAKE).

    uvicorn runs the lifespan shutdown only after every open request has finished, and a parked
    `/wake/listen` request lasts up to 900 s, so without this the listeners would be cut off at
    the graceful-shutdown timeout instead of being told to back off. The table also refuses new
    listeners from then on."""
    import asyncio

    import uvicorn

    wake: WakeService | None = getattr(app.state, "wake", None)

    class WakeShutdownServer(uvicorn.Server):
        loop: asyncio.AbstractEventLoop | None = None

        async def startup(self, sockets=None):  # type: ignore[no-untyped-def]
            self.loop = asyncio.get_running_loop()
            if self.config.loaded and self.config.proxy_headers:
                self.config.loaded_app = _RawPeerMiddleware(self.config.loaded_app)
            await super().startup(sockets=sockets)

        def handle_exit(self, sig, frame):  # type: ignore[no-untyped-def]
            if wake is not None:
                if self.loop is not None and not self.loop.is_closed():
                    # Thread-safe, and it wakes the loop whichever thread the handler runs on.
                    self.loop.call_soon_threadsafe(wake.table.begin_shutdown)
                else:
                    wake.table.begin_shutdown()
            super().handle_exit(sig, frame)

    return WakeShutdownServer(uvicorn_config)


def log_pepper_source(config: Config) -> None:
    """One line at start: where the key pepper came from. The plain variable is deprecated for one release
    (S-d); the value is never in the line."""
    if config.key_pepper_source == "env":
        logging.getLogger(__name__).warning(
            "A2A_KEY_PEPPER is deprecated and will be removed: it is visible in the container environment. "
            "Put the pepper in a secret file and set A2A_KEY_PEPPER_FILE."
        )
    elif config.key_pepper_source == "file":
        logging.getLogger(__name__).info("key pepper read from A2A_KEY_PEPPER_FILE")


def uvicorn_config(app: Starlette, config: Config, host: str, port: int):  # type: ignore[no-untyped-def]
    """The uvicorn config `main` serves with. `proxy_headers` is OFF unless `server.trusted_proxy_ips` names
    peers, and then only those peers are believed (m6, 2026-11-29 review). uvicorn's own default trusts
    `X-Forwarded-For` from 127.0.0.1, so any loopback request could choose the client address that
    `scope["client"]` carries to the rate limit, the audit actor and the trusted-peer check. The key
    keeps its documented meaning ("peers whose `X-Forwarded-*` headers are honoured"); this does not widen it.
    `log_config=None`: uvicorn's loggers propagate to the redacting JSON handler set up in `main`."""
    import uvicorn

    trusted = config.trusted_proxy_ips
    return uvicorn.Config(
        app,
        host=host,
        port=port,
        workers=WORKERS,
        log_level=config.log_level,
        log_config=None,
        proxy_headers=bool(trusted),
        forwarded_allow_ips=",".join(trusted) if trusted else None,
    )


def main() -> None:
    from coordination.auth.startup import startup_check

    # Spec 1.6: every start-up condition, then S1-PG's database check (which also runs the
    # migrations and refuses a schema newer than this code). Exits non-zero with one line.
    config = startup_check(workers=WORKERS)
    configure_logging(config.log_level, secrets=(config.key_pepper or "", config.push_enc_key or ""))
    log_pepper_source(config)
    host, port = config.listen_host_port
    app = build_server_app(config)
    # log_config=None: uvicorn's loggers propagate to the redacting JSON handler set above.
    # `make_server` is what `uvicorn.run` does for one worker, plus the SIGTERM answer for parked
    # wake listeners (S1-WAKE).
    server = make_server(
        app,
        uvicorn_config(app, config, host, port),
    )
    server.run()
    if not server.started:
        sys.exit(3)  # uvicorn's own exit code for a failed start (`uvicorn.run` does the same)
