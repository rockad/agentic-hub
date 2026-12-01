"""m6 of the 2026-11-29 whole-surface review: uvicorn rewrites `scope["client"]` from `X-Forwarded-For`
when the TCP peer is in `forwarded_allow_ips`, and its default is 127.0.0.1. Anything that reaches the
server from loopback could then claim any client address, which the per-client rate limit, the audit
actor and `is_trusted_peer` read. Latent at s1, live from s2.

The server now turns `proxy_headers` off unless `A2A_TRUSTED_PROXY_IPS` names peers (its documented
meaning: "peers whose X-Forwarded-* headers are honoured") and then trusts exactly those, never the
uvicorn default. These tests run a REAL uvicorn on loopback and read the client address the app sees.
"""

from __future__ import annotations

import asyncio
import dataclasses
import urllib.request

import uvicorn
from auth_helpers import make_config
from conftest import free_port, run
from coordination.app import uvicorn_config
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import PlainTextResponse
from starlette.routing import Route


async def whoami(request: Request) -> PlainTextResponse:
    host, port = request.scope["client"]
    return PlainTextResponse(host)


APP = Starlette(routes=[Route("/who", whoami)])


def seen_client(cfg: uvicorn.Config, forwarded_for: str) -> str:
    async def go() -> str:
        server = uvicorn.Server(cfg)
        task = asyncio.create_task(server.serve())
        while not server.started:
            await asyncio.sleep(0.02)
        req = urllib.request.Request(f"http://127.0.0.1:{cfg.port}/who", headers={"X-Forwarded-For": forwarded_for})
        try:
            body = await asyncio.to_thread(lambda: urllib.request.urlopen(req, timeout=5).read().decode())
        finally:
            server.should_exit = True
            await task
        return body

    return run(go())


def test_the_uvicorn_default_does_trust_loopback_which_is_the_bug():
    """The premise: a plain `uvicorn.Config` lets a loopback request choose its client address."""
    cfg = uvicorn.Config(APP, host="127.0.0.1", port=free_port(), log_config=None)
    assert seen_client(cfg, "100.64.0.1") == "100.64.0.1"


def test_with_no_trusted_proxy_a_forwarded_for_from_loopback_changes_nothing():
    config = make_config()
    assert config.trusted_proxy_ips == ()
    cfg = uvicorn_config(APP, config, "127.0.0.1", free_port())
    assert cfg.proxy_headers is False
    assert seen_client(cfg, "100.64.0.1") == "127.0.0.1"
    assert seen_client(cfg, "8.8.8.8, 100.64.0.1") == "127.0.0.1"


def test_a_configured_proxy_is_trusted_and_only_that_one():
    config = dataclasses.replace(make_config(), trusted_proxy_ips=("127.0.0.1",))
    cfg = uvicorn_config(APP, config, "127.0.0.1", free_port())
    assert cfg.proxy_headers is True and cfg.forwarded_allow_ips == "127.0.0.1"
    assert seen_client(cfg, "100.64.0.1") == "100.64.0.1"

    other = dataclasses.replace(make_config(), trusted_proxy_ips=("192.0.2.9",))
    cfg = uvicorn_config(APP, other, "127.0.0.1", free_port())
    assert cfg.proxy_headers is True and cfg.forwarded_allow_ips == "192.0.2.9"
    assert seen_client(cfg, "100.64.0.1") == "127.0.0.1"  # loopback is not in the list, so it is not believed


def test_main_builds_its_server_config_through_the_helper():
    import inspect

    from coordination import app as app_module

    src = inspect.getsource(app_module.main)
    assert "uvicorn_config(" in src and "uvicorn.Config(" not in src
