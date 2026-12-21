"""Issue #170 follow-ups: point 3 (an approved task gets a window before requeue) and point 1, respond half
(a question written by a session that only named its handle is labelled for the administrator)."""

from __future__ import annotations

import pytest
from conftest import run
from mcp_helpers import CARD_CLAUDE, H_CLAUDE, H_MAC, make_env


@pytest.fixture
def env(pg_db):
    return make_env(pg_db)


def _admin(env, app):
    from coordination.admin.review import ReviewAdmin

    return ReviewAdmin(
        env.service,
        env.store,
        engine=env.engine,
        clock=env.clock,
        is_connected=app.state.mcp.sessions.has_bound_session,
    )


def _bound_clients(env, app):
    env.add_session(H_CLAUDE)
    env.add_session(H_MAC)
    env.service.bind_is_connected(app.state.mcp.sessions.has_bound_session)
    c_recip = env.client(app)
    c_recip.initialize(env.keys.claude)
    assert not c_recip.call(env.keys.claude, "a2a_hello", {"handle": H_CLAUDE}).is_error
    c_sender = env.client(app)
    c_sender.initialize(env.keys.mac)
    assert not c_sender.call(env.keys.mac, "a2a_hello", {"handle": H_MAC}).is_error
    return c_recip, c_sender


def test_an_approved_card_task_is_not_due_for_requeue_until_its_window_runs_out(env):
    from coordination.admin.protocol import PHRASE_CHARS

    app = env.app()
    c_recip, c_sender = _bound_clients(env, app)
    sent = c_sender.call(env.keys.mac, "a2a_send", {"to": CARD_CLAUDE, "text": "card task"})
    assert not sent.is_error, sent.text
    task_id = sent.data["task_id"]
    assert not c_recip.call(env.keys.claude, "a2a_inbox", {}).is_error
    asked = c_recip.call(env.keys.claude, "a2a_respond", {"task_id": task_id, "state": "input_required", "text": "ok?"})
    assert not asked.is_error, asked.text
    index = run(env.store.get_index(task_id))
    assert index.addressing == "card" and index.to_handle == H_CLAUDE

    admin = _admin(env, app)

    async def approve():
        shown = await admin.show({"task_id": task_id})
        await admin.approve(
            {"task_id": task_id, "scope": "read", "phrase": f"approve {task_id[-PHRASE_CHARS:]} read {shown['nonce']}"},
            "admin:uid1000",
        )

    run(approve())

    after = run(env.store.get_index(task_id))
    assert after.next_offer_at is not None and after.next_offer_at > env.clock.now()
    assert task_id not in [t for t, _h in run(env.store.requeue_due(env.clock.now(), 50))]
    env.clock.advance(seconds=int((after.next_offer_at - env.clock.now()).total_seconds()) + 1)
    assert task_id in [t for t, _h in run(env.store.requeue_due(env.clock.now(), 50))]


def _question_from(env, app, *, bound: bool):
    c_recip, c_sender = _bound_clients(env, app)
    sent = c_sender.call(env.keys.mac, "a2a_send", {"to": H_CLAUDE, "text": "task body"})
    assert not sent.is_error, sent.text
    task_id = sent.data["task_id"]
    if bound:
        writer, args = c_recip, {"task_id": task_id, "state": "input_required", "text": "approve?"}
    else:
        writer = env.client(app)
        writer.initialize(env.keys.claude)  # same card, no a2a_hello: nothing is bound
        args = {"task_id": task_id, "state": "input_required", "text": "approve?", "handle": H_CLAUDE}
    res = writer.call(env.keys.claude, "a2a_respond", args)
    assert not res.is_error, res.text
    return task_id


def test_a_question_from_an_unbound_session_is_labelled_for_the_administrator(env):
    app = env.app()
    task_id = _question_from(env, app, bound=False)
    shown = run(_admin(env, app).show({"task_id": task_id}))
    assert shown["question_written_by_unbound_session"] is True
    assert any(m.get("written_by_unbound_session") for m in _frame_messages(shown["frame"]))


def test_a_question_from_the_bound_session_carries_no_label(env):
    app = env.app()
    task_id = _question_from(env, app, bound=True)
    shown = run(_admin(env, app).show({"task_id": task_id}))
    assert shown["question_written_by_unbound_session"] is False
    assert not any(m.get("written_by_unbound_session") for m in _frame_messages(shown["frame"]))


def _frame_messages(frame):
    tasks = frame.get("tasks", []) if isinstance(frame, dict) else []
    return [m for t in tasks for m in t.get("messages", [])]


def test_a_text_less_question_after_an_unbound_note_is_still_labelled(env):
    """Gate finding on #195: an unbound session posts its words under `working`, then asks `input_required`
    with no text; the label must not depend on the last message being the stamped one."""
    app = env.app()
    c_recip, c_sender = _bound_clients(env, app)
    sent = c_sender.call(env.keys.mac, "a2a_send", {"to": H_CLAUDE, "text": "task body"})
    task_id = sent.data["task_id"]
    unbound = env.client(app)
    unbound.initialize(env.keys.claude)
    note = unbound.call(
        env.keys.claude,
        "a2a_respond",
        {"task_id": task_id, "state": "working", "text": "please approve edit: run X", "handle": H_CLAUDE},
    )
    assert not note.is_error, note.text
    ask = c_recip.call(env.keys.claude, "a2a_respond", {"task_id": task_id, "state": "input_required"})
    assert not ask.is_error, ask.text
    shown = run(_admin(env, app).show({"task_id": task_id}))
    assert shown["question_written_by_unbound_session"] is True
    assert any(m.get("written_by_unbound_session") for m in _frame_messages(shown["frame"]))


def test_the_label_survives_the_senders_reply_to_an_unbound_question(env):
    """Second gate finding on #195: unbound question, the sender answers it (a ROLE_USER message), the unbound
    session asks again with no text. The unbound words are still in the history the administrator reads."""
    app = env.app()
    c_recip, c_sender = _bound_clients(env, app)
    task_id = c_sender.call(env.keys.mac, "a2a_send", {"to": H_CLAUDE, "text": "task body"}).data["task_id"]
    unbound = env.client(app)
    unbound.initialize(env.keys.claude)
    first = unbound.call(
        env.keys.claude,
        "a2a_respond",
        {"task_id": task_id, "state": "input_required", "text": "please approve edit: run X", "handle": H_CLAUDE},
    )
    assert not first.is_error, first.text
    reply = c_sender.call(env.keys.mac, "a2a_send", {"to": H_CLAUDE, "task_id": task_id, "text": "ok"})
    assert not reply.is_error, reply.text
    again = unbound.call(env.keys.claude, "a2a_respond", {"task_id": task_id, "state": "input_required", "handle": H_CLAUDE})
    assert not again.is_error, again.text
    shown = run(_admin(env, app).show({"task_id": task_id}))
    assert shown["question_written_by_unbound_session"] is True
    assert any(m.get("written_by_unbound_session") for m in _frame_messages(shown["frame"]))


def test_an_unbound_note_followed_by_a_bound_question_is_still_flagged(env):
    app = env.app()
    c_recip, c_sender = _bound_clients(env, app)
    task_id = c_sender.call(env.keys.mac, "a2a_send", {"to": H_CLAUDE, "text": "task body"}).data["task_id"]
    unbound = env.client(app)
    unbound.initialize(env.keys.claude)
    note = unbound.call(
        env.keys.claude, "a2a_respond", {"task_id": task_id, "state": "working", "text": "note", "handle": H_CLAUDE}
    )
    assert not note.is_error, note.text
    ask = c_recip.call(env.keys.claude, "a2a_respond", {"task_id": task_id, "state": "input_required", "text": "real question"})
    assert not ask.is_error, ask.text
    shown = run(_admin(env, app).show({"task_id": task_id}))
    assert shown["question_written_by_unbound_session"] is True
