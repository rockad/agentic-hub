"""Security invariant (spec 12.4): an approval is bound to one session only."""

from __future__ import annotations

from conftest import run
from coordination.admin.review import ReviewAdmin
from mcp_helpers import CARD_CLAUDE, H_CLAUDE, H_CLAUDE2, make_env


def test_sibling_on_same_card_sees_no_approval_and_cannot_claim_or_respond(pg_db):
    env = make_env(pg_db)
    h_sender = f"{CARD_CLAUDE}/sender~cccc0001"
    env.add_session(h_sender, harness_session_id="sid-sender")
    env.add_session(H_CLAUDE, harness_session_id="sid-target")
    env.add_session(H_CLAUDE2, harness_session_id="sid-sibling")

    app = env.app()
    env.service.bind_is_connected(app.state.mcp.sessions.has_bound_session)

    c_sender = env.client(app)
    c_sender.initialize(env.keys.claude)
    assert not c_sender.call(env.keys.claude, "a2a_hello", {"handle": h_sender}).is_error

    c_target = env.client(app)
    c_target.initialize(env.keys.claude)
    assert not c_target.call(env.keys.claude, "a2a_hello", {"handle": H_CLAUDE}).is_error

    c_sib = env.client(app)
    c_sib.initialize(env.keys.claude_other)
    assert not c_sib.call(env.keys.claude_other, "a2a_hello", {"handle": H_CLAUDE2}).is_error

    tid = c_sender.call(env.keys.claude, "a2a_send", {"to": CARD_CLAUDE, "text": "run check"}).data["task_id"]
    inbox_t = c_target.call(env.keys.claude, "a2a_inbox")
    assert any(t["task_id"] == tid for t in inbox_t.tasks)
    assert not c_target.call(
        env.keys.claude, "a2a_respond", {"task_id": tid, "state": "input_required", "text": "confirm?"}
    ).is_error

    review = ReviewAdmin(env.service, env.store)
    shown = run(review.show({"task_id": tid, "page": 1}))
    nonce = shown["nonce"]
    run(
        review.approve(
            {"task_id": tid, "scope": "verify", "phrase": f"approve {tid[-6:]} verify {nonce}"},
            "admin:uid1000",
        )
    )

    sib_inbox = c_sib.call(env.keys.claude_other, "a2a_inbox")
    assert all(t["task_id"] != tid for t in sib_inbox.tasks)
    sib_get = c_sib.call(env.keys.claude_other, "a2a_get", {"task_id": tid})
    assert sib_get.is_error or "approval" not in sib_get.tasks[0]
    sib_resp = c_sib.call(env.keys.claude_other, "a2a_respond", {"task_id": tid, "state": "working"})
    assert sib_resp.is_error and sib_resp.data["error"] in ("already_claimed", "forbidden")

    target_inbox = c_target.call(env.keys.claude, "a2a_inbox")
    approved_tasks = [t for t in target_inbox.tasks if t["task_id"] == tid]
    assert len(approved_tasks) == 1
    assert approved_tasks[0]["approval"]["scope"] == "verify"
