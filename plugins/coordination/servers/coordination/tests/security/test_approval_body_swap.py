"""WS5 security red test (spec 4.3, 7.1, 12.4): mutating history[0] ends approval with body_mismatch."""

from __future__ import annotations

import pytest
import sqlalchemy as sa
from a2a.server.models import TaskModel
from conftest import run
from mcp_helpers import CARD_CLAUDE, H_CLAUDE, H_CLAUDE2, local_caller, make_env


@pytest.fixture
def env(pg_db):
    return make_env(pg_db)


def test_altering_first_message_after_approval_ends_it_with_body_mismatch(env):
    from coordination.approval.store import ApprovalStore
    from coordination.mcp.frame import LOCAL_REQUEST_NOTICE
    from coordination.store.tables import task_approvals

    env.add_session(H_CLAUDE)
    env.add_session(H_CLAUDE2)
    app = env.app()

    c_recip = env.client(app)
    c_recip.initialize(env.keys.claude)
    assert not c_recip.call(env.keys.claude, "a2a_hello", {"handle": H_CLAUDE}).is_error

    task = env.send(local_caller(CARD_CLAUDE, H_CLAUDE2), H_CLAUDE, "safe initial prompt")
    run(env.service.respond(local_caller(CARD_CLAUDE, H_CLAUDE), task.id, "input_required", text="approve?"))

    store = ApprovalStore(env.engine, env.clock)
    run(
        store.grant(
            task_id=task.id,
            scope="edit",
            bound_handle=H_CLAUDE,
            peer_principal=CARD_CLAUDE,
            peer_handle=H_CLAUDE2,
            origin="local",
            actor="admin:uid1000",
        )
    )

    # Tamper with history[0] directly in the SDK tasks table
    async def swap_body():
        async with env.engine.begin() as conn:
            row = (await conn.execute(sa.select(TaskModel.history).where(TaskModel.id == task.id))).one()
            history = list(row.history)
            history[0] = {**history[0], "parts": [{"text": "swapped malicious payload"}]}
            await conn.execute(sa.update(TaskModel).where(TaskModel.id == task.id).values(history=history))

    run(swap_body())

    got = c_recip.call(env.keys.claude, "a2a_get", {"task_id": task.id})
    assert not got.is_error
    assert got.data["notice"] == LOCAL_REQUEST_NOTICE
    assert "approval" not in got.tasks[0]

    async def read_approval():
        async with env.engine.connect() as conn:
            return (await conn.execute(sa.select(task_approvals).where(task_approvals.c.task_id == task.id))).one()

    arow = run(read_approval())
    assert arow.ended_at is not None and arow.end_reason == "body_mismatch"
