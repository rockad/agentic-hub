"""Z27 (B15): `bin/a2a-register start` sends the id of a Claude Code background job as `job_id`.

The id is the last component of `CLAUDE_JOB_DIR` (`~/.claude/jobs/<id>`, set in a background job's
environment, which a hook inherits: reported from the Claude Code 2.1.332 binary, where the hook
environment and the tool-shell environment come from the same base, and seen in a tool shell of a
background job; live check L9 in docs/specs/claude-hooks.md). It is display only: `a2a_peers` shows it
next to the handle; it is never an address, never part of a handle and never read for authentication.

The first half drives the script against a stub (no Docker); the second runs it against the real server.
"""

from __future__ import annotations

import pytest

pytestmark = pytest.mark.hooks

import json

from hook_helpers import (
    CARD,
    SID,
    hook_env,  # noqa: F401  (fixture)
    hook_json,
    plugin_file,
    run_script,
    session_reply,
    stub,  # noqa: F401  (fixture)
)
from mcp_helpers import CARD_CLAUDE
from test_hooks_e2e import real, scripts, sessions  # noqa: F401  (fixtures and helper)
from test_wake_e2e import served  # noqa: F401  (fixture: a real server on a real socket)


@pytest.fixture
def register_script():
    return plugin_file("bin/a2a-register")


def start(script, stub, hook_env, **extra):
    stub.script("/sessions", session_reply())
    r = run_script(script, ["start"], stdin=hook_json("SessionStart", source="startup"), env=hook_env(stub.url, **extra))
    assert r.returncode == 0 and r.stderr == "", r
    assert "Your session handle is" in r.stdout  # the registration went through whatever job id was or was not sent
    (req,) = stub.requests("/sessions")
    return json.loads(req.body)


def test_a_background_job_sends_its_id(register_script, stub, hook_env):
    body = start(register_script, stub, hook_env, CLAUDE_JOB_DIR="/home/user/.claude/jobs/0a1b2c3d")
    assert body == {"card": CARD, "harness_session_id": SID, "job_id": "0a1b2c3d"}


def test_a_trailing_slash_is_ignored(register_script, stub, hook_env):
    assert start(register_script, stub, hook_env, CLAUDE_JOB_DIR="/home/user/.claude/jobs/0a1b2c3d/")["job_id"] == "0a1b2c3d"


@pytest.mark.parametrize("job_dir", [None, "", "jobs/0a1b2c3d", "0a1b2c3d", "/", "//"], ids=repr)
def test_an_attended_session_or_a_non_path_sends_no_job_id(register_script, stub, hook_env, job_dir):
    extra = {} if job_dir is None else {"CLAUDE_JOB_DIR": job_dir}
    assert start(register_script, stub, hook_env, **extra) == {"card": CARD, "harness_session_id": SID}


@pytest.mark.parametrize(
    "job_dir",
    [
        "/x/jobs/a b",
        '/x/jobs/a"b',
        "/x/jobs/a;b",
        "/x/jobs/$(id)",
        "/x/jobs/`id`",
        "/x/jobs/a_b",
        "/x/jobs/a.b",
        "/x/jobs/" + "a" * 33,
        "/x/jobs/é",
        "/x/jobs/a\nb",
    ],
)
def test_a_job_id_outside_the_token_grammar_is_not_sent(register_script, stub, hook_env, job_dir):
    assert start(register_script, stub, hook_env, CLAUDE_JOB_DIR=job_dir) == {"card": CARD, "harness_session_id": SID}


def test_the_longest_allowed_id_is_sent(register_script, stub, hook_env):
    assert start(register_script, stub, hook_env, CLAUDE_JOB_DIR="/x/jobs/" + "a" * 32)["job_id"] == "a" * 32


def test_the_end_hook_sends_no_job_id(register_script, stub, hook_env):
    stub.script("/sessions/end", session_reply())
    r = run_script(register_script, ["end"], stdin=hook_json("SessionEnd"), env=hook_env(stub.url, CLAUDE_JOB_DIR="/x/jobs/0a1b2c3d"))
    assert r.returncode == 0
    (req,) = stub.requests("/sessions/end")
    assert json.loads(req.body) == {"card": CARD, "harness_session_id": SID}


# ----------------------------------------------- against the real server -----------------------------------------------


def test_the_hook_and_the_real_server_show_the_job_in_the_listing_and_in_a2a_peers(scripts, real):
    r = run_script(
        scripts["a2a-register"],
        ["start"],
        stdin=hook_json("SessionStart", source="startup", session_title="job-e2e"),
        env=real(CLAUDE_JOB_DIR="/home/user/.claude/jobs/0a1b2c3d"),
    )
    assert r.returncode == 0 and r.stderr == "", r
    handle = f"{CARD_CLAUDE}/job-e2e~{SID[:8]}"
    (row,) = sessions(real, handle=handle)
    assert row["job"] == "0a1b2c3d"
    # The handle did not change with the job id, and a second session of the same card without one shows null.
    r2 = run_script(
        scripts["a2a-register"],
        ["start"],
        stdin=hook_json("SessionStart", sid="5b7e1a90-0000-4000-8000-00000000beef", source="startup", session_title="attended-e2e"),
        env=real(),
    )
    assert r2.returncode == 0, r2
    jobs = {s["handle"]: s["job"] for s in sessions(real)}
    assert jobs == {handle: "0a1b2c3d", f"{CARD_CLAUDE}/attended-e2e~5b7e1a90": None}
