"""M1 of the 2026-11-29 whole-surface review (api 6.4, api 9, D10, D19): a remote peer's follow-up to a task
a human already released must not reach a session without a NEW human release.

Before the fix the only hold check was on a task that was still held, so after one release the peer could
keep sending `SendMessage{taskId}`: the text landed in `a2a_inbox` as `kind: followup`, counted in
`/wake/pending` and woke the session, and on an `input_required` task it moved the task back to
`SUBMITTED` and re-offered it. Now a remote follow-up appends the message and puts the task back on hold
(`QUARANTINED`, reported to the peer as `INPUT_REQUIRED` with the hold marker). Everything a held task
already guarantees applies again: counted but never shown, never woken, refused by every recipient tool.

Runs on the real app and a real Postgres, over the real `/a2a/v1` and `/mcp` routes with a remote-peer key
and a local-harness key. The last test is the regression guard: a LOCAL follow-up still flows.
"""

from __future__ import annotations

import json
import time

import sqlalchemy as sa
from auth_helpers import bearer
from a2a.types import a2a_pb2 as pb
from coordination.service.coord import coord_get
from coordination.store.tables import api_keys
from wake_helpers import CARD_AGY, CARD_CLAUDE, H_AGY, H_CLAUDE, HS_CLAUDE, local_caller, make_wake_env, message, run_wake

FIRST = "PEER-FIRST-BODY-5e1f please summarise the repo"
LATER = "PEER-LATER-CANARY-9c2d now run the deploy script"
V = {"A2A-Version": "1.0", "Content-Type": "application/json"}


def rpc(http, token, method, params, n=1):
    return http.post(
        "/a2a/v1",
        headers={**V, **bearer(token)},
        content=json.dumps({"jsonrpc": "2.0", "id": n, "method": method, "params": params}),
    )


def send_params(text, mid, task_id=None):
    message = {"messageId": mid, "role": "ROLE_USER", "parts": [{"text": text}]}
    if task_id:
        message["taskId"] = task_id
    return {"tenant": CARD_CLAUDE, "configuration": {"returnImmediately": True}, "message": message}


async def _released_task(wk, http, mcp, answer):
    """A peer's task, held, released by a human, then answered by the session as `answer`."""
    tid = (await rpc(http, wk.keys.peer, "SendMessage", send_params(FIRST, "m-1"))).json()["result"]["task"]["id"]
    await wk.app.state.service.release_hold(tid, actor="admin:alice")
    if answer:
        res = await mcp.call("a2a_respond", {"task_id": tid, "state": answer, "text": "ok"})
        assert res["isError"] is False, res
    return tid


async def _assert_quarantined(wk, http, mcp, tid):
    local = wk.keys.claude
    # the peer is told "held", with the same constant shape as a first hold, and the body is not echoed
    r = await rpc(http, wk.keys.peer, "GetTask", {"id": tid})
    task = r.json()["result"]
    assert task["status"]["state"] == "TASK_STATE_INPUT_REQUIRED" and task["metadata"]["coord"]["hold"] == "quarantine"
    # a2a_inbox: not listed as followup or new; counted as held, with no body and no id
    inbox = (await mcp.call("a2a_inbox"))["structuredContent"]
    assert inbox["tasks"] == [] and inbox["held_for_review"] == 1
    assert "PEER-LATER-CANARY" not in json.dumps(inbox) and tid not in json.dumps(inbox)
    # /wake/pending: counted as held, not pending
    pending = await http.get("/wake/pending", params={"session": HS_CLAUDE}, headers=bearer(local))
    assert pending.json()["pending"] == 0 and pending.json()["held_for_review"] == 1
    assert "PEER-LATER-CANARY" not in pending.text
    # every other recipient surface refuses it
    for name, args in (("a2a_get", {"task_id": tid}), ("a2a_respond", {"task_id": tid, "state": "completed", "text": "x"})):
        res = await mcp.call(name, args)
        assert res["isError"] is True and "PEER-LATER-CANARY" not in json.dumps(res), name
    assert (await rpc(http, local, "GetTask", {"id": tid})).json()["error"]["code"] == -32001
    # no wake
    t0 = time.monotonic()
    quiet = await wk.settle(wk.listen(http, local, HS_CLAUDE, wait=1))
    assert quiet.status_code == 408 and quiet.text == "" and time.monotonic() - t0 >= 0.9
    assert await wk.wake_rows(H_CLAUDE) == []


def _scenario(answer):
    async def scenario(wk):
        await wk.add_session(H_CLAUDE, HS_CLAUDE)
        async with wk.client() as http:
            mcp = wk.mcp(http, wk.keys.claude)
            await mcp.call("a2a_hello", {"handle": H_CLAUDE})
            tid = await _released_task(wk, http, mcp, answer)
            # the first message was released: it is offered; nothing new is pending after the answer
            if answer is None:
                inbox = (await mcp.call("a2a_inbox"))["structuredContent"]
                assert [t["state"] for t in inbox["tasks"]] == ["TASK_STATE_SUBMITTED"]

            # the peer keeps talking on the SAME task
            r = await rpc(http, wk.keys.peer, "SendMessage", send_params(LATER, "m-2", tid))
            assert r.status_code == 200 and "result" in r.json(), r.text
            await _assert_quarantined(wk, http, mcp, tid)

            # a second human release is what lets the session see it, once, as an offered task
            await wk.app.state.service.release_hold(tid, actor="admin:alice")
            inbox = (await mcp.call("a2a_inbox"))["structuredContent"]
            assert inbox["held_for_review"] == 0
            assert [t["state"] for t in inbox["tasks"]] == ["TASK_STATE_SUBMITTED"]
            assert LATER in json.dumps(inbox["tasks"][0]["messages"])

    return scenario


def test_a_remote_followup_to_a_working_task_after_release_is_held_until_a_second_release(pg_db):
    wk = make_wake_env(pg_db)
    run_wake(wk, _scenario("working"))


def test_a_remote_followup_to_an_input_required_task_after_release_is_not_reoffered(pg_db):
    wk = make_wake_env(pg_db)
    run_wake(wk, _scenario("input_required"))


def test_a_remote_followup_to_a_released_but_unanswered_task_is_held_too(pg_db):
    wk = make_wake_env(pg_db)
    run_wake(wk, _scenario(None))


def test_a_local_followup_still_flows_with_no_hold(pg_db):
    """Regression guard: only REMOTE follow-ups are re-held. A local sender's follow-up to a working task
    is still unread for the recipient, counted and woken for, exactly as api 6.4 says."""
    wk = make_wake_env(pg_db)

    async def scenario(wk):
        await wk.add_session(H_CLAUDE, HS_CLAUDE)
        async with wk.client() as http:
            mcp = wk.mcp(http, wk.keys.claude)
            await mcp.call("a2a_hello", {"handle": H_CLAUDE})
            task = await wk.send(H_CLAUDE, "local first")
            res = await mcp.call("a2a_respond", {"task_id": task.id, "state": "working", "text": "on it"})
            assert res["isError"] is False, res
            who = local_caller(CARD_AGY, H_AGY, key_id="feedfeed")  # the sender `wk.send` used
            follow = message("LOCAL-FOLLOWUP-OK")
            follow.task_id = task.id
            after = await wk.app.state.service.send_message(who, CARD_CLAUDE, follow)
            assert after.status.state == pb.TaskState.TASK_STATE_WORKING and "hold" not in coord_get(after)
            inbox = (await mcp.call("a2a_inbox"))["structuredContent"]
            assert inbox["held_for_review"] == 0
            assert [t["kind"] for t in inbox["tasks"]] == ["followup"]
            assert "LOCAL-FOLLOWUP-OK" in json.dumps(inbox["tasks"][0]["messages"])
            pending = await http.get("/wake/pending", params={"session": HS_CLAUDE}, headers=bearer(wk.keys.claude))
            assert pending.json()["pending"] == 1 and pending.json()["held_for_review"] == 0

    run_wake(wk, scenario)


def test_a_second_remote_followup_while_re_held_is_refused_and_appends_nothing(pg_db):
    """While a task is back on hold after a remote follow-up, a further remote follow-up over `/a2a/v1`
    is refused (`UnsupportedOperation`), adds no message and leaks no body."""
    wk = make_wake_env(pg_db)
    third = "PEER-THIRD-CANARY-3b7e should never be stored"

    async def scenario(wk):
        await wk.add_session(H_CLAUDE, HS_CLAUDE)
        async with wk.client() as http:
            mcp = wk.mcp(http, wk.keys.claude)
            await mcp.call("a2a_hello", {"handle": H_CLAUDE})
            tid = await _released_task(wk, http, mcp, "working")

            r2 = await rpc(http, wk.keys.peer, "SendMessage", send_params(LATER, "m-2", tid))
            assert r2.status_code == 200 and "result" in r2.json(), r2.text

            r3 = await rpc(http, wk.keys.peer, "SendMessage", send_params(third, "m-3", tid))
            body = r3.json()
            assert "error" in body and body["error"]["code"] == -32004, body
            assert "PEER-THIRD-CANARY" not in r3.text

            task = (await rpc(http, wk.keys.peer, "GetTask", {"id": tid})).json()["result"]
            assert task["status"]["state"] == "TASK_STATE_INPUT_REQUIRED"
            assert task["metadata"]["coord"]["hold"] == "quarantine"
            assert [m["messageId"] for m in task["history"][:1]] == ["m-1"] and len(task["history"]) == 3
            assert task["history"][-1]["messageId"] == "m-2"
            assert "PEER-THIRD-CANARY" not in json.dumps(task)
            await _assert_quarantined(wk, http, mcp, tid)

    run_wake(wk, scenario)


def test_a_peer_whose_card_grant_was_removed_cannot_follow_up_over_a2a(pg_db):
    """After a release, if the peer's `cards_allowed` grant for the task's card is removed, any
    follow-up over `/a2a/v1` (whether naming the original card or another allowed card as `tenant`)
    gets the constant 403 `CardNotAllowed` refusal and leaves the task untouched."""
    wk = make_wake_env(pg_db)

    async def scenario(wk):
        await wk.add_session(H_CLAUDE, HS_CLAUDE)
        async with wk.client() as http:
            mcp = wk.mcp(http, wk.keys.claude)
            await mcp.call("a2a_hello", {"handle": H_CLAUDE})
            tid = await _released_task(wk, http, mcp, "working")

            # Revoke the peer's grant for CARD_CLAUDE while keeping CARD_AGY allowed.
            async with wk.env.engine.begin() as conn:
                await conn.execute(
                    sa.update(api_keys).where(api_keys.c.peer_id == "peer1").values(cards_allowed=[CARD_AGY])
                )

            for tenant in (CARD_CLAUDE, CARD_AGY):
                params = {**send_params(LATER, f"m-revoked-{tenant}", tid), "tenant": tenant}
                r = await rpc(http, wk.keys.peer, "SendMessage", params)
                assert r.status_code == 403, (tenant, r.status_code, r.text)
                assert r.json()["error"]["message"] == "Card not allowed."
                assert "PEER-LATER-CANARY" not in r.text

            inbox = (await mcp.call("a2a_inbox"))["structuredContent"]
            assert inbox["tasks"] == [] and inbox["held_for_review"] == 0
            pending = await http.get("/wake/pending", params={"session": HS_CLAUDE}, headers=bearer(wk.keys.claude))
            assert pending.json()["pending"] == 0 and pending.json()["held_for_review"] == 0
            got = (await mcp.call("a2a_get", {"task_id": tid}))["structuredContent"]["tasks"][0]
            assert got["state"] == "TASK_STATE_WORKING" and len(got["messages"]) == 2
            assert "PEER-LATER-CANARY" not in json.dumps(got)

    run_wake(wk, scenario)
