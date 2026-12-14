"""WS5 security red test (spec 5.2, 5.3, 12.4 Reading S): remote-origin tasks never approve; no release-act."""

from __future__ import annotations

import io

import pytest
from admin_helpers import FakeClient, FakeTerminal, factory
from conftest import run
from coordination.admin.protocol import COMMANDS, AdminError
from coordination.admin.review import ReviewAdmin
from coordination.cli import build_parser, main
from mcp_helpers import CARD_CLAUDE, H_CLAUDE, local_caller, make_env, peer_caller


@pytest.fixture
def env(pg_db):
    return make_env(pg_db)


def test_review_approve_refuses_remote_origin_tasks_whether_held_or_released(env):
    env.add_session(H_CLAUDE)
    peer = peer_caller((CARD_CLAUDE,))
    task = env.send(peer, H_CLAUDE, "remote request")
    review = ReviewAdmin(env.service, env.store)

    assert hasattr(review, "approve"), "WS2 must add ReviewAdmin.approve"

    # 1. Held remote task (QUARANTINED) -> refused
    with pytest.raises(AdminError):
        run(review.approve({"task_id": task.id, "scope": "read", "phrase": f"approve {task.id[-6:]} read 000000"}, "admin:uid1000"))

    # 2. Released remote task in INPUT_REQUIRED -> STILL refused (Reading S)
    from coordination.service import ReleaseGate

    run(env.service.release_hold(task.id, actor="admin:uid1000", gate=ReleaseGate(history_len=1, total_pages=1)))
    run(env.service.respond(local_caller(CARD_CLAUDE, H_CLAUDE), task.id, "input_required", text="clarify"))

    with pytest.raises(AdminError):
        run(review.approve({"task_id": task.id, "scope": "read", "phrase": f"approve {task.id[-6:]} read 000000"}, "admin:uid1000"))


def test_no_release_act_command_exists_in_protocol_or_cli():
    assert "review.release_act" not in COMMANDS
    assert "review.release-act" not in COMMANDS

    parser = build_parser()
    for bad in (["review", "release-act", "t1"], ["review", "release_act", "t1"]):
        with pytest.raises(SystemExit) as exc:
            parser.parse_args(bad)
        assert exc.value.code == 2

    out, err = io.StringIO(), io.StringIO()
    with pytest.raises(SystemExit) as exc:
        main(
            ["review", "release-act", "t1"],
            environ={"A2A_CONFIG_FILE": "/nonexistent"},
            terminal=FakeTerminal(),
            client_factory=factory(FakeClient()),
            out=out,
            err=err,
        )
    assert exc.value.code == 2
