"""D2 mixed load driver. Rates are given as a multiple of the 'realistic' baseline:
5 agents x 4 tasks/min = 20 tasks/min = 0.333 tasks/s; each agent also does 6 ListTasks/min and 6 GetTask/min.
"""
import argparse
import asyncio
import collections
import json
import os
from pathlib import Path
import random
import time

from lib import A2A, Mcp, metrics, new_client, pct, reset, wait_ready

def parse_args(argv=None):
    p = argparse.ArgumentParser()
    p.add_argument("--mult", type=float, default=10)
    p.add_argument("--secs", type=int, default=600)
    p.add_argument("--listeners", type=int, default=200)
    p.add_argument("--agents", type=int, default=5)
    p.add_argument("--round", type=int, default=120)
    p.add_argument("--tag", default="d2")
    p.add_argument("--base", default=None)
    p.add_argument("--cancel-frac", type=float, default=0.1)
    p.add_argument("--acklog", default=None)
    p.add_argument("--log-dir", default=os.environ.get("A2A_SPIKE_LOG_DIR", "./logs"))
    return p.parse_args(argv)

args = None

LAT = collections.defaultdict(list)
ERR = collections.Counter()
ERR_SAMPLES = []
EXPECTED = collections.Counter()
send_t0: dict[str, float] = {}
wake_e2e, wake_srv = [], []
recent_ids: collections.deque = collections.deque(maxlen=500)
stop = asyncio.Event()
ACK = None
done_tasks = collections.Counter()


def rec(op, t0, sc=200, ok=True, body=None):
    LAT[op].append(time.perf_counter() - t0)
    if sc >= 500 or not ok:
        ERR[op] += 1
        if len(ERR_SAMPLES) < 15:
            ERR_SAMPLES.append({"op": op, "sc": sc, "body": str(body)[:200]})


def rpc_ok(j):
    return "error" not in j or j["error"].get("code") in (-32001, -32002)   # not found / not cancelable are expected races


async def timed(op, coro, expect_errors=False):
    t0 = time.perf_counter()
    try:
        out = await coro
    except Exception as e:  # noqa
        rec(op, t0, 599, False, repr(e))
        return None
    if hasattr(out, "status_code"):
        sc = out.status_code
        try:
            body = out.json()
        except Exception:
            body = None
        out = (sc, body)
    else:
        sc = out[0]
        body = out[1] if len(out) > 1 else None
    ok = True
    if isinstance(body, dict) and "error" in body:
        e = body["error"]
        code = e.get("code")
        ok = bool(expect_errors and code in (-32001, -32002, 404, 400))
        if ok:
            EXPECTED[op] += 1
    rec(op, t0, sc, ok, body if not ok else None)
    return out


async def listener(i, client, handle):
    mcp = Mcp(client)
    await mcp.init()
    await mcp.call("a2a_hello", {"handle": handle})
    h = {"Authorization": "Bearer spike-token", "A2A-Version": "1.0", "X-Coord-Handle": handle,
         "X-Coord-Wait": str(args.round)}
    while not stop.is_set():
        try:
            r = await client.post("/wake/listen", headers=h)
        except Exception as e:  # noqa
            ERR["wake.exc"] += 1
            await asyncio.sleep(0.5)
            continue
        if r.status_code == 200:
            tr = time.time()
            j = r.json()
            if j.get("t_created"):
                wake_srv.append(tr - j["t_created"])
            mid = j.get("mid")
            if mid in send_t0:
                wake_e2e.append(tr - send_t0.pop(mid))
            sc_out = await timed("mcp.a2a_inbox", mcp.call("a2a_inbox", {}))
            if sc_out is None or sc_out[0] != 200 or (sc_out[1] and "Not bound" in sc_out[1][0]):
                # session lost (server restart) -> re-initialise and re-bind, as a harness would after "Not bound"
                ERR["mcp.rebind"] += 1
                try:
                    mcp = Mcp(client); await mcp.init(); await mcp.call("a2a_hello", {"handle": handle})
                except Exception:
                    await asyncio.sleep(1)
                continue
            if sc_out and sc_out[1] and sc_out[1][0] and not sc_out[1][1] and "Not bound" not in sc_out[1][0]:
                await timed("own.wake_confirm", client.post("/wake/confirm", headers={"Authorization": "Bearer spike-token", "Content-Type": "application/json"}, json={"handle": handle}))
                taken = sc_out[1][0].split(",")
                for tid in taken:
                    await asyncio.sleep(random.uniform(0.1, 0.6))
                    out = await timed("mcp.a2a_respond", mcp.call("a2a_respond", {"task_id": tid, "text": "done"}))
                    if out and out[1] and not out[1][0].startswith("error"):
                        done_tasks["completed"] += 1
                        if ACK:
                            ACK.write(f"D {tid}\n"); ACK.flush()
                    else:
                        done_tasks["respond_refused"] += 1
        elif r.status_code in (408, 409):
            ERR[f"wake.{r.status_code}.expected"] += 1
        else:
            ERR[f"wake.http{r.status_code}"] += 1
            await asyncio.sleep(0.5)


async def sender(k, client, handles):
    a2a = A2A(client)
    mcp = Mcp(client)
    await mcp.init()
    await mcp.call("a2a_hello", {"handle": f"card-a/sender{k}"})
    rate = args.mult * 4 / 60.0   # tasks/s per agent
    n = 0
    while not stop.is_set():
        await asyncio.sleep(random.expovariate(rate))
        n += 1
        to = random.choice(handles)
        mid = f"m-{k}-{n}-{random.getrandbits(32):x}"
        send_t0[mid] = time.time()
        kind = n % 3
        if kind == 0:
            out = await timed("a2a.jsonrpc.SendMessage", a2a.send_rpc(to, "hi", mid))
            tid = out[2] if out else None
        elif kind == 1:
            out = await timed("a2a.rest.message:send", a2a.send_rest(to, "hi", mid))
            tid = out[2] if out else None
        else:
            # mcp a2a_send does not take a message id; use direct service path and no e2e correlation
            send_t0.pop(mid, None)
            out = await timed("mcp.a2a_send", mcp.call("a2a_send", {"to": to, "text": "hi"}))
            tid = out[1][0] if out and out[1] and not out[1][1] else None
        if tid:
            recent_ids.append(tid)
            if ACK:
                ACK.write(f"C {tid} {to}\n"); ACK.flush()
            if random.random() < args.cancel_frac:
                if n % 2:
                    co = await timed("a2a.jsonrpc.CancelTask", a2a.cancel_rpc(tid), expect_errors=True)
                else:
                    co = await timed("a2a.rest.CancelTask", a2a.cancel_rest(tid), expect_errors=True)
                if ACK and co and isinstance(co[1], dict) and "error" not in co[1]:
                    ACK.write(f"X {tid}\n"); ACK.flush()


async def reader(k, client):
    a2a = A2A(client)
    rate = args.mult * 6 / 60.0
    n = 0
    while not stop.is_set():
        await asyncio.sleep(random.expovariate(rate * 2))
        n += 1
        if n % 2:
            if n % 4 == 1:
                await timed("a2a.jsonrpc.ListTasks", a2a.list_rpc(pageSize=20))
            else:
                await timed("a2a.rest.ListTasks", a2a.list_rest(pageSize=20))
        elif recent_ids:
            tid = random.choice(recent_ids)
            if n % 4 == 0:
                await timed("a2a.jsonrpc.GetTask", a2a.get_rpc(tid), expect_errors=True)
            else:
                await timed("a2a.rest.GetTask", a2a.get_rest(tid))


async def session_heartbeat(k, client):
    # Steady-state session registration: 5 agents check in periodically (~every 15 s = 20/min total)
    rate = args.mult * (4.0 / 60.0)
    n = 0
    while not stop.is_set():
        await asyncio.sleep(random.expovariate(rate))
        n += 1
        h = f"card-a/sender{k}#12345678"
        await timed("own.session_register", client.post("/sessions", headers={"Authorization": "Bearer spike-token", "Content-Type": "application/json"}, json={"handle": h, "card_id": "card-a", "session_id": f"sess-{k}-{n}"}))


async def sampler(client):
    t0 = time.time()
    while not stop.is_set():
        await asyncio.sleep(30)
        try:
            m = await metrics(client)
            print(f"[{int(time.time()-t0):4d}s] listeners={m['listeners']} lag_p99={m['loop_lag']['p99_ms']}ms "
                  f"lag_max={m['loop_lag']['max_ms']}ms busy={m['db_errors']} wal={m['wal']['last_wal_bytes']} "
                  f"created={m['counters'].get('tasks_created')}", flush=True)
        except Exception as e:  # noqa
            print("sampler error", e, flush=True)


async def main():
    assert await wait_ready(args.base)
    async with new_client(args.base) as client:
        handles = [f"card-a/h{i:03d}" for i in range(args.listeners)]
        await reset(client)
        ltasks = [asyncio.create_task(listener(i, client, h)) for i, h in enumerate(handles)]
        t0 = time.time()
        while time.time() - t0 < 60:
            m = await metrics(client)
            if m["listeners"] >= args.listeners - 3:
                break
            await asyncio.sleep(0.5)
        print(f"listeners parked: {m['listeners']} after {time.time()-t0:.1f}s", flush=True)
        await reset(client)   # measurement starts now
        t_start = time.time()
        others = [asyncio.create_task(sender(k, client, handles)) for k in range(args.agents)]
        others += [asyncio.create_task(reader(k, client)) for k in range(args.agents)]
        others += [asyncio.create_task(session_heartbeat(k, client)) for k in range(args.agents)]
        others.append(asyncio.create_task(sampler(client)))
        await asyncio.sleep(args.secs)
        stop.set()
        for t in others:
            t.cancel()
        await asyncio.gather(*others, return_exceptions=True)
        await asyncio.sleep(3)   # let in-flight bg writes (wake rows, audit) land
        m_final = await metrics(client)
        dur = time.time() - t_start
        for t in ltasks:
            t.cancel()
        await asyncio.gather(*ltasks, return_exceptions=True)
    def S(xs):
        return {"n": len(xs), "p50_ms": round(1000 * pct(xs, .5), 1) if xs else None,
                "p99_ms": round(1000 * pct(xs, .99), 1) if xs else None,
                "max_ms": round(1000 * max(xs), 1) if xs else None}
    out = {"args": vars(args), "duration_s": round(dur, 1),
           "client_latency": {k: S(v) for k, v in sorted(LAT.items())},
           "client_errors": dict(ERR), "client_error_samples": ERR_SAMPLES, "expected_errors": dict(EXPECTED),
           "wake_latency_e2e": S(wake_e2e), "wake_latency_server_side": S(wake_srv),
           "tasks": dict(done_tasks), "server": m_final}
    log_dir = Path(args.log_dir)
    log_dir.mkdir(parents=True, exist_ok=True)
    with open(log_dir / f"{args.tag}.json", "w", encoding="utf-8") as log_file:
        json.dump(out, log_file, indent=1)
    print(json.dumps({k: out[k] for k in ("duration_s", "client_errors", "wake_latency_e2e", "wake_latency_server_side", "tasks")}, indent=1))
    print("client latency:")
    for k, v in out["client_latency"].items():
        print(f"  {k:28s} {v}")
    print("server:", json.dumps({k: m_final[k] for k in ("db_errors", "loop_lag", "wal", "counters")}))
    print("server latency:")
    for k, v in sorted(m_final["latency"].items()):
        print(f"  {k:28s} {v}")

if __name__ == "__main__":
    args = parse_args()
    ACK = open(args.acklog, "a") if args.acklog else None
    try:
        asyncio.run(main())
    finally:
        if ACK is not None:
            ACK.close()
