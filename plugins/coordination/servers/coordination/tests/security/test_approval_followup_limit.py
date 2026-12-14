"""WS5 security red test (spec 4.3, 7.4, 10, 12.4 M-3, R-m5): approval.max_followups limit & concurrency."""

from __future__ import annotations

import asyncio
import uuid

import pytest
import sqlalchemy as sa
from a2a.types import a2a_pb2 as pb
from conftest import run
from coordination.config import Config, ConfigError
from mcp_helpers import CARD_CLAUDE, H_CLAUDE, H_CLAUDE2, local_caller, make_env


def _send_follow(env, sender, task, text: str):
    follow = pb.Message(message_id=str(uuid.uuid4()), context_id=task.context_id, task_id=task.id, role=pb.Role.ROLE_USER)
    follow.parts.add(text=text)
    return env.service.send_message(sender, CARD_CLAUDE, follow)


def _approve_task(env, app, task_id: str) -> None:
    from coordination.admin.protocol import PHRASE_CHARS
    from coordination.admin.review import ReviewAdmin

    admin = ReviewAdmin(
        env.service,
        env.store,
        engine=env.engine,
        clock=env.clock,
        is_connected=app.state.mcp.sessions.has_bound_session,
    )

    async def do_approve():
        shown = await admin.show({"task_id": task_id})
        await admin.approve(
            {
                "task_id": task_id,
                "scope": "read",
                "phrase": f"approve {task_id[-PHRASE_CHARS:]} read {shown['nonce']}",
            },
            "admin:uid1000",
        )

    run(do_approve())


def test_followup_limit_ends_approval_on_excess_and_zero_forbids_carry_over(pg_db):
    from coordination import tunables
    from coordination.store.tables import task_approvals

    env = make_env(pg_db, approval_max_followups=2)
    tunables.install(env.config)
    try:
        env.add_session(H_CLAUDE)
        env.add_session(H_CLAUDE2)
        app = env.app()
        env.service.bind_is_connected(app.state.mcp.sessions.has_bound_session)

        c_recip = env.client(app)
        c_recip.initialize(env.keys.claude)
        assert not c_recip.call(env.keys.claude, "a2a_hello", {"handle": H_CLAUDE}).is_error

        sender = local_caller(CARD_CLAUDE, H_CLAUDE2)
        task = env.send(sender, H_CLAUDE, "start")
        run(env.service.respond(local_caller(CARD_CLAUDE, H_CLAUDE), task.id, "input_required", text="need ok"))
        _approve_task(env, app, task.id)

        run(_send_follow(env, sender, task, "f1"))
        assert "approval" in c_recip.call(env.keys.claude, "a2a_get", {"task_id": task.id}).tasks[0]
        run(_send_follow(env, sender, task, "f2"))
        assert "approval" in c_recip.call(env.keys.claude, "a2a_get", {"task_id": task.id}).tasks[0]

        # Follow-up 3 exceeds max_followups=2 -> plain delivery, ends approval with followup_limit
        run(_send_follow(env, sender, task, "f3"))
        got = c_recip.call(env.keys.claude, "a2a_get", {"task_id": task.id}).tasks[0]
        assert "approval" not in got

        async def read_row(tid: str):
            async with env.engine.connect() as conn:
                return (await conn.execute(sa.select(task_approvals).where(task_approvals.c.task_id == tid))).one()

        row = run(read_row(task.id))
        assert row.ended_at is not None and row.end_reason == "followup_limit"
    finally:
        tunables.reset()

    # max_followups = 0 means first follow-up ends approval immediately
    env_zero = make_env(pg_db, approval_max_followups=0)
    tunables.install(env_zero.config)
    try:
        env_zero.add_session(H_CLAUDE)
        env_zero.add_session(H_CLAUDE2)
        app0 = env_zero.app()
        env_zero.service.bind_is_connected(app0.state.mcp.sessions.has_bound_session)
        c0 = env_zero.client(app0)
        c0.initialize(env_zero.keys.claude)
        assert not c0.call(env_zero.keys.claude, "a2a_hello", {"handle": H_CLAUDE}).is_error
        t0 = env_zero.send(sender, H_CLAUDE, "zero")
        run(env_zero.service.respond(local_caller(CARD_CLAUDE, H_CLAUDE), t0.id, "input_required", text="need ok"))
        _approve_task(env_zero, app0, t0.id)
        run(_send_follow(env_zero, sender, t0, "first"))
        assert "approval" not in c0.call(env_zero.keys.claude, "a2a_get", {"task_id": t0.id}).tasks[0]
    finally:
        tunables.reset()


def test_concurrent_followups_at_limit_serialize_without_exceeding_cap(pg_db):
    from coordination import tunables
    from coordination.store.tables import task_approvals

    env = make_env(pg_db, approval_max_followups=1)
    tunables.install(env.config)
    try:
        env.add_session(H_CLAUDE)
        env.add_session(H_CLAUDE2)
        app = env.app()
        env.service.bind_is_connected(app.state.mcp.sessions.has_bound_session)
        c_recip = env.client(app)
        c_recip.initialize(env.keys.claude)
        assert not c_recip.call(env.keys.claude, "a2a_hello", {"handle": H_CLAUDE}).is_error

        sender = local_caller(CARD_CLAUDE, H_CLAUDE2)
        task = env.send(sender, H_CLAUDE, "race")
        run(env.service.respond(local_caller(CARD_CLAUDE, H_CLAUDE), task.id, "input_required", text="need ok"))
        _approve_task(env, app, task.id)

        async def race():
            await asyncio.gather(
                _send_follow(env, sender, task, "concurrent-a"),
                _send_follow(env, sender, task, "concurrent-b"),
            )

        run(race())

        async def read_row():
            async with env.engine.connect() as conn:
                return (await conn.execute(sa.select(task_approvals).where(task_approvals.c.task_id == task.id))).one()

        row = run(read_row())
        assert row.ended_at is not None and row.end_reason == "followup_limit"
    finally:
        tunables.reset()


@pytest.mark.parametrize("bad", [-1, 51, "2", True])
def test_approval_max_followups_out_of_range_refused_loudly(bad):
    with pytest.raises(ConfigError, match="approval_max_followups"):
        Config.from_data({"server": {"approval_max_followups": bad}})
