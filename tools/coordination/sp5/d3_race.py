"""D3: same-task races over HTTP against the running server (CAS_MODE chosen when the server was started)."""
import argparse, asyncio, collections, json, os, sys
from pathlib import Path
from lib import A2A, auth, metrics, new_client, reset

def parse_args(argv=None):
    p = argparse.ArgumentParser()
    p.add_argument("--rounds", type=int, default=300)
    p.add_argument("--base", default=None)
    p.add_argument("--tag", default="d3")
    p.add_argument("--log-dir", default=os.environ.get("A2A_SPIKE_LOG_DIR", "./logs"))
    return p.parse_args(argv)

a = None

async def post(c, path, tok, body):
    r = await c.post(path, headers={**auth(tok), "Content-Type": "application/json"}, json=body)
    try:
        return r.status_code, r.json()
    except Exception:
        return r.status_code, None

async def final_state(c, tid):
    # recipient (key-b) can read through the index visibility
    r = await c.get(f"/a2a/v1/tasks/{tid}", headers=auth("spike-token"))
    return r.json().get("status", {}).get("state")

async def cancel_vs_complete(c, i):
    code, j = await post(c, "/spike/create", "spike-token", {"to": f"card-b/r{i}"})
    tid = j["task_id"]
    await post(c, "/spike/to_working", "spike-token-b", {"task_id": tid})
    A = A2A(c)
    cancel, respond = await asyncio.gather(A.cancel_rpc(tid), post(c, "/spike/respond", "spike-token-b", {"task_id": tid, "text": "r"}))
    cancel_ok = "error" not in cancel[1]
    respond_ok = respond[0] == 200 and respond[1].get("ok")
    fin = await final_state(c, tid)
    return cancel_ok, respond_ok, fin

async def double_take(c, i):
    h = f"card-b/t{i}"
    code, j = await post(c, "/spike/create", "spike-token", {"to": h})
    tid = j["task_id"]
    r1, r2 = await asyncio.gather(post(c, "/spike/take", "spike-token-b", {"handle": h}), post(c, "/spike/take", "spike-token-b", {"handle": h}))
    return len(r1[1]["taken"]) + len(r2[1]["taken"]), tid

async def main():
    async with new_client(a.base) as c:
        await reset(c)
        m0 = await metrics(c)
        cfg = m0["config"]
        cat = collections.Counter()
        mismatch = []
        for i in range(a.rounds):
            co, ro, fin = await cancel_vs_complete(c, i)
            if co and ro:
                cat["both_told_success(lost update)"] += 1
                cat["  final=" + str(fin)] += 1
            elif co and not ro:
                cat["only_cancel_ok"] += 1
                if fin != "TASK_STATE_CANCELED": mismatch.append(("cancel_ok_but_final", fin))
            elif ro and not co:
                cat["only_complete_ok"] += 1
                if fin != "TASK_STATE_COMPLETED": mismatch.append(("complete_ok_but_final", fin))
            else:
                cat["neither_ok"] += 1
        dt = collections.Counter()
        for i in range(a.rounds):
            n, tid = await double_take(c, i)
            dt[f"taken_total={n}"] += 1
        m1 = await metrics(c)
        out = {"config": cfg, "rounds": a.rounds, "cancel_vs_complete": dict(cat), "inconsistent_acks": mismatch[:5], "n_inconsistent": len(mismatch),
               "double_take": dict(dt), "db_errors": m1["db_errors"], "cas_conflict_retry": m1["counters"].get("cas_conflict_retry", 0),
               "transition_latency": {k: v for k, v in m1["latency"].items() if k.startswith("transition") or k.startswith("store.atomic")}}
        print(json.dumps(out, indent=1))
        log_dir = Path(a.log_dir)
        log_dir.mkdir(parents=True, exist_ok=True)
        with open(log_dir / f"{a.tag}.json", "w", encoding="utf-8") as log_file:
            json.dump(out, log_file, indent=1)
if __name__ == "__main__":
    a = parse_args()
    asyncio.run(main())
