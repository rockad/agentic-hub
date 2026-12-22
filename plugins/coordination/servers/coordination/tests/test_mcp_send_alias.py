"""WS1: `a2a_send` alias resolution in MCP for `local-harness` keys."""

from __future__ import annotations

import pytest
from conftest import run
from mcp_helpers import CARD_AGY, CARD_CLAUDE, H_AGY, H_CLAUDE, H_CLAUDE2, make_env

from coordination.identity import AliasRegistry


@pytest.fixture
def env(pg_db):
    return make_env(pg_db)


def _bound(env, key: str, handle: str, app=None):
    c = env.client(app)
    c.initialize(key)
    res = c.call(key, "a2a_hello", {"handle": handle})
    assert not res.is_error, res.text
    return c


def test_send_to_known_alias_resolves_to_handle_and_routes_as_handle_send(env):
    app = env.app()
    env.add_session(H_CLAUDE)
    env.add_session(H_CLAUDE2)
    aliases = AliasRegistry(env.engine, env.clock, audit=env.audit_log)
    run(aliases.set_alias("reviewer", H_CLAUDE2, actor="admin:uid1000"))

    sender = _bound(env, env.keys.claude, H_CLAUDE, app)
    res = sender.call(env.keys.claude, "a2a_send", {"to": "reviewer", "text": "check this"})
    assert not res.is_error, res.text
    assert res.data["state"] == "TASK_STATE_SUBMITTED"
    assert res.data["recipient"]["handle"] == H_CLAUDE2
    assert res.data["recipient"]["alias"] == "reviewer"

    idx = run(env.store.get_index(res.data["task_id"]))
    assert idx is not None and idx.addressing == "handle" and idx.to_handle == H_CLAUDE2


def test_unknown_and_released_alias_match_unknown_handle_refusal(env):
    app = env.app()
    env.add_session(H_CLAUDE)
    env.add_session(H_CLAUDE2)
    aliases = AliasRegistry(env.engine, env.clock, audit=env.audit_log)
    run(aliases.set_alias("temp-alias", H_CLAUDE2, actor="admin:uid1000"))
    run(aliases.release_alias("temp-alias", actor="admin:uid1000"))

    sender = _bound(env, env.keys.claude, H_CLAUDE, app)
    direct = sender.call(env.keys.claude, "a2a_send", {"to": f"{CARD_CLAUDE}/nobody~00000000", "text": "x"})
    unknown = sender.call(env.keys.claude, "a2a_send", {"to": "never-set", "text": "x"})
    released = sender.call(env.keys.claude, "a2a_send", {"to": "temp-alias", "text": "x"})

    for r in (direct, unknown, released):
        assert r.is_error and r.data["error"] == "invalid_params"
    assert unknown.data == direct.data and unknown.text == direct.text
    assert released.data == direct.data and released.text == direct.text


def test_self_alias_returns_same_own_handle_refusal(env):
    app = env.app()
    env.add_session(H_CLAUDE)
    aliases = AliasRegistry(env.engine, env.clock, audit=env.audit_log)
    run(aliases.set_alias("myself", H_CLAUDE, actor="admin:uid1000"))

    sender = _bound(env, env.keys.claude, H_CLAUDE, app)
    by_alias = sender.call(env.keys.claude, "a2a_send", {"to": "myself", "text": "hi me"})
    by_handle = sender.call(env.keys.claude, "a2a_send", {"to": H_CLAUDE, "text": "hi me"})
    assert by_alias.is_error and by_alias.data == by_handle.data and by_alias.text == by_handle.text


def test_ended_holder_alias_matches_direct_send_to_ended_handle(env):
    app = env.app()
    env.add_session(H_CLAUDE)
    env.add_session(H_CLAUDE2)
    aliases = AliasRegistry(env.engine, env.clock, audit=env.audit_log)
    run(aliases.set_alias("stale-peer", H_CLAUDE2, actor="admin:uid1000"))
    env.end_session(H_CLAUDE2)

    sender = _bound(env, env.keys.claude, H_CLAUDE, app)
    by_alias = sender.call(env.keys.claude, "a2a_send", {"to": "stale-peer", "text": "hello"})
    by_handle = sender.call(env.keys.claude, "a2a_send", {"to": H_CLAUDE2, "text": "hello"})
    assert by_alias.is_error == by_handle.is_error is False
    strip = lambda d: {k: v for k, v in d.items() if k not in ("task_id", "context_id")}
    assert strip(by_alias.data) == strip(by_handle.data)
    assert by_alias.data["delivery"] == "queued"
    assert by_alias.data["recipient"]["handle"] == H_CLAUDE2
    assert by_alias.data["recipient"]["liveness"] == "ended"
    idx = run(env.store.get_index(by_alias.data["task_id"]))
    assert idx is not None and idx.to_handle == H_CLAUDE2 and idx.addressing == "handle"


def test_task_id_set_and_handle_or_card_targets_skip_alias_lookup(env, monkeypatch):
    app = env.app()
    env.add_session(H_CLAUDE)
    env.add_session(H_CLAUDE2)
    aliases = AliasRegistry(env.engine, env.clock, audit=env.audit_log)
    run(aliases.set_alias("reviewer", H_CLAUDE2, actor="admin:uid1000"))

    sender = _bound(env, env.keys.claude, H_CLAUDE, app)
    tid = sender.call(env.keys.claude, "a2a_send", {"to": H_CLAUDE2, "text": "initial"}).data["task_id"]

    calls: list[str] = []
    orig_resolve = AliasRegistry.resolve

    async def spy_resolve(self, alias: str):
        calls.append(alias)
        return await orig_resolve(self, alias)

    monkeypatch.setattr(AliasRegistry, "resolve", spy_resolve)

    # 1. task_id set with alias-shaped `to` must skip alias lookup and fail invalid_params
    followup = sender.call(
        env.keys.claude, "a2a_send", {"to": "reviewer", "task_id": tid, "text": "follow up"}
    )
    assert followup.is_error and followup.data["error"] == "invalid_params"
    assert calls == []

    # 2. `to` with `/`, `~`, or `@` skips alias lookup completely
    assert not sender.call(env.keys.claude, "a2a_send", {"to": H_CLAUDE2, "text": "handle"}).is_error
    assert not sender.call(env.keys.claude, "a2a_send", {"to": CARD_AGY, "text": "card"}).is_error
    assert sender.call(env.keys.claude, "a2a_send", {"to": "bad/alias", "text": "x"}).is_error
    assert sender.call(env.keys.claude, "a2a_send", {"to": "bad~alias", "text": "x"}).is_error
    assert calls == []

    # 3. Positive control: normal alias send DOES call resolve
    ok = sender.call(env.keys.claude, "a2a_send", {"to": "reviewer", "text": "via alias"})
    assert not ok.is_error and calls == ["reviewer"]


def test_a_send_to_an_ended_session_carries_a_notice_for_a_handle_and_for_an_alias(env):
    """Clarify 2026-12-22: still accepted and orphaned, but the reply says so in words, same for both paths."""
    from coordination import tunables

    app = env.app()
    env.add_session(H_CLAUDE)
    env.add_session(H_CLAUDE2)
    aliases = AliasRegistry(env.engine, env.clock, audit=env.audit_log)
    run(aliases.set_alias("stale-peer", H_CLAUDE2, actor="admin:uid1000"))
    env.end_session(H_CLAUDE2)

    sender = _bound(env, env.keys.claude, H_CLAUDE, app)
    by_alias = sender.call(env.keys.claude, "a2a_send", {"to": "stale-peer", "text": "hello"})
    by_handle = sender.call(env.keys.claude, "a2a_send", {"to": H_CLAUDE2, "text": "hello"})
    for res in (by_alias, by_handle):
        assert not res.is_error, res.text
        assert res.data["delivery"] == "queued" and res.data["recipient"]["liveness"] == "ended"
        notice = res.data["notice"]
        assert "has ended" in notice and f"{tunables.get().submitted_ttl_h} h" in notice and "a2a_cancel" in notice
        assert notice.isascii()
    assert by_alias.data["notice"] == by_handle.data["notice"]


def test_a_send_to_a_live_session_carries_no_notice(env):
    app = env.app()
    env.add_session(H_CLAUDE)
    env.add_session(H_CLAUDE2)
    sender = _bound(env, env.keys.claude, H_CLAUDE, app)
    res = sender.call(env.keys.claude, "a2a_send", {"to": H_CLAUDE2, "text": "hello"})
    assert not res.is_error, res.text
    assert "notice" not in res.data


def test_a_follow_up_to_a_working_task_of_an_ended_session_carries_no_notice(env):
    """Gate finding on #197: the notice says "queued"; a follow-up on a WORKING task has another lifetime."""
    app = env.app()
    env.add_session(H_CLAUDE)
    env.add_session(H_CLAUDE2)
    sender = _bound(env, env.keys.claude, H_CLAUDE, app)
    recipient = _bound(env, env.keys.claude, H_CLAUDE2, app)
    task_id = sender.call(env.keys.claude, "a2a_send", {"to": H_CLAUDE2, "text": "start"}).data["task_id"]
    working = recipient.call(env.keys.claude, "a2a_respond", {"task_id": task_id, "state": "working", "text": "on it"})
    assert not working.is_error, working.text
    env.end_session(H_CLAUDE2)
    res = sender.call(env.keys.claude, "a2a_send", {"to": H_CLAUDE2, "task_id": task_id, "text": "more"})
    assert not res.is_error, res.text
    assert res.data["state"] == "TASK_STATE_WORKING" and res.data["recipient"]["liveness"] == "ended"
    assert "notice" not in res.data
