"""`a2a-coord status` and `a2a-coord card check`, server side (S1-ADMIN; spec 3.7, 8.3).

Both are read-only. `status` is counts and identifiers: no task body, no key secret, no hash.

`status` fields (spec 3.7: sessions, parked listeners, pending counts, wake budgets, stale offers,
schema version; "additions [design]"), and which ones are filled today:

| field | source | today |
| --- | --- | --- |
| `sessions` | the `sessions` table, and `mcp_sessions` (the in-memory `Mcp-Session-Id` map) | real; the table stays empty until S1-ID registers sessions |
| `listeners` | `parked` from the parked-listener table | `null` until S1-WAKE provides one (`listener_count`) |
| `pending` | `task_index` joined to the SDK `tasks` table | real |
| `budgets` | the `wakes` table, last hour, against `server.wake_budget_per_h` | real; empty until S1-WAKE writes wakes |
| `stale_offers` | `SUBMITTED` tasks offered `server.reoffer_max` times [design] | real |
| `server_version` | `coordination.__version__`, the one server version (B22) | real |
| `schema` | `coord_schema_version` and the SDK's Alembic revision | real |
| `backup` | `dump_age_h` and `stale` from the dump sidecar's `last_ok` file (`null` = unknown) | real |

`card check` [design: the spec names the command and nothing else] checks that what the cards file
defines is what the server serves and what the keys point at:

- every defined card builds, and says only what the server does (streaming off at S1, push as
  configured, extended card, the 60 s deviation sentence, interface URLs from `server.public_url`
  and never the listen address, tenant equal to the card id);
- every defined card is in the `cards` table (the service layer reads the table, loaded at start);
- every live key's card (`local-harness`) and every card in a `remote-peer` allowlist is defined.

It returns `problems` (each makes `ok` false) and `notes` (information: a card in the table that is
no longer in the file, a defined card with no live session).
"""

from __future__ import annotations

import ipaddress
from collections.abc import Callable
from datetime import timedelta
from typing import Any, Protocol

import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncEngine

from a2a.server.models import TaskModel
from a2a.types import a2a_pb2 as pb
from coordination import __version__
from coordination.a2a.cards import CardBuilder, CardRegistry, deviation_sentence
from coordination.admin.keystore import KeyAdminStore
from coordination.admin.protocol import AdminError
from coordination.auth.startup import _host_of, public_hostname
from coordination.backup_status import dump_age_h, is_stale, status_fields
from coordination.clock import Clock
from coordination.config import Config
from coordination.service.directory import active_window
from coordination.store import schema
from coordination.store.tables import cards as cards_table
from coordination.store.tables import sessions, task_index, wakes
from coordination.text_sanitize import sanitize_preview

S = pb.TaskState
STALE_OFFER_LIST = 20
WAKE_WINDOW = timedelta(hours=1)


class QuarantineProbe(Protocol):
    """What `expose check` asks the service: does a remote peer's first message to this card land held?"""

    async def probe_remote_quarantine(self, card_id: str) -> bool: ...


class StatusAdmin:
    def __init__(
        self,
        config: Config,
        clock: Clock,
        engine: AsyncEngine,
        keys: KeyAdminStore,
        registry: CardRegistry,
        *,
        mcp_session_count: Callable[[], int] | None = None,
        listener_count: Callable[[], int] | None = None,
        quarantine_probe: QuarantineProbe | None = None,
        rate_limiter: object | None = None,
        guess_counter: object | None = None,
        public_listener_bind: Callable[[], str | None] | None = None,
    ) -> None:
        self._config = config
        self._clock = clock
        self._engine = engine
        self._keys = keys
        self._registry = registry
        self._mcp_session_count = mcp_session_count
        self._listener_count = listener_count
        self._quarantine_probe = quarantine_probe
        self._rate_limiter = rate_limiter
        self._guess_counter = guess_counter
        self._public_listener_bind = public_listener_bind

    # -- status -----------------------------------------------------------------------------

    async def status(self) -> dict[str, Any]:
        now = self._clock.now()
        tm = TaskModel
        state = tm.status["state"].as_string()
        submitted = state == S.Name(S.TASK_STATE_SUBMITTED)
        ix = task_index
        reoffer_max = self._config.reoffer_max
        stale = sa.and_(submitted, ix.c.hold.is_(None), ix.c.offer_count >= reoffer_max)
        joined = ix.join(tm.__table__, tm.id == ix.c.task_id)

        def count(cond: sa.ColumnElement[bool]) -> sa.ColumnElement[int]:
            return sa.func.coalesce(sa.func.sum(sa.case((cond, 1), else_=0)), 0)

        async with self._engine.connect() as conn:
            pending = (
                await conn.execute(
                    sa.select(
                        count(sa.and_(submitted, ix.c.hold.is_(None))),
                        count(
                            sa.and_(
                                submitted, ix.c.hold.is_(None), ix.c.addressing == "card", ix.c.to_handle.is_(None)
                            )
                        ),
                        count(sa.and_(ix.c.hold.is_not(None), state == S.Name(S.TASK_STATE_INPUT_REQUIRED))),
                        count(sa.and_(state == S.Name(S.TASK_STATE_WORKING), ix.c.hold.is_(None))),
                    ).select_from(joined)
                )
            ).one()
            per_card = (
                await conn.execute(
                    sa.select(ix.c.to_card, sa.func.count())
                    .select_from(joined)
                    .where(submitted, ix.c.hold.is_(None))
                    .group_by(ix.c.to_card)
                    .order_by(ix.c.to_card)
                )
            ).all()
            stale_rows = (
                await conn.execute(
                    sa.select(ix.c.task_id, ix.c.to_card, ix.c.offer_count, ix.c.last_offered_at)
                    .select_from(joined)
                    .where(stale)
                    .order_by(ix.c.last_offered_at, ix.c.task_id)
                    .limit(STALE_OFFER_LIST)
                )
            ).all()
            stale_total = (await conn.execute(sa.select(count(stale)).select_from(joined))).scalar_one()
            session_rows = (
                await conn.execute(
                    sa.select(
                        sessions.c.card_id,
                        count(sessions.c.last_seen_at >= now - active_window()),
                        sa.func.count(),
                    )
                    .where(sessions.c.ended_at.is_(None))
                    .group_by(sessions.c.card_id)
                    .order_by(sessions.c.card_id)
                )
            ).all()
            ended = (
                await conn.execute(sa.select(sa.func.count()).select_from(sessions).where(sessions.c.ended_at.is_not(None)))
            ).scalar_one()
            wake_rows = (
                await conn.execute(
                    sa.select(wakes.c.handle, sa.func.count())
                    .where(wakes.c.at >= now - WAKE_WINDOW)
                    .group_by(wakes.c.handle)
                    .order_by(sa.func.count().desc(), wakes.c.handle)
                )
            ).all()
        versions = await schema.versions(self._engine)
        backup = status_fields(self._config.dump_last_ok_file, now)
        registered = sum(int(r[2]) for r in session_rows)
        return {
            "now": now.isoformat(),
            "server_version": sanitize_preview(__version__),
            "stage": sanitize_preview(self._config.exposure_stage),
            "env": sanitize_preview(self._config.env),
            "sessions": {
                "registered": registered,
                "active": sum(int(r[1]) for r in session_rows),
                "ended": int(ended),
                "by_card": [
                    {"card": sanitize_preview(r[0]), "registered": int(r[2]), "active": int(r[1])}
                    for r in session_rows
                ],
                "mcp_bound": self._mcp_session_count() if self._mcp_session_count else None,
            },
            "listeners": {"parked": self._listener_count() if self._listener_count else None},
            "pending": {
                "submitted": int(pending[0]),
                "card_queue": int(pending[1]),
                "held": int(pending[2]),
                "working": int(pending[3]),
                "by_card": [
                    {"card": sanitize_preview(r[0]) if r[0] is not None else None, "submitted": int(r[1])}
                    for r in per_card
                ],
            },
            "budgets": {
                "wake_per_hour_limit": self._config.wake_budget_per_h,
                "window_minutes": int(WAKE_WINDOW.total_seconds() // 60),
                "used": [
                    {
                        "handle": sanitize_preview(r[0]),
                        "wakes": int(r[1]),
                        "remaining": max(self._config.wake_budget_per_h - int(r[1]), 0),
                    }
                    for r in wake_rows
                ],
            },
            "stale_offers": {
                "reoffer_max": reoffer_max,
                "count": int(stale_total),
                "tasks": [
                    {
                        "task_id": r[0],
                        "card": sanitize_preview(r[1]) if r[1] is not None else None,
                        "offer_count": int(r[2]),
                        "last_offered_at": r[3].isoformat() if r[3] else None,
                    }
                    for r in stale_rows
                ],
            },
            "schema": {"coord_schema_version": versions.coord_schema_version, "sdk_revision": versions.sdk_revision},
            "backup": {**backup, "stale": is_stale(backup["dump_age_h"])},
        }

    # -- card check -------------------------------------------------------------------------

    async def card_check(self) -> dict[str, Any]:
        problems: list[str] = []
        notes: list[str] = []
        config, registry = self._config, self._registry
        if not registry.ids():
            problems.append("the cards file defines no card")

        builder = CardBuilder(config)
        sentence = deviation_sentence(config.send_block_max_s)
        for card_id in registry.ids():
            definition = registry.get(card_id)
            assert definition is not None
            for message in _card_problems(builder.member(definition), card_id, config, sentence):
                problems.append(f"{sanitize_preview(card_id)}: {sanitize_preview(message)}")

        async with self._engine.connect() as conn:
            in_table = {r[0] for r in (await conn.execute(sa.select(cards_table.c.card_id))).all()}
            live = dict(
                (
                    await conn.execute(
                        sa.select(sessions.c.card_id, sa.func.count())
                        .where(sessions.c.ended_at.is_(None))
                        .group_by(sessions.c.card_id)
                    )
                ).all()
            )
        defined = set(registry.ids())
        for card_id in sorted(defined - in_table):
            problems.append(
                f"{sanitize_preview(card_id)}: defined in the cards file but not in the cards table (restart the server)"
            )
        for card_id in sorted(in_table - defined):
            notes.append(
                f"{sanitize_preview(card_id)}: in the cards table but not in the cards file (kept on purpose, spec 1.3)"
            )
        for card_id in sorted(defined):
            if not live.get(card_id):
                notes.append(f"{sanitize_preview(card_id)}: no live session")

        now = self._clock.now()
        for key in await self._keys.list_all():
            if key.revoked_at is not None or key.expires_at <= now:
                continue
            named = [key.card_id] if key.card_id else list(key.cards_allowed or ())
            for card_id in named:
                if card_id not in defined | in_table:
                    problems.append(
                        f"key {sanitize_preview(key.key_id)} ({sanitize_preview(key.scope)}) names the undefined card {sanitize_preview(card_id)}"
                    )
        return {
            "ok": not problems,
            "problems": problems,
            "notes": notes,
            "cards": [
                {"card_id": sanitize_preview(c), "in_table": c in in_table, "live_sessions": int(live.get(c, 0))}
                for c in registry.ids()
            ],
        }

    # -- expose check -----------------------------------------------------------------------

    async def expose_check(self) -> dict[str, Any]:
        config = self._config
        clock = self._clock
        now = clock.now()
        checks: list[dict[str, Any]] = []
        problems: list[str] = []

        try:
            async with self._engine.connect() as conn:
                await conn.execute(sa.select(1))
        except Exception as exc:
            raise AdminError("unavailable", "database is unreachable") from exc

        checks.append({
            "item": "database_connectivity",
            "status": "pass",
            "detail": "database reachable",
        })

        try:
            pub_host = public_hostname(config.public_url)
        except ValueError:
            pub_host = None
        pub_detail = f"public_url is {sanitize_preview(config.public_url)}"
        has_wildcard = any("*" in h for h in config.allowed_hosts)
        sanitized_hosts = [sanitize_preview(h) for h in config.allowed_hosts]
        allowed_detail = f"allowed_hosts: {sanitized_hosts}"

        def _safe_host_of(entry: str) -> str | None:
            try:
                return _host_of(entry)
            except ValueError:
                return None

        if config.exposure_stage == "s3":
            pub_ok = config.public_url.startswith("https://") and pub_host is not None
            host_included = pub_host is not None and any(
                _safe_host_of(h) == pub_host for h in config.allowed_hosts
            )
            allowed_ok = not has_wildcard and host_included
        else:
            pub_ok = config.public_url.startswith("https://")
            host_included = True
            allowed_ok = not has_wildcard

        checks.append({
            "item": "public_url_https",
            "status": "pass" if pub_ok else "fail",
            "detail": pub_detail,
        })
        if not pub_ok:
            if config.exposure_stage == "s3":
                problems.append("server.public_url must be a non-loopback https:// URL")
            else:
                problems.append("server.public_url must use https://")

        checks.append({
            "item": "allowed_hosts_public",
            "status": "pass" if allowed_ok else "fail",
            "detail": allowed_detail,
        })
        if has_wildcard:
            problems.append("server.allowed_hosts must not contain wildcards")
        elif config.exposure_stage == "s3" and pub_host is not None and not host_included:
            problems.append(f"server.allowed_hosts must include public hostname {sanitize_preview(pub_host)}")
        elif config.exposure_stage == "s3" and pub_host is None:
            problems.append("public hostname could not be determined from server.public_url")

        # The next three items are measured (m2, 2026-11-29 review): each reads the object the server was
        # built with, and an input that was never wired is a FAIL, never a default PASS.
        quarantine_ok, quarantine_detail = await self._measure_quarantine()
        checks.append({
            "item": "remote_quarantine",
            "status": "pass" if quarantine_ok else "fail",
            "detail": quarantine_detail,
        })
        if not quarantine_ok:
            problems.append(quarantine_detail)

        missing = [
            name
            for name, installed in (("rate limiter", self._rate_limiter), ("handle guess counter", self._guess_counter))
            if installed is None
        ]
        limits_ok = not missing
        limits_detail = (
            "per-key rate limiter and handle guess counter installed"
            if limits_ok
            else f"per-key rate limits and handle guess counter are not enabled (not installed: {', '.join(missing)})"
        )
        checks.append({
            "item": "rate_limits_and_guess_counter",
            "status": "pass" if limits_ok else "fail",
            "detail": limits_detail,
        })
        if not limits_ok:
            problems.append(limits_detail)

        listener_ok, listener_detail = self._measure_public_listener()
        checks.append({
            "item": "public_listener_loopback",
            "status": "pass" if listener_ok else "fail",
            "detail": listener_detail,
        })
        if not listener_ok:
            problems.append(listener_detail)

        age = dump_age_h(config.dump_last_ok_file, now)
        backup_fresh = age is not None and age < 36.0
        checks.append({
            "item": "backup_dump_fresh",
            "status": "pass" if backup_fresh else "fail",
            "detail": f"dump_age_h: {age}",
        })
        if not backup_fresh:
            problems.append(f"backup dump is missing or stale (dump_age_h={age})")

        pepper_ok = bool(config.key_pepper and config.key_pepper.strip())
        checks.append({
            "item": "key_pepper",
            "status": "pass" if pepper_ok else "info",
            "detail": (
                "key_pepper not configured (optional)"
                if not pepper_ok
                else "key_pepper configured (from a secret file)"
                if config.key_pepper_source == "file"
                else "key_pepper configured (from the environment, deprecated: use A2A_KEY_PEPPER_FILE)"
            ),
        })

        manual = [
            {"item": "fuzz_report", "status": "manual", "detail": "fuzz report green"},
            {"item": "honest_public_card", "status": "manual", "detail": "honest public card"},
            {"item": "extension_uri", "status": "manual", "detail": "extension URI fixed"},
            {"item": "cloudflare_tunnel_route", "status": "manual", "detail": "Cloudflare tunnel route absent until flip"},
        ]

        return {
            "ok": not problems,
            "checks": checks,
            "manual": manual,
            "problems": problems,
        }


    async def _measure_quarantine(self) -> tuple[bool, str]:
        """The live probe of the service's remote admission, on the first card the cards file defines."""
        if self._quarantine_probe is None:
            return False, "quarantine is not verified: no admission probe is wired"
        card_ids = self._registry.ids()
        if not card_ids:
            return False, "quarantine is not verified: the cards file defines no card to probe"
        try:
            held = await self._quarantine_probe.probe_remote_quarantine(card_ids[0])
        except Exception:  # a probe that cannot run is an unmet condition, not a crash of the report
            return False, "quarantine is not verified: the admission probe failed"
        if held:
            return True, "remote-peer quarantine enforced (live admission probe)"
        return False, "quarantine is not enforced for remote-peer keys (live admission probe)"

    def _measure_public_listener(self) -> tuple[bool, str]:
        """The setting is on and a listener reports a loopback bind."""
        if not self._config.public_listener_enabled:
            return False, "port 8121 public listener is not enabled (server.public_listen)"
        bind = self._public_listener_bind() if self._public_listener_bind is not None else None
        if bind is None:
            return False, "port 8121 public listener is not running in this process"
        if _is_loopback_bind(bind):
            return True, f"public listener bound to loopback ({sanitize_preview(bind)})"
        return False, f"port 8121 public listener is not bound to loopback ({sanitize_preview(bind)})"


def _is_loopback_bind(bind: str) -> bool:
    """`host:port`, `[v6]:port` or a bare host; True for `localhost` and any loopback address."""
    raw = bind.strip()
    if raw.startswith("["):
        host, sep, rest = raw[1:].partition("]")
        if sep != "]":
            return False
        if rest:
            if not rest.startswith(":"):
                return False
            port = rest[1:]
            if not port.isdigit() or not 1 <= int(port) <= 65535:
                return False
        try:
            return ipaddress.ip_address(host).is_loopback
        except ValueError:
            return False
    if raw.count(":") == 1:
        host, port = raw.rsplit(":", 1)
        if not port.isdigit() or not 1 <= int(port) <= 65535:
            return False
    else:
        host = raw
    if host.lower() == "localhost":
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def _card_problems(card: pb.AgentCard, card_id: str, config: Config, sentence: str) -> list[str]:
    out: list[str] = []
    for field in ("name", "description", "version"):
        if not getattr(card, field):
            out.append(f"the built card has no {field}")
    if not card.skills:
        out.append("the built card has no skill")
    if not card.default_input_modes or not card.default_output_modes:
        out.append("the built card has no input or output modes")
    if card.capabilities.streaming:
        out.append("the card says streaming is on; nothing serves it at S1")
    if card.capabilities.push_notifications != config.push_enabled:
        out.append("the card's push flag differs from server.push_enabled")
    if not card.capabilities.extended_agent_card:
        out.append("the card does not advertise the extended card")
    if sentence not in card.description:
        out.append("the card lacks the 60 s deviation sentence")
    if not card.supported_interfaces:
        out.append("the card has no interface")
    expected = config.public_url.rstrip("/") + "/a2a/v1"
    for interface in card.supported_interfaces:
        if interface.url != expected:
            out.append(f"interface URL {interface.url} is not {expected}")
        if config.listen and config.listen in interface.url and config.listen not in config.public_url:
            out.append("an interface URL contains the listen address")
        if interface.tenant != card_id:
            out.append(f"interface tenant {interface.tenant!r} is not the card id")
    return out
