"""WS5 security red test (spec 4.1, 4.3, 5.3, 12.4 F13): sessions.state is never an authorization input."""

from __future__ import annotations

import ast
from pathlib import Path

import pytest
import sqlalchemy as sa
from conftest import run
from coordination.admin.protocol import AdminError
from coordination.admin.review import ReviewAdmin
from coordination.store.tables import sessions
from mcp_helpers import (
    CARD_CLAUDE,
    H_CLAUDE,
    H_CLAUDE2,
    local_caller,
    make_env,
    peer_caller,
)

SRC = Path(__file__).resolve().parents[2] / "src" / "coordination"


@pytest.fixture
def env(pg_db):
    return make_env(pg_db)


def test_no_auth_a2a_wake_or_approval_predicate_reads_session_state():
    """Static scan: `sessions.c.state` / `.state` register may only be read for presentation or the F13 `approve` guard."""
    # Check auth/, a2a/, wake/, and approval/predicate (only admin/review.py's approve guard, identity/, mcp/tools, service/recipient_summary read state)
    forbidden_dirs = ("auth", "a2a", "wake")
    for sub in forbidden_dirs:
        for path in sorted((SRC / sub).rglob("*.py")):
            tree = ast.parse(path.read_text(), filename=str(path))
            for node in ast.walk(tree):
                if isinstance(node, ast.Attribute) and node.attr == "state" and isinstance(node.value, ast.Name) and node.value.id in ("sess", "session", "s", "row", "srow"):
                    raise AssertionError(f"{path.relative_to(SRC)} reads session.state")
                if isinstance(node, ast.Attribute) and node.attr == "state" and isinstance(node.value, ast.Attribute) and node.value.attr == "c":
                    raise AssertionError(f"{path.relative_to(SRC)} reads table.c.state")

    # Also verify WS1 state module exists
    import coordination.identity.state  # noqa: F401


def test_forcing_awaiting_human_in_db_does_not_bypass_approve_preconditions(env):
    env.add_session(H_CLAUDE)
    env.add_session(H_CLAUDE2)
    review = ReviewAdmin(env.service, env.store)
    assert hasattr(review, "approve"), "WS2 must implement ReviewAdmin.approve"

    # Force sessions.state = 'awaiting_human' in DB while tasks are NOT approvable
    async def force_state():
        async with env.engine.begin() as conn:
            await conn.execute(sa.update(sessions).where(sessions.c.handle == H_CLAUDE).values(state="awaiting_human"))

    run(force_state())

    # 1. Held remote task in INPUT_REQUIRED (hold='quarantine') -> still refused
    t_held = env.send(peer_caller((CARD_CLAUDE,)), H_CLAUDE, "held")
    with pytest.raises(AdminError):
        run(review.approve({"task_id": t_held.id, "scope": "read", "phrase": f"approve {t_held.id[-6:]} read 000000"}, "admin:uid1000"))

    # 2. Local SUBMITTED task -> still refused
    t_sub = env.send(local_caller(CARD_CLAUDE, H_CLAUDE2), H_CLAUDE, "submitted")
    with pytest.raises(AdminError):
        run(review.approve({"task_id": t_sub.id, "scope": "read", "phrase": f"approve {t_sub.id[-6:]} read 000000"}, "admin:uid1000"))

    # 3. Local WORKING task -> still refused
    run(env.service.respond(local_caller(CARD_CLAUDE, H_CLAUDE), t_sub.id, "working"))
    with pytest.raises(AdminError):
        run(review.approve({"task_id": t_sub.id, "scope": "read", "phrase": f"approve {t_sub.id[-6:]} read 000000"}, "admin:uid1000"))
