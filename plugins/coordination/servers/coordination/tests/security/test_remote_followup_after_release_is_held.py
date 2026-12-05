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

from release_helpers import release_for_test

import json
import time

import sqlalchemy as sa
from a2a_helpers import make_a2a_env
from auth_helpers import bearer
from a2a.types import a2a_pb2 as pb
from conftest import run
from cryptography.fernet import Fernet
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
    await release_for_test(wk.app.state.service, tid, "admin:alice")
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
            await release_for_test(wk.app.state.service, tid, "admin:alice")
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


def test_a_peer_whose_card_grant_was_removed_cannot_read_list_repeat_or_cancel_over_a2a(pg_db):
    """2026-12-01 revoked card-grant policy over real `/a2a/v1` (JSON-RPC + REST) and SQL `api_keys`:
    removing `CARD_CLAUDE` from `cards_allowed` while keeping `CARD_AGY` blocks `GetTask`,
    `CancelTask`, initial/follow-up idempotent repeats, and `ListTasks` for the `CARD_CLAUDE` task,
    without leaking the recipient's answer or turning unknown/other-principal ids into an oracle."""
    wk = make_wake_env(pg_db)
    secret_answer = "LOCAL-SECRET-ANSWER-4a8e"

    async def scenario(wk):
        await wk.add_session(H_CLAUDE, HS_CLAUDE)
        await wk.add_session(H_AGY, "conv-agy")
        async with wk.client() as http:
            mcp = wk.mcp(http, wk.keys.claude)
            await mcp.call("a2a_hello", {"handle": H_CLAUDE})

            # Grant peer both cards initially so it creates one task on each.
            async with wk.env.engine.begin() as conn:
                await conn.execute(
                    sa.update(api_keys).where(api_keys.c.peer_id == "peer1").values(cards_allowed=[CARD_CLAUDE, CARD_AGY])
                )

            first_params = send_params(FIRST, "m-1")
            first_params["message"]["contextId"] = "ctx-revoked-grant"
            tid = (await rpc(http, wk.keys.peer, "SendMessage", first_params)).json()["result"]["task"]["id"]
            await release_for_test(wk.app.state.service, tid, "admin:alice")
            res = await mcp.call("a2a_respond", {"task_id": tid, "state": "working", "text": secret_answer})
            assert res["isError"] is False, res

            agy_task = (
                await rpc(
                    http,
                    wk.keys.peer,
                    "SendMessage",
                    {**send_params("AGY-BODY-OK", "m-agy"), "tenant": CARD_AGY},
                )
            ).json()["result"]["task"]["id"]
            other_task = (await wk.send(H_CLAUDE, "other-sender-task")).id

            # Revoke CARD_CLAUDE grant while keeping CARD_AGY allowed.
            async with wk.env.engine.begin() as conn:
                await conn.execute(
                    sa.update(api_keys).where(api_keys.c.peer_id == "peer1").values(cards_allowed=[CARD_AGY])
                )

            # GetTask & CancelTask over JSON-RPC (no tenant, revoked tenant, and another allowed tenant)
            for method in ("GetTask", "CancelTask"):
                for extra in ({}, {"tenant": CARD_CLAUDE}, {"tenant": CARD_AGY}):
                    r = await rpc(http, wk.keys.peer, method, {"id": tid, **extra})
                    assert r.status_code == 403, (method, extra, r.status_code, r.text)
                    assert r.json()["error"]["code"] == -32010
                    assert r.json()["error"]["message"] == "Card not allowed."
                    assert secret_answer not in r.text

            # GetTask & CancelTask over REST (unprefixed and allowed-tenant prefix)
            for path in (f"/a2a/v1/tasks/{tid}", f"/a2a/v1/{CARD_AGY}/tasks/{tid}"):
                rg = await http.get(path, headers={**V, **bearer(wk.keys.peer)})
                assert rg.status_code == 403 and rg.json()["error"]["message"] == "Card not allowed.", (path, rg.text)
                assert secret_answer not in rg.text
                rc = await http.post(f"{path}:cancel", headers={**V, **bearer(wk.keys.peer)})
                assert rc.status_code == 403 and rc.json()["error"]["message"] == "Card not allowed.", (path, rc.text)

            # Idempotent repeats (initial first message and follow-up) refuse with 403 CardNotAllowed
            r_init_dup = await rpc(http, wk.keys.peer, "SendMessage", first_params)
            assert r_init_dup.status_code == 403 and r_init_dup.json()["error"]["message"] == "Card not allowed."
            assert secret_answer not in r_init_dup.text

            r_fu_dup = await rpc(
                http,
                wk.keys.peer,
                "SendMessage",
                {**send_params(FIRST, "m-1", tid), "tenant": CARD_AGY},
            )
            assert r_fu_dup.status_code == 403 and r_fu_dup.json()["error"]["message"] == "Card not allowed."
            assert secret_answer not in r_fu_dup.text

            # REST SendMessage follow-up and initial/follow-up repeats refuse with 403 CardNotAllowed
            no_tenant_init = {k: v for k, v in send_params(FIRST, "m-1").items() if k != "tenant"}
            no_tenant_fu_dup = {k: v for k, v in send_params(FIRST, "m-1", tid).items() if k != "tenant"}
            for path, payload in (
                (f"/a2a/v1/{CARD_CLAUDE}/message:send", no_tenant_init),
                (f"/a2a/v1/{CARD_AGY}/message:send", no_tenant_fu_dup),
                ("/a2a/v1/message:send", {**send_params(LATER, "m-rest-fu", tid), "tenant": CARD_AGY}),
            ):
                rs = await http.post(path, headers={**V, **bearer(wk.keys.peer)}, content=json.dumps(payload))
                assert rs.status_code == 403 and rs.json()["error"]["message"] == "Card not allowed.", (path, rs.text)
                assert secret_answer not in rs.text

            # Follow-up carrying a revoked or undefined tenant is refused before touching allowed or unknown tasks
            for bad_tenant in (CARD_CLAUDE, "nobody@nowhere"):
                for target_id in (agy_task, "00000000-0000-0000-0000-000000000000"):
                    rb = await rpc(
                        http,
                        wk.keys.peer,
                        "SendMessage",
                        {**send_params(LATER, f"m-bad-{bad_tenant}-{target_id}", target_id), "tenant": bad_tenant},
                    )
                    assert rb.status_code == 403 and rb.json()["error"]["code"] == -32010
                    assert rb.json()["error"]["message"] == "Card not allowed."

            # ListTasks (JSON-RPC and REST) excludes the revoked-card task and keeps only the allowed one
            listed_rpc = await rpc(http, wk.keys.peer, "ListTasks", {})
            assert listed_rpc.status_code == 200
            result_rpc = listed_rpc.json()["result"]
            assert result_rpc["totalSize"] == 1
            assert [t["id"] for t in result_rpc["tasks"]] == [agy_task]
            assert tid not in listed_rpc.text and secret_answer not in listed_rpc.text

            listed_rest = await http.get("/a2a/v1/tasks", headers={**V, **bearer(wk.keys.peer)})
            assert listed_rest.status_code == 200
            assert listed_rest.json()["totalSize"] == 1
            assert [t["id"] for t in listed_rest.json()["tasks"]] == [agy_task]
            assert tid not in listed_rest.text and secret_answer not in listed_rest.text

            # agy_task remained untouched (1 message only)
            agy_view = (await rpc(http, wk.keys.peer, "GetTask", {"id": agy_task})).json()["result"]
            assert len(agy_view["history"]) == 1

            # Unknown or another principal's task id still answers TaskNotFound (-32001) on GetTask & CancelTask
            for method in ("GetTask", "CancelTask"):
                for missing_id in ("00000000-0000-0000-0000-000000000000", other_task):
                    rm = await rpc(http, wk.keys.peer, method, {"id": missing_id})
                    assert rm.json()["error"]["code"] == -32001, (method, missing_id, rm.text)

            # Local recipient still sees the task intact in WORKING state
            got = (await mcp.call("a2a_get", {"task_id": tid}))["structuredContent"]["tasks"][0]
            assert got["state"] == "TASK_STATE_WORKING" and secret_answer in json.dumps(got)

    run_wake(wk, scenario)


def test_a_peer_whose_card_grant_was_removed_cannot_touch_its_push_configs(pg_db):
    """Revoking `CARD_CLAUDE` from `cards_allowed` blocks all four push-config operations via
    `A2AOperations._originator_task` (`403 CardNotAllowed`), while preserving `TaskNotFound` for
    unknown task ids when no disallowed tenant is named."""
    env = make_a2a_env(pg_db, push_enabled=True, push_enc_key=Fernet.generate_key().decode())

    async def fake_resolve(_host: str, _port: int) -> list[str]:
        return ["93.184.216.34"]

    async def fake_validate(_url: str) -> bool:
        return True

    wire = env.wire(env.app(push_resolve=fake_resolve, push_validator=fake_validate))
    tid = wire.result(env.keys.peer, "SendMessage", send_params(FIRST, "m-push"))["task"]["id"]
    created = wire.result(
        env.keys.peer,
        "CreateTaskPushNotificationConfig",
        {"taskId": tid, "url": "https://hook.example/h", "token": "tok-1"},
    )
    cid = created["id"]

    async def revoke_claude_grant() -> None:
        async with env.engine.begin() as conn:
            await conn.execute(
                sa.update(api_keys).where(api_keys.c.peer_id == "peer1").values(cards_allowed=[CARD_AGY])
            )

    run(revoke_claude_grant())

    calls = (
        ("CreateTaskPushNotificationConfig", {"taskId": tid, "url": "https://hook.example/new"}),
        ("GetTaskPushNotificationConfig", {"taskId": tid, "id": cid}),
        ("ListTaskPushNotificationConfigs", {"taskId": tid}),
        ("DeleteTaskPushNotificationConfig", {"taskId": tid, "id": cid}),
    )
    for method, params in calls:
        for extra in ({}, {"tenant": CARD_CLAUDE}, {"tenant": CARD_AGY}):
            r = wire.rpc(env.keys.peer, method, {**params, **extra})
            assert r.status_code == 403, (method, extra, r.status_code, r.text)
            assert r.json()["error"]["code"] == -32010
            assert r.json()["error"]["message"] == "Card not allowed."

    rest_calls = (
        ("POST", f"/tasks/{tid}/pushNotificationConfigs", {"url": "https://hook.example/new"}),
        ("GET", f"/tasks/{tid}/pushNotificationConfigs/{cid}", None),
        ("GET", f"/tasks/{tid}/pushNotificationConfigs", None),
        ("DELETE", f"/tasks/{tid}/pushNotificationConfigs/{cid}", None),
    )
    for http_method, path, body in rest_calls:
        r = wire.rest(env.keys.peer, http_method, path, json_body=body)
        assert r.status_code == 403 and r.json()["error"]["message"] == "Card not allowed.", (http_method, path, r.text)

    # Unknown task id without a disallowed tenant still returns TaskNotFound (-32001)
    assert wire.error(env.keys.peer, "ListTaskPushNotificationConfigs", {"taskId": "00000000-0000-0000-0000-000000000000"})["code"] == -32001
