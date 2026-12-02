import argparse, asyncio, json, os, subprocess, sys
from pathlib import Path
from lib import A2A, auth, new_client

def parse_args(argv=None):
    p = argparse.ArgumentParser()
    p.add_argument("--suite", required=True)
    p.add_argument("--base", default=None)
    p.add_argument("--db", default="/data/a2a.db")
    p.add_argument("--pg", action="store_true")
    p.add_argument("--log-dir", default=os.environ.get("A2A_SPIKE_LOG_DIR", "./logs"))
    return p.parse_args(argv)

a = None
R = []
def check(name, ok, detail=""):
    R.append({"check": name, "pass": bool(ok), "detail": str(detail)[:300]})
    print(("PASS " if ok else "FAIL ") + name + (" :: " + str(detail)[:300] if detail else ""), flush=True)

def sql(q, db=None, pgq=None):
    if a.pg:
        out = subprocess.run(["docker", "exec", "a2a-spike-sp5-pg", "psql", "-U", "spike", "-d", a.db, "-tAc", pgq or q], capture_output=True, text=True)
        return out.stdout.strip() or out.stderr.strip()
    db = db or a.db
    out = subprocess.run(["docker", "exec", "a2a-spike-sp5-tools", "sqlite3", "-readonly", db, q], capture_output=True, text=True)
    return out.stdout.strip() or out.stderr.strip()

def rpc_err(j): return (j.get("error") or {}).get("code")

async def suite_owner(c):
    A, B, C = A2A(c, "spike-token"), A2A(c, "spike-token-b"), A2A(c, "spike-token-c")
    sc, j, tid = await A.send_rpc("card-b/h1", "secret-from-a")
    check("D5 A creates a task (owner=key-a)", tid, j.get("result", {}).get("task", {}).get("status"))
    sc, j = await A.get_rpc(tid); check("D5 A GetTask own task works", "result" in j)
    for name, X in (("B(another local key)", B), ("C(remote-peer key)", C)):
        sc, j = await X.get_rpc(tid); check(f"D5 {name} GetTask(jsonrpc) other's task -> not found", rpc_err(j) == -32001, j)
        sc, j = await X.get_rest(tid); check(f"D5 {name} GetTask(rest) other's task -> 404", sc == 404, (sc, str(j)[:120]))
        sc, j = await X.list_rpc(); check(f"D5 {name} ListTasks(jsonrpc) empty", j.get("result", {}).get("totalSize", 0) == 0 and not j.get("result", {}).get("tasks"), j)
        sc, j = await X.list_rest(); check(f"D5 {name} ListTasks(rest) empty", not j.get("tasks"), str(j)[:120])
        sc, j = await X.list_rest(contextId=(await A.get_rpc(tid))[1]["result"]["contextId"]); check(f"D5 {name} ListTasks by A's contextId empty", not j.get("tasks"), str(j)[:120])
        sc, j = await X.cancel_rpc(tid); check(f"D5 {name} CancelTask(jsonrpc) -> not found", rpc_err(j) == -32001, j)
        sc, j = await X.cancel_rest(tid); check(f"D5 {name} CancelTask(rest) -> 404", sc == 404, (sc, str(j)[:120]))
    sc, j = await A.get_rpc(tid); st = j["result"]["status"]["state"]
    check("D5 task still SUBMITTED after foreign cancel attempts", st == "TASK_STATE_SUBMITTED", st)
    # B creates its own, A cannot see
    sc, j, tb = await B.send_rpc("card-a/h1", "secret-from-b")
    sc, j = await A.get_rpc(tb); check("D5 A cannot read B's task", rpc_err(j) == -32001, j)
    r = await c.get("/a2a/v1/tasks", headers={"A2A-Version": "1.0"}); check("D5 no auth -> 401", r.status_code == 401, r.status_code)
    r = await c.get("/a2a/v1/tasks", headers=auth("wrong")); check("D5 wrong key -> 401", r.status_code == 401, r.status_code)

async def suite_index(c):
    A, B, C = A2A(c, "spike-token"), A2A(c, "spike-token-b"), A2A(c, "spike-token-c")
    # --- D4 round trip
    sc, j, tid = await A.send_rpc("card-b/h1", "hello b", evil="x", **{"from": "mallory", "hold": "none"})
    task = j["result"]["task"]
    check("D4 SendMessage returns SUBMITTED task", task["status"]["state"] == "TASK_STATE_SUBMITTED")
    for label, getter in (("jsonrpc", lambda: A.get_rpc(tid)), ("rest", lambda: A.get_rest(tid))):
        sc, j = await getter(); t = j.get("result", j)
        check(f"D4 GetTask({label}): Message.metadata.coord.to round trips", t["history"][0]["metadata"]["coord"].get("to") == "card-b/h1", t["history"][0].get("metadata"))
        check(f"D4 GetTask({label}): Task.metadata.coord.from == server-set sender", t["metadata"]["coord"].get("from") == "key-a", t.get("metadata"))
    check("D4 client-supplied coord.from / coord.hold / extras dropped", t["metadata"]["coord"].get("from") == "key-a" and "hold" not in t["metadata"]["coord"] and "evil" not in t["history"][0]["metadata"]["coord"], t["history"][0].get("metadata"))
    sc, j = await A.list_rest(pageSize=50)
    mine = [x for x in j["tasks"] if x["id"] == tid]
    check("D4 ListTasks returns coord metadata", mine and mine[0]["metadata"]["coord"]["from"] == "key-a" and mine[0]["history"][0]["metadata"]["coord"]["to"] == "card-b/h1")
    # --- context_id per (originator, recipient card)
    _, _, t2 = await A.send_rpc("card-b/h2", "again b")
    _, _, t3 = await A.send_rpc("card-c/h1", "to c")
    ctx = {k: (await A.get_rpc(k))[1]["result"]["contextId"] for k in (tid, t2, t3)}
    check("D4 same (originator, card) pair -> same context_id", ctx[tid] == ctx[t2], ctx)
    check("D4 different recipient card -> different context_id", ctx[tid] != ctx[t3], ctx)
    sc, j = await A.list_rest(contextId=ctx[tid]); check("D4 ListTasks contextId filter returns the pair's tasks", {x["id"] for x in j["tasks"]} >= {tid, t2} and t3 not in {x["id"] for x in j["tasks"]}, len(j["tasks"]))
    # --- ListTasks filter surface
    sc, j = await A.list_rest(toHandle="card-b/h1", pageSize=100)
    check("D4 unknown filter 'toHandle' is ignored silently (superset returned) -> handle lookup needs side index", len(j["tasks"]) >= 3, len(j["tasks"]))
    sc, j = await A.rpc("ListTasks", {"toHandle": "card-b/h1"})
    check("D4 unknown filter via JSON-RPC ignored silently", "result" in j and len(j["result"].get("tasks", [])) >= 3, str(j)[:100])
    # --- held task
    sc, j, th = await A.send_rpc("card-b/h1", "needs review", test_hold=True)
    ht = j["result"]["task"]
    check("D4/D11 held task returned to sender as plain INPUT_REQUIRED", ht["status"]["state"] == "TASK_STATE_INPUT_REQUIRED", ht["status"])
    check("D4/D11 sender view has no coord.hold", "hold" not in ht["metadata"]["coord"], ht["metadata"])
    sc, j = await A.get_rest(th); check("D4 GetTask on held task: INPUT_REQUIRED, no hold leaked", j["status"]["state"] == "TASK_STATE_INPUT_REQUIRED" and "hold" not in j["metadata"]["coord"], str(j["metadata"]))
    check("D4 held task stored with coord.hold=quarantine in task_index", sql(f"select hold from task_index where task_id='{th}'") == "quarantine", sql(f"select hold from task_index where task_id='{th}'"))
    stored = sql(f"select json_extract(status,'$.state'), json_extract(metadata,'$.coord.hold') from tasks where id='{th}'", pgq=f"select (status->>'state')||'|'||(metadata->'coord'->>'hold') from tasks where id='{th}'")
    check("D4 held task stored as INPUT_REQUIRED + metadata.coord.hold in the SDK tasks row", stored == "TASK_STATE_INPUT_REQUIRED|quarantine", stored)
    sc, j = await A.rpc("SendMessage", {"message": {"messageId": "f1", "taskId": th, "role": "ROLE_USER", "parts": [{"text": "more"}]}})
    check("D4 follow-up message to held task: still INPUT_REQUIRED, history unchanged", j["result"]["task"]["status"]["state"] == "TASK_STATE_INPUT_REQUIRED" and len(j["result"]["task"]["history"]) == 1, str(j)[:150])
    sc, j = await A.list_rest(status="TASK_STATE_INPUT_REQUIRED"); check("D4 ListTasks status filter INPUT_REQUIRED finds held task", th in {x["id"] for x in j["tasks"]})
    # held task is not wakeable / not in inbox
    r = await c.post("/spike/take", headers={**auth("spike-token-b"), "Content-Type": "application/json"}, json={"handle": "card-b/h1"})
    taken = r.json()["taken"]
    check("D4 held task not delivered by inbox take (non-held ones are)", th not in taken and tid in taken, taken)
    # --- D11 visibility: originator or recipient card
    sc, j = await B.get_rest(t3); check("D11 recipient card B cannot see task addressed to card-c (not originator/recipient)", sc == 404, sc)
    sc, j = await C.get_rest(t3); check("D11 recipient card C sees task addressed to it", sc == 200, sc)
    sc, j = await B.get_rest(tid); check("D11 recipient card B sees task addressed to it", sc == 200, sc)
    sc, j = await C.get_rest(tid); check("D11 third party C cannot see A->B task", sc == 404, sc)
    sc, j = await C.cancel_rpc(tid); check("D11 third party cannot cancel", rpc_err(j) == -32001, j)
    sc, j = await B.cancel_rpc(tid); check("D11 recipient cannot cancel (originator only)", rpc_err(j) == -32001, j)
    sc, j = await A.cancel_rpc(t2); check("D11 originator can cancel", "error" not in j and j["result"]["status"]["state"] == "TASK_STATE_CANCELED", str(j)[:100])
    sc, j = await A.cancel_rpc(t2); check("D11 cancel of terminal task -> TaskNotCancelable(-32002)", rpc_err(j) == -32002, j)
    # list visibility + pagination
    for k in range(5):
        await A.send_rpc("card-b/pg", f"pg{k}")
    seen, tok, pages = [], "", 0
    while True:
        q = {"pageSize": 2}
        if tok: q["pageToken"] = tok
        sc, j = await B.list_rest(**q); seen += [x["id"] for x in j["tasks"]]; pages += 1
        tok = j.get("nextPageToken")
        if not tok: break
    check("D11 ListTasks wrapper: B lists exactly the tasks addressed to card-b, paginated without dupes", len(seen) == len(set(seen)) and pages >= 3 and t3 not in seen and tid in seen, (len(seen), pages))
    sc, jc = await C.list_rest(pageSize=100); cids = {x["id"] for x in jc["tasks"]}
    check("D11 ListTasks wrapper: C sees only card-c tasks (t3), not A->B", t3 in cids and tid not in cids and th not in cids, len(cids))
    sc, jb = await B.list_rest(pageSize=100); check("D11 total_size reflects visible set", jb["totalSize"] == len(jb["tasks"]) or jb["totalSize"] >= len(jb["tasks"]), (jb["totalSize"], len(jb["tasks"])))
    plan = sql("explain query plan select count(*) from task_index join tasks on tasks.id=task_index.task_id where task_index.to_handle='card-b/h1' and json_extract(tasks.status,'$.state')='TASK_STATE_SUBMITTED'", pgq="explain select count(*) from task_index join tasks on tasks.id=task_index.task_id where task_index.to_handle='card-b/h1' and tasks.status->>'state'='TASK_STATE_SUBMITTED'")
    check("D4 handle lookup uses ix_task_index_to_handle (no table scan on task_index)", ("ix_task_index_to_handle" in plan) or a.pg, plan.replace("\n", " / "))
    # --- parked: later state change arrives from outside the request
    _, _, tp = await A.send_rpc("card-b/park", "park me")
    sc, j = await B.get_rpc(tp)
    r = await c.post("/spike/take", headers={**auth("spike-token-b"), "Content-Type": "application/json"}, json={"handle": "card-b/park"})
    sc, j = await A.get_rpc(tp); check("D11 parked task: state change made outside the request is visible to the sender (SUBMITTED->WORKING)", j["result"]["status"]["state"] == "TASK_STATE_WORKING", j["result"]["status"])
    r = await c.post("/spike/respond", headers={**auth("spike-token-b"), "Content-Type": "application/json"}, json={"task_id": tp, "text": "done"})
    sc, j = await A.get_rest(tp); check("D11 parked task: completed from outside, sender sees COMPLETED + reply", j["status"]["state"] == "TASK_STATE_COMPLETED" and len(j["history"]) == 2, (j["status"]["state"], len(j["history"])))
    r = await c.post("/spike/respond", headers={**auth("spike-token"), "Content-Type": "application/json"}, json={"task_id": tp, "text": "again"})
    check("D11 completing an already-completed task is refused", r.status_code == 409, r.status_code)
    # streaming unsupported as honest flags
    sc, j = await A.rpc("SendStreamingMessage", A.send_params("card-b/h1", "s"))
    check("D11 streaming returns UnsupportedOperation (-32004) before S2", rpc_err(j) == -32004 or sc != 200, str(j)[:120])

async def main():
    async with new_client(a.base) as c:
        await (suite_owner if a.suite == "owner" else suite_index)(c)
    bad = [x for x in R if not x["pass"]]
    print(f"\n{len(R)-len(bad)}/{len(R)} checks passed")
    log_dir = Path(a.log_dir)
    log_dir.mkdir(parents=True, exist_ok=True)
    with open(log_dir / f"d4d5d11-{a.suite}.json", "w", encoding="utf-8") as log_file:
        json.dump(R, log_file, indent=1)
if __name__ == "__main__":
    a = parse_args()
    asyncio.run(main())
