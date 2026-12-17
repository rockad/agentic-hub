"""WS1 admin socket + CLI tests for `a2a-coord alias set|list|rebind|release`."""

from __future__ import annotations

import asyncio
import dataclasses
import io
import json
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

import pytest
import sqlalchemy as sa
from admin_helpers import FakeTerminal
from conftest import run
from coordination.a2a.cards import CardDefinition, CardRegistry
from coordination.admin.keystore import SqlKeyAdminStore
from coordination.admin.protocol import AdminError, decode_reply, encode_request
from coordination.admin.wiring import build_admin
from coordination.cli import main, render
from coordination.mcp import build_endpoint
from coordination.store.tables import sessions
from service_helpers import CARD_A, CARD_B, CARD_C, H_A1, H_A2, service_env


class _Plane:
    def __init__(self, env, server, path: Path) -> None:
        self.env = env
        self.server = server
        self.path = path

    async def cli(self, *argv: str, typed: str | None = None, tty: bool = True, environ: dict[str, str] | None = None):
        term = FakeTerminal(stdin=tty, stdout=tty, typed=typed)
        out, err = io.StringIO(), io.StringIO()
        code = await asyncio.to_thread(
            main,
            list(argv),
            environ={"A2A_ADMIN_SOCKET": str(self.path), "A2A_CONFIG_FILE": "/nonexistent/config.json", **(environ or {})},
            terminal=term,
            out=out,
            err=err,
        )
        return code, out.getvalue(), err.getvalue(), term

    async def raw(self, cmd: str, args: dict[str, Any] | None = None) -> dict[str, Any]:
        reader, writer = await asyncio.open_unix_connection(str(self.path))
        writer.write(encode_request(cmd, args))
        await writer.drain()
        data = await reader.readline()
        writer.close()
        return decode_reply(data)

    async def raw_error(self, cmd: str, args: dict[str, Any] | None = None) -> AdminError:
        with pytest.raises(AdminError) as exc:
            await self.raw(cmd, args)
        return exc.value


@asynccontextmanager
async def _plane(config, sock_dir: Path):
    path = sock_dir / "admin.sock"
    cfg = dataclasses.replace(config, admin_socket=str(path))
    async with service_env(cfg) as env:
        registry = CardRegistry({c: CardDefinition(c) for c in (CARD_A, CARD_B, CARD_C)})
        mcp = build_endpoint(cfg, env.service, env.engine, env.clock, audit=env.audit_log, listeners=env.listeners)
        keys = SqlKeyAdminStore(env.engine)
        server = build_admin(
            cfg,
            env.clock,
            env.engine,
            env.service,
            env.store,
            env.audit_log,
            env.directory,
            registry,
            keys=keys,
            mcp=mcp,
            listeners=env.listeners,
        )
        await server.start()
        try:
            yield _Plane(env, server, path)
        finally:
            await server.stop()


def test_alias_cli_terminal_guards_list_rebind_and_release(config, sock_dir):
    async def go():
        async with _plane(config, sock_dir) as p:
            await p.env.add_session(H_A1)
            await p.env.add_session(H_A2)

            # Empty list without a terminal prints "no aliases"
            code, out, err, _ = await p.cli("alias", "list", tty=False)
            assert code == 0 and out.strip() == "no aliases" and err == ""
            code, out_json, _, _ = await p.cli("alias", "list", "--json", tty=False)
            assert code == 0 and json.loads(out_json) == {"aliases": []}

            # Write commands refuse without a real terminal and with agent-session markers
            for argv in (
                ("alias", "set", "pm", "--handle", H_A1),
                ("alias", "rebind", "pm", "--handle", H_A2),
                ("alias", "release", "pm"),
            ):
                code, out, err, _ = await p.cli(*argv, tty=False)
                assert code == 1 and "terminal" in err and out == ""
                code, out, err, _ = await p.cli(*argv, environ={"CLAUDECODE": "1"})
                assert code == 1 and "CLAUDECODE" in err and out == ""
            assert (await p.raw("alias.list"))["aliases"] == []

            # Set alias on real terminal
            code, out, err, _ = await p.cli("alias", "set", "pm", "--handle", H_A1)
            assert code == 0 and err == ""
            assert "alias bound" in out and "pm" in out and H_A1 in out and "active" in out and "unknown" in out

            # Mark H_A1 as working, verify list shows working then derived unknown after state_working_max_s (3600s)
            async with p.env.engine.begin() as conn:
                await conn.execute(
                    sa.update(sessions)
                    .where(sessions.c.handle == H_A1)
                    .values(state="working", state_at=p.env.clock.now())
                )
            code, out, _, _ = await p.cli("alias", "list", tty=False)
            assert code == 0
            assert "ALIAS" in out.splitlines()[0] and "STATE AT" in out.splitlines()[0] and "BOUND" in out.splitlines()[0]
            assert "pm" in out and H_A1 in out and "working" in out

            # Advance past state_working_max_s (3600s): list derives unknown, and H_A1 is stale if not listening
            p.env.clock.advance(seconds=3601)
            code, out, _, _ = await p.cli("alias", "list", tty=False)
            assert code == 0 and "unknown" in out
            code, j_out, _, _ = await p.cli("alias", "list", "--json", tty=False)
            assert code == 0 and json.loads(j_out)["aliases"][0]["state"] == "unknown"

            # If H_A1 is listening on shared ListenerView, rebind refuses with holder_live
            p.env.listeners.park(H_A1)
            code, _, err, _ = await p.cli("alias", "rebind", "pm", "--handle", H_A2)
            assert code == 1 and "[holder_live]" in err

            # Unpark -> stale -> rebind succeeds and prints previous handle
            p.env.listeners.unpark_all()
            code, out, err, _ = await p.cli("alias", "rebind", "pm", "--handle", H_A2)
            assert code == 0 and err == ""
            assert "alias rebound" in out and f"handle:          {H_A2}" in out and f"previous handle: {H_A1}" in out

            # Release: wrong phrase refused client-side; wrong/missing phrase on raw socket refused with [refused]
            for bad_typed in ("", "release", "release other", None):
                code, out, err, _ = await p.cli("alias", "release", "pm", typed=bad_typed)
                assert code == 1 and "released" not in out
                assert len((await p.raw("alias.list"))["aliases"]) == 1

            err_missing = await p.raw_error("alias.release", {"alias": "pm"})
            assert err_missing.code == "refused"
            err_wrong = await p.raw_error("alias.release", {"alias": "pm", "phrase": "release wrong"})
            assert err_wrong.code == "refused"
            assert len((await p.raw("alias.list"))["aliases"]) == 1

            # Right phrase releases it
            code, out, err, term = await p.cli("alias", "release", "pm", typed="release pm")
            assert code == 0 and err == ""
            assert term.prompts == ["Type 'release pm' to release this alias: "]
            assert "alias released" in out and H_A2 in out
            assert (await p.raw("alias.list"))["aliases"] == []

    run(go())


def test_alias_renderers_sanitize_peer_chosen_strings():
    buf = io.StringIO()
    render.alias_written(
        buf,
        {
            "alias": "pm\x1b[31m",
            "card_id": "claude-code@box\x07",
            "handle": "claude-code@box/evil\u202e~aaaaaaa1",
            "previous_handle": "claude-code@box/old\x1b[0m~aaaaaaa2",
            "liveness": "active",
            "state": "idle",
        },
        verb="rebound",
    )
    out = buf.getvalue()
    assert "\x1b" not in out and "\x07" not in out and "\u202e" not in out
    assert "previous handle:" in out

    buf2 = io.StringIO()
    render.alias_list(
        buf2,
        {
            "aliases": [
                {
                    "alias": "pm",
                    "card_id": "claude-code@box",
                    "handle": "claude-code@box/bad\x1b[31m\u202e~aaaaaaa1",
                    "liveness": "active",
                    "state": "idle",
                    "state_at": "2026-12-08T10:00:00+00:00",
                    "bound_at": "2026-12-08T09:00:00+00:00",
                }
            ]
        },
    )
    out2 = buf2.getvalue()
    assert "\x1b" not in out2 and "\u202e" not in out2 and "2026-12-08 10:00Z" in out2
