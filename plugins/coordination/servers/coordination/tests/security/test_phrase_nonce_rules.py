"""Security invariant (R-m3, R2-m2, spec 12.4): view-bound nonce and `phrase_locked` rules."""

from __future__ import annotations

import pytest
import sqlalchemy as sa
from conftest import run
from coordination.admin.protocol import AdminError
from coordination.admin.review import ReviewAdmin
from mcp_helpers import H_CLAUDE, H_CLAUDE2, make_env, peer_caller

BAD_NONCE_CHARS = set("0O1Il")


def _setup_awaiting(env, handle=H_CLAUDE, sid="sid-t"):
    env.add_session(handle, harness_session_id=sid)
    env.add_session(H_CLAUDE2, harness_session_id="sid-s")
    app = env.app()
    env.service.bind_is_connected(app.state.mcp.sessions.has_bound_session)
    c_t = env.client(app)
    c_t.initialize(env.keys.claude)
    assert not c_t.call(env.keys.claude, "a2a_hello", {"handle": handle}).is_error
    c_s = env.client(app)
    c_s.initialize(env.keys.claude)
    assert not c_s.call(env.keys.claude, "a2a_hello", {"handle": H_CLAUDE2}).is_error
    tid = c_s.call(env.keys.claude, "a2a_send", {"to": handle, "text": "work"}).data["task_id"]
    assert not c_t.call(
        env.keys.claude, "a2a_respond", {"task_id": tid, "state": "input_required", "text": "q?"}
    ).is_error
    return tid


def test_nonce_alphabet_replacement_single_use_and_invalidation_on_wrong_phrase(pg_db):
    env = make_env(pg_db)
    tid = _setup_awaiting(env)
    review = ReviewAdmin(env.service, env.store)

    s1 = run(review.show({"task_id": tid, "page": 1}))
    n1 = s1["nonce"]
    assert isinstance(n1, str) and len(n1) >= 6
    assert not (set(n1) & BAD_NONCE_CHARS)

    # New review.show replaces prior nonce
    s2 = run(review.show({"task_id": tid, "page": 1}))
    n2 = s2["nonce"]
    assert n2 != n1
    with pytest.raises(AdminError):
        run(review.approve({"task_id": tid, "scope": "read", "phrase": f"approve {tid[-6:]} read {n1}"}, "admin:uid1000"))

    # After 1 wrong phrase/scope, even n2 is invalidated (must re-show for n3)
    s3 = run(review.show({"task_id": tid, "page": 1}))
    n3 = s3["nonce"]
    with pytest.raises(AdminError):
        run(review.approve({"task_id": tid, "scope": "read", "phrase": f"approve {tid[-6:]} edit {n3}"}, "admin:uid1000"))
    with pytest.raises(AdminError):
        run(review.approve({"task_id": tid, "scope": "read", "phrase": f"approve {tid[-6:]} read {n3}"}, "admin:uid1000"))

    # Fresh nonce works once and cannot be replayed
    s4 = run(review.show({"task_id": tid, "page": 1}))
    n4 = s4["nonce"]
    run(review.approve({"task_id": tid, "scope": "read", "phrase": f"approve {tid[-6:]} read {n4}"}, "admin:uid1000"))
    with pytest.raises(AdminError):
        run(review.approve({"task_id": tid, "scope": "read", "phrase": f"approve {tid[-6:]} read {n4}"}, "admin:uid1000"))


def test_five_wrong_approve_phrases_lock_approve_but_not_revoke_release_or_deny(pg_db):
    env = make_env(pg_db)
    tid = _setup_awaiting(env)
    held1 = env.send(peer_caller(), H_CLAUDE, "held 1")
    held2 = env.send(peer_caller(), H_CLAUDE, "held 2")
    review = ReviewAdmin(env.service, env.store)

    for _ in range(5):
        run(review.show({"task_id": tid, "page": 1}))
        with pytest.raises(AdminError):
            run(review.approve({"task_id": tid, "scope": "read", "phrase": "approve wrong read xxxxxx"}, "admin:uid1000"))

    # 6th attempt -> phrase_locked even with a valid nonce
    s_ok = run(review.show({"task_id": tid, "page": 1}))
    with pytest.raises(AdminError) as exc:
        run(
            review.approve(
                {"task_id": tid, "scope": "read", "phrase": f"approve {tid[-6:]} read {s_ok['nonce']}"},
                "admin:uid1000",
            )
        )
    assert exc.value.code == "phrase_locked"

    from coordination.store.tables import task_approvals

    async def count_approvals():
        async with env.engine.connect() as conn:
            return (await conn.execute(sa.select(sa.func.count()).select_from(task_approvals))).scalar_one()

    assert run(count_approvals()) == 0

    # review release and review deny still work during phrase_locked, and wrong phrases on them don't lock
    run(review.show({"task_id": held1.id, "page": 1}))
    run(review.release({"task_id": held1.id, "phrase": f"release {held1.id[-6:]}"}, "admin:uid1000"))
    run(review.deny({"task_id": held2.id, "phrase": f"deny {held2.id[-6:]}"}, "admin:uid1000"))

    # Wait 61 s -> approve unlocks; revoke wrong phrases never lock
    env.clock.advance(seconds=61)
    s_unlock = run(review.show({"task_id": tid, "page": 1}))
    run(
        review.approve(
            {"task_id": tid, "scope": "read", "phrase": f"approve {tid[-6:]} read {s_unlock['nonce']}"},
            "admin:uid1000",
        )
    )
    for _ in range(6):
        with pytest.raises(AdminError):
            run(review.revoke({"task_id": tid, "phrase": "revoke wrong0"}, "admin:uid1000"))
    rev = run(review.revoke({"task_id": tid, "phrase": f"revoke {tid[-6:]}"}, "admin:uid1000"))
    assert rev["revoked"] is True
