"""Security invariant (spec 6.4): `recipient`, `alias`, `state`, and `state_at` are never shown to remote peers on `/a2a/v1`."""

from __future__ import annotations

import json
from typing import Any

import pytest
from a2a_helpers import CARD_CLAUDE, H_CLAUDE, make_a2a_env
from conftest import run
from release_helpers import release_for_test

from coordination.identity import AliasRegistry
from coordination.service import Caller
from coordination.service.types import LOCAL_HARNESS


def _walk_keys(obj: Any, path: str = "") -> list[tuple[str, str]]:
    found: list[tuple[str, str]] = []
    if isinstance(obj, dict):
        for k, v in obj.items():
            p = f"{path}.{k}" if path else k
            found.append((p, k))
            found.extend(_walk_keys(v, p))
    elif isinstance(obj, list):
        for idx, item in enumerate(obj):
            found.extend(_walk_keys(item, f"{path}[{idx}]"))
    return found


def _assert_no_recipient_leak(payload: Any, raw_text: str, *, alias_str: str, state_at_iso: str) -> None:
    keys = _walk_keys(payload)
    forbidden_anywhere = {"recipient", "alias", "state_at"}
    bad = [(p, k) for p, k in keys if k in forbidden_anywhere]
    assert bad == [], f"forbidden keys leaked to remote peer: {bad}"
    # `state` is allowed only at `*.status.state` (the A2A TaskStatus field)
    bad_state = [(p, k) for p, k in keys if k == "state" and not p.endswith("status.state")]
    assert bad_state == [], f"unexpected `state` key leaked to remote peer: {bad_state}"
    assert alias_str not in raw_text
    assert "awaiting_human" not in raw_text
    assert state_at_iso not in raw_text


@pytest.fixture
def env(pg_db):
    e = make_a2a_env(pg_db)
    e.base.add_session(H_CLAUDE, harness_session_id="sid-claude-target")
    return e


def test_remote_peer_never_sees_recipient_alias_or_session_state_on_a2a_v1(env):
    aliases = AliasRegistry(env.engine, env.base.clock, audit=env.base.audit_log)
    run(aliases.set_alias("secret-alias", H_CLAUDE, actor="admin:uid1000"))
    run(env.base.service._dir.set_respond_state(H_CLAUDE, "awaiting_human", env.base.clock.now()))
    state_at_iso = env.base.clock.now().isoformat()

    wire = env.wire()

    # 1. Bound task sent by remote peer (JSON-RPC) -> released -> recipient responds -> peer gets, lists, cancels
    r_rpc = wire.rpc(
        env.keys.peer,
        "SendMessage",
        {
            "tenant": CARD_CLAUDE,
            "configuration": {"returnImmediately": True},
            "message": {
                "messageId": "m-bound-1",
                "role": "ROLE_USER",
                "parts": [{"text": "hello bound"}],
                "metadata": {"coord": {"to": H_CLAUDE}},
            },
        },
    )
    assert r_rpc.status_code == 200
    _assert_no_recipient_leak(r_rpc.json(), r_rpc.text, alias_str="secret-alias", state_at_iso=state_at_iso)
    tid_bound = r_rpc.json()["result"]["task"]["id"]

    # Release and have recipient respond input_required so session state is awaiting_human
    run(release_for_test(env.base.service, tid_bound, "admin"))
    run(
        env.base.service.respond(
            Caller(LOCAL_HARNESS, env.keys.ids["claude"], card_id=CARD_CLAUDE, handle=H_CLAUDE),
            tid_bound,
            "input_required",
            text="need clarify",
        )
    )

    for fn in (
        lambda: wire.rpc(env.keys.peer, "GetTask", {"id": tid_bound}),
        lambda: wire.rpc(env.keys.peer, "ListTasks", {}),
        lambda: wire.rest(env.keys.peer, "GET", f"/tasks/{tid_bound}"),
        lambda: wire.rest(env.keys.peer, "GET", "/tasks"),
        lambda: wire.rpc(env.keys.peer, "CancelTask", {"id": tid_bound}),
    ):
        resp = fn()
        assert resp.status_code == 200, resp.text
        _assert_no_recipient_leak(resp.json(), resp.text, alias_str="secret-alias", state_at_iso=state_at_iso)

    # 2. Queued card-addressed task sent by remote peer (REST) -> get & cancel (REST)
    r_rest = wire.rest(
        env.keys.peer,
        "POST",
        f"/{CARD_CLAUDE}/message:send",
        json_body={
            "configuration": {"returnImmediately": True},
            "message": {"messageId": "r-card-1", "role": "ROLE_USER", "parts": [{"text": "hello card"}]},
        },
    )
    assert r_rest.status_code == 200
    _assert_no_recipient_leak(r_rest.json(), r_rest.text, alias_str="secret-alias", state_at_iso=state_at_iso)
    tid_card = r_rest.json()["task"]["id"]

    for resp in (
        wire.rest(env.keys.peer, "GET", f"/tasks/{tid_card}"),
        wire.rest(env.keys.peer, "POST", f"/tasks/{tid_card}:cancel", json_body={}),
    ):
        assert resp.status_code == 200, resp.text
        _assert_no_recipient_leak(
            json.loads(resp.text), resp.text, alias_str="secret-alias", state_at_iso=state_at_iso
        )
