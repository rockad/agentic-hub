"""WS1: `recipient` on sender task responses, absence on recipient responses, and `a2a_respond` state updates."""

from __future__ import annotations

import pytest
from conftest import run
from mcp_helpers import CARD_AGY, CARD_CLAUDE, H_CLAUDE, H_CLAUDE2, make_env

from coordination import tunables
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


def test_originator_sees_recipient_on_send_get_sent_and_cancel_with_derived_unknown(pg_db):
    env = make_env(pg_db, state_working_max_s=60)
    tunables.install(env.config)
    app = env.app()
    env.add_session(H_CLAUDE, harness_session_id="sid-sender")
    env.add_session(H_CLAUDE2, harness_session_id="sid-recv")

    aliases = AliasRegistry(env.engine, env.clock, audit=env.audit_log)
    run(aliases.set_alias("reviewer", H_CLAUDE2, actor="admin:uid1000"))

    sender = _bound(env, env.keys.claude, H_CLAUDE, app)
    recv = _bound(env, env.keys.claude, H_CLAUDE2, app)

    # Mark recipient working via POST /sessions/state
    assert (
        sender.http.post(
            "/sessions/state",
            json={"session_id": "sid-recv", "state": "working"},
            headers={"Authorization": f"Bearer {env.keys.claude}"},
        ).status_code
        == 200
    )
    state_at_iso = env.clock.now().isoformat()

    sent = sender.call(env.keys.claude, "a2a_send", {"to": H_CLAUDE2, "text": "please review"})
    assert not sent.is_error
    tid = sent.data["task_id"]
    expected_rec = {
        "handle": H_CLAUDE2,
        "card": CARD_CLAUDE,
        "alias": "reviewer",
        "state": "working",
        "state_at": state_at_iso,
        "liveness": "active",
    }
    assert sent.data["recipient"] == expected_rec

    got = sender.call(env.keys.claude, "a2a_get", {"task_id": tid})
    assert not got.is_error
    assert got.tasks[0]["recipient"] == expected_rec

    sent_list = sender.call(env.keys.claude, "a2a_inbox", {"sent": True})
    assert not sent_list.is_error
    assert sent_list.tasks[0]["recipient"] == expected_rec

    # Advance past state_working_max_s (60 s): derived state becomes "unknown", state_at stays
    env.clock.advance(seconds=61)
    got_stale = sender.call(env.keys.claude, "a2a_get", {"task_id": tid})
    assert got_stale.tasks[0]["recipient"]["state"] == "unknown"
    assert got_stale.tasks[0]["recipient"]["state_at"] == state_at_iso

    cancelled = sender.call(env.keys.claude, "a2a_cancel", {"task_id": tid, "reason": "no longer needed"})
    assert not cancelled.is_error
    assert cancelled.tasks[0]["recipient"]["state"] == "unknown"
    assert cancelled.tasks[0]["recipient"]["handle"] == H_CLAUDE2

    # Recipient reading its own inbox / a2a_get must NOT see "recipient" (even on same card!)
    rec_got = recv.call(env.keys.claude, "a2a_get", {"task_id": tid})
    assert not rec_got.is_error
    assert "recipient" not in rec_got.tasks[0]


def test_queued_card_task_has_recipient_null_until_claimed(env):
    app = env.app()
    env.add_session(H_CLAUDE, harness_session_id="sid-sender")
    # Make H_CLAUDE2 registered (> 15m old) so card send queues instead of offering immediately
    env.add_session(H_CLAUDE2, harness_session_id="sid-recv")
    env.clock.advance(minutes=20)

    sender = _bound(env, env.keys.claude, H_CLAUDE, app)
    sent = sender.call(env.keys.claude, "a2a_send", {"to": CARD_AGY, "text": "anyone on agy?"})
    assert not sent.is_error
    assert sent.data["delivery"] == "queued"
    assert sent.data["recipient"] is None

    tid = sent.data["task_id"]
    assert sender.call(env.keys.claude, "a2a_get", {"task_id": tid}).tasks[0]["recipient"] is None

    # Now an agy session binds via conversation_id and reads inbox -> claims the card task
    agy = env.client(app)
    agy.initialize(env.keys.agy)
    meta = {"antigravity.google/conversation_id": "agy-conv-claim-1"}
    inbox = agy.call(env.keys.agy, "a2a_inbox", meta=meta)
    assert not inbox.is_error and len(inbox.tasks) == 1
    assert "recipient" not in inbox.tasks[0]

    # Sender now sees the claimed handle in recipient
    after = sender.call(env.keys.claude, "a2a_get", {"task_id": tid}).tasks[0]
    assert after["recipient"] is not None
    assert after["recipient"]["card"] == CARD_AGY
    assert after["recipient"]["handle"].startswith(f"{CARD_AGY}/")


def test_recipient_absent_on_inbox_wait_and_recipient_get(env):
    app = env.app()
    env.add_session(H_CLAUDE, harness_session_id="sid-s")
    env.add_session(H_CLAUDE2, harness_session_id="sid-r")
    sender = _bound(env, env.keys.claude, H_CLAUDE, app)
    recv = _bound(env, env.keys.claude, H_CLAUDE2, app)

    tid = sender.call(env.keys.claude, "a2a_send", {"to": H_CLAUDE2, "text": "hi"}).data["task_id"]

    waited = recv.call(env.keys.claude, "a2a_wait", {"timeout_seconds": 5})
    assert not waited.is_error and len(waited.tasks) == 1
    assert "recipient" not in waited.tasks[0]

    tid2 = sender.call(env.keys.claude, "a2a_send", {"to": H_CLAUDE2, "text": "hi 2"}).data["task_id"]
    inb = recv.call(env.keys.claude, "a2a_inbox")
    assert not inb.is_error and len(inb.tasks) >= 1
    for t in inb.tasks:
        assert "recipient" not in t

    assert "recipient" not in recv.call(env.keys.claude, "a2a_get", {"task_id": tid}).tasks[0]
    assert "recipient" not in recv.call(env.keys.claude, "a2a_get", {"task_id": tid2}).tasks[0]


def test_a2a_respond_updates_session_state_end_to_end(env):
    app = env.app()
    env.add_session(H_CLAUDE, harness_session_id="sid-s")
    env.add_session(H_CLAUDE2, harness_session_id="sid-r")
    sender = _bound(env, env.keys.claude, H_CLAUDE, app)
    recv = _bound(env, env.keys.claude, H_CLAUDE2, app)

    # 1. a2a_respond(working) from NULL -> working
    t1 = sender.call(env.keys.claude, "a2a_send", {"to": H_CLAUDE2, "text": "task 1"}).data["task_id"]
    assert not recv.call(env.keys.claude, "a2a_respond", {"task_id": t1, "state": "working"}).is_error
    row = [r for r in env.session_rows() if r.handle == H_CLAUDE2][0]
    assert row.state == "working" and row.state_at == env.clock.now()

    # 2. a2a_respond(input_required) -> awaiting_human
    env.clock.advance(seconds=10)
    assert not recv.call(env.keys.claude, "a2a_respond", {"task_id": t1, "state": "input_required", "text": "q?"}).is_error
    row = [r for r in env.session_rows() if r.handle == H_CLAUDE2][0]
    assert row.state == "awaiting_human" and row.state_at == env.clock.now()

    # 3. a2a_respond(working) from awaiting_human on another task -> working
    env.clock.advance(seconds=10)
    t2 = sender.call(env.keys.claude, "a2a_send", {"to": H_CLAUDE2, "text": "task 2"}).data["task_id"]
    assert not recv.call(env.keys.claude, "a2a_respond", {"task_id": t2, "state": "working"}).is_error
    row = [r for r in env.session_rows() if r.handle == H_CLAUDE2][0]
    assert row.state == "working" and row.state_at == env.clock.now()

    # 4. a2a_respond(working) from idle -> working
    assert (
        recv.http.post(
            "/sessions/state",
            json={"session_id": "sid-r", "state": "idle"},
            headers={"Authorization": f"Bearer {env.keys.claude}"},
        ).status_code
        == 200
    )
    env.clock.advance(seconds=10)
    t3 = sender.call(env.keys.claude, "a2a_send", {"to": H_CLAUDE2, "text": "task 3"}).data["task_id"]
    assert not recv.call(env.keys.claude, "a2a_respond", {"task_id": t3, "state": "working"}).is_error
    row = [r for r in env.session_rows() if r.handle == H_CLAUDE2][0]
    assert row.state == "working" and row.state_at == env.clock.now()

    # 5. Terminal respond states (completed, failed, rejected) leave sessions.state unchanged
    t4 = sender.call(env.keys.claude, "a2a_send", {"to": H_CLAUDE2, "text": "task 4"}).data["task_id"]
    saved_state_at = row.state_at
    env.clock.advance(seconds=10)
    assert not recv.call(env.keys.claude, "a2a_respond", {"task_id": t4, "state": "completed", "text": "done"}).is_error
    assert not recv.call(env.keys.claude, "a2a_respond", {"task_id": t2, "state": "failed", "text": "err"}).is_error
    assert not recv.call(env.keys.claude, "a2a_respond", {"task_id": t3, "state": "rejected", "text": "no"}).is_error
    row = [r for r in env.session_rows() if r.handle == H_CLAUDE2][0]
    assert row.state == "working" and row.state_at == saved_state_at


def test_sent_inbox_batches_recipient_lookups_in_one_query(env, monkeypatch):
    app = env.app()
    h_other = f"{CARD_CLAUDE}/three~aaaaaaa3"
    env.add_session(H_CLAUDE, harness_session_id="sid-sender")
    env.add_session(H_CLAUDE2, harness_session_id="sid-r2")
    env.add_session(h_other, harness_session_id="sid-r3")

    aliases = AliasRegistry(env.engine, env.clock, audit=env.audit_log)
    run(aliases.set_alias("reviewer", H_CLAUDE2, actor="admin:uid1000"))

    sender = _bound(env, env.keys.claude, H_CLAUDE, app)
    assert (
        sender.http.post(
            "/sessions/state",
            json={"session_id": "sid-r2", "state": "working"},
            headers={"Authorization": f"Bearer {env.keys.claude}"},
        ).status_code
        == 200
    )
    working_at_iso = env.clock.now().isoformat()
    env.clock.advance(seconds=5)
    assert (
        sender.http.post(
            "/sessions/state",
            json={"session_id": "sid-r3", "state": "idle"},
            headers={"Authorization": f"Bearer {env.keys.claude}"},
        ).status_code
        == 200
    )
    idle_at_iso = env.clock.now().isoformat()

    t1 = sender.call(env.keys.claude, "a2a_send", {"to": H_CLAUDE2, "text": "task 1"}).data["task_id"]
    t2 = sender.call(env.keys.claude, "a2a_send", {"to": H_CLAUDE2, "text": "task 2"}).data["task_id"]
    t3 = sender.call(env.keys.claude, "a2a_send", {"to": h_other, "text": "task 3"}).data["task_id"]

    batch_calls = 0
    batched_handles: list[set[str]] = []
    single_handles: list[str] = []
    per_task_summary_calls = 0

    orig_sessions = env.service._dir.sessions
    orig_session = env.service._dir.session
    orig_summary = env.service.recipient_summary

    async def spy_sessions(handles):
        nonlocal batch_calls
        batch_calls += 1
        batched_handles.append(set(handles))
        return await orig_sessions(handles)

    async def spy_session(handle):
        single_handles.append(handle)
        return await orig_session(handle)

    async def spy_summary(caller, task):
        nonlocal per_task_summary_calls
        per_task_summary_calls += 1
        return await orig_summary(caller, task)

    monkeypatch.setattr(env.service._dir, "sessions", spy_sessions)
    monkeypatch.setattr(env.service._dir, "session", spy_session)
    monkeypatch.setattr(env.service, "recipient_summary", spy_summary)

    sent_list = sender.call(env.keys.claude, "a2a_inbox", {"sent": True})
    assert not sent_list.is_error, sent_list.text
    assert len(sent_list.tasks) == 3

    assert batch_calls == 1
    assert batched_handles == [{H_CLAUDE2, h_other}]
    assert H_CLAUDE2 not in single_handles
    assert h_other not in single_handles
    assert per_task_summary_calls == 0

    by_id = {t["task_id"]: t for t in sent_list.tasks}
    expected_r2 = {
        "handle": H_CLAUDE2,
        "card": CARD_CLAUDE,
        "alias": "reviewer",
        "state": "working",
        "state_at": working_at_iso,
        "liveness": "active",
    }
    expected_r3 = {
        "handle": h_other,
        "card": CARD_CLAUDE,
        "alias": None,
        "state": "idle",
        "state_at": idle_at_iso,
        "liveness": "active",
    }
    assert by_id[t1]["recipient"] == expected_r2
    assert by_id[t2]["recipient"] == expected_r2
    assert by_id[t3]["recipient"] == expected_r3

