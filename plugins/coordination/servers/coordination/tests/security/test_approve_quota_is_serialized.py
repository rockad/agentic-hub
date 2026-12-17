"""Security invariant (R-n1, spec 12.4): concurrent `approve` calls serialize on the session row lock."""

from __future__ import annotations

import asyncio

import sqlalchemy as sa
from conftest import run
from coordination import tunables
from coordination.admin.protocol import AdminError
from coordination.admin.review import ReviewAdmin
from coordination.service.errors import ApprovalRefused
from mcp_helpers import H_CLAUDE, H_CLAUDE2, make_env


def test_concurrent_approves_serialize_under_session_row_lock_at_quota_1(pg_db):
    env = make_env(pg_db, approval_max_active_per_session=1)
    tunables.install(env.config)
    env.add_session(H_CLAUDE, harness_session_id="sid-target")
    env.add_session(H_CLAUDE2, harness_session_id="sid-sender")
    app = env.app()
    env.service.bind_is_connected(app.state.mcp.sessions.has_bound_session)

    c_t = env.client(app)
    c_t.initialize(env.keys.claude)
    assert not c_t.call(env.keys.claude, "a2a_hello", {"handle": H_CLAUDE}).is_error

    c_s = env.client(app)
    c_s.initialize(env.keys.claude)
    assert not c_s.call(env.keys.claude, "a2a_hello", {"handle": H_CLAUDE2}).is_error

    t1 = c_s.call(env.keys.claude, "a2a_send", {"to": H_CLAUDE, "text": "task 1"}).data["task_id"]
    t2 = c_s.call(env.keys.claude, "a2a_send", {"to": H_CLAUDE, "text": "task 2"}).data["task_id"]
    assert not c_t.call(
        env.keys.claude, "a2a_respond", {"task_id": t1, "state": "input_required", "text": "q1?"}
    ).is_error
    assert not c_t.call(
        env.keys.claude, "a2a_respond", {"task_id": t2, "state": "input_required", "text": "q2?"}
    ).is_error

    review = ReviewAdmin(env.service, env.store)
    n1 = run(review.show({"task_id": t1, "page": 1}))["nonce"]
    n2 = run(review.show({"task_id": t2, "page": 1}))["nonce"]

    async def race():
        return await asyncio.gather(
            review.approve(
                {"task_id": t1, "scope": "read", "phrase": f"approve {t1[-6:]} read {n1}"},
                "admin:uid1000",
            ),
            review.approve(
                {"task_id": t2, "scope": "read", "phrase": f"approve {t2[-6:]} read {n2}"},
                "admin:uid1000",
            ),
            return_exceptions=True,
        )

    results = run(race())
    ok = [r for r in results if isinstance(r, dict)]
    errs = [r for r in results if isinstance(r, (AdminError, ApprovalRefused))]
    assert len(ok) == 1 and len(errs) == 1, results
    assert errs[0].code == "quota"

    from coordination.store.tables import task_approvals

    async def count():
        async with env.engine.connect() as conn:
            return (await conn.execute(sa.select(sa.func.count()).select_from(task_approvals))).scalar_one()

    assert run(count()) == 1
