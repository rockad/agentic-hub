"""D12: MCP mount checks against the running server (one process, shared middleware)."""
import argparse, asyncio, json, os, statistics, time
from pathlib import Path
import httpx
from lib import Mcp, auth, metrics, new_client, pct, sse_json

def parse_args(argv=None):
    p = argparse.ArgumentParser()
    p.add_argument("--base", default=None)
    p.add_argument("--tag", default="d12")
    p.add_argument("--with-listeners", type=int, default=0)
    p.add_argument("--log-dir", default=os.environ.get("A2A_SPIKE_LOG_DIR", "./logs"))
    return p.parse_args(argv)

a = None
R = []
def check(name, ok, detail=""):
    R.append({"check": name, "pass": bool(ok), "detail": str(detail)[:400]})
    print(("PASS " if ok else "FAIL ") + name + (" :: " + str(detail)[:400] if detail else ""), flush=True)

INIT = {"jsonrpc": "2.0", "id": 0, "method": "initialize",
        "params": {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "spike", "version": "1"}}}
H = {"Content-Type": "application/json", "Accept": "application/json, text/event-stream"}

async def main():
    base = a.base or "http://127.0.0.1:18125"
    async with new_client(a.base) as c:
        m0 = await metrics(c)
        seen0 = dict(m0["seen"])
        # 1. session id issued and echoed
        mc = Mcp(c); sid, hdrs, st = await mc.init()
        check("D12 initialize issues Mcp-Session-Id (stateful mode)", bool(sid), sid)
        r = await c.post("/mcp", headers=mc.h, json={"jsonrpc": "2.0", "id": 5, "method": "tools/list"})
        tools = [t["name"] for t in sse_json(r.text)["result"]["tools"]]
        check("D12 tools/list works with the session id; response echoes Mcp-Session-Id", r.headers.get("mcp-session-id") == sid and "a2a_hello" in tools, (r.headers.get("mcp-session-id"), tools))
        sc, out = await mc.call("a2a_inbox", {})
        check("D12 unbound session: constant 'Not bound' text path works", out and "Not bound" in out[0], out)
        sc, out = await mc.call("a2a_hello", {"handle": "card-a/d12"})
        check("D12 a2a_hello binds session (identity from Authorization header + Mcp-Session-Id header per request)", out and "bound card-a/d12" in out[0] and sid in out[0], out)
        sc, out = await mc.call("a2a_inbox", {})
        check("D12 bound session: a2a_inbox resolves the binding", out and "Not bound" not in out[0] and not out[1], out)
        # 2. session errors
        h2 = {k: v for k, v in mc.h.items() if k.lower() != "mcp-session-id"}
        r = await c.post("/mcp", headers=h2, json={"jsonrpc": "2.0", "id": 6, "method": "tools/list"})
        check("D12 request without Mcp-Session-Id after init -> 400", r.status_code == 400, r.status_code)
        h3 = {**mc.h, "Mcp-Session-Id": "0" * 32}
        r = await c.post("/mcp", headers=h3, json={"jsonrpc": "2.0", "id": 7, "method": "tools/list"})
        check("D12 unknown Mcp-Session-Id -> 404 (client must re-initialize; matches 'server restart loses bindings')", r.status_code == 404, r.status_code)
        # 3. middleware sees /mcp
        r = await c.post("/mcp", headers=H, json=INIT)
        check("D12 shared middleware: /mcp without bearer -> 401", r.status_code == 401, r.status_code)
        r = await c.post("/mcp", headers={**H, "Authorization": "Bearer spike-token-c"}, json=INIT)
        check("D12 shared middleware: scope check - remote-peer key on /mcp -> 403", r.status_code == 403, r.status_code)
        r = await c.post("/mcp", headers={**H, "Authorization": "Bearer spike-token", "Host": "evil.example"}, json=INIT)
        check("D12 shared middleware: bad Host -> 421", r.status_code == 421, r.status_code)
        r = await c.post("/mcp", headers={**H, "Authorization": "Bearer spike-token", "Origin": "https://evil.example"}, json=INIT)
        check("D12 shared middleware: bad Origin -> 403", r.status_code == 403, r.status_code)
        m1 = await metrics(c)
        check("D12 middleware counters saw /mcp traffic (auth middleware wraps the mcp routes)", m1["seen"].get("/mcp", 0) - seen0.get("/mcp", 0) >= 10 and m1["seen"].get("401", 0) > seen0.get("401", 0), {k: m1["seen"][k] - seen0.get(k, 0) for k in m1["seen"]})
        # 4. session hijack: another API key presenting the same session id
        r = await c.post("/mcp", headers={**mc.h, "Authorization": "Bearer spike-token-b"}, json={"jsonrpc": "2.0", "id": 8, "method": "tools/call", "params": {"name": "a2a_inbox", "arguments": {}}})
        txt = r.text[:200].replace("\n", " ")
        check("D12 [record] foreign API key re-using another key's Mcp-Session-Id", True, f"status={r.status_code} body={txt}")
        # 5. protocol versions
        for pv in ("2025-03-26", "2025-06-18", "2025-11-25"):
            body = json.loads(json.dumps(INIT)); body["params"]["protocolVersion"] = pv
            r = await c.post("/mcp", headers={**H, "Authorization": "Bearer spike-token"}, json=body)
            msg = sse_json(r.text) if r.status_code == 200 else None
            check(f"D12 [record] initialize with protocolVersion {pv}", True, f"status={r.status_code} negotiated={(msg or {}).get('result', {}).get('protocolVersion')} sid={bool(r.headers.get('mcp-session-id'))}")
        # 6. blocking tool does not starve others
        m_a = Mcp(c); await m_a.init(); await m_a.call("a2a_hello", {"handle": "card-a/blk"})
        m_b = Mcp(c); await m_b.init(); await m_b.call("a2a_hello", {"handle": "card-a/oth"})
        t0 = time.perf_counter()
        blk = asyncio.create_task(m_a.call("a2a_wait", {"seconds": 5}))
        await asyncio.sleep(0.3)
        lats = []
        for _ in range(30):
            t1 = time.perf_counter(); await m_b.call("a2a_inbox", {}); lats.append(time.perf_counter() - t1)
        same = []
        sblk = asyncio.create_task(m_a.call("a2a_wait", {"seconds": 3}))
        await asyncio.sleep(0.2)
        t1 = time.perf_counter(); r2 = await m_a.call("a2a_inbox", {}); same_session_dt = time.perf_counter() - t1
        await blk; await sblk
        check("D12 long blocking tool call (a2a_wait 5s) does not starve other MCP sessions", pct(lats, .99) < 0.25, f"other-session inbox p50={1000*pct(lats,.5):.1f}ms p99={1000*pct(lats,.99):.1f}ms during a 5s a2a_wait")
        check("D12 [record] second call on the SAME session while a2a_wait is blocking", True, f"returned after {1000*same_session_dt:.0f}ms (blocking tool was 3s)")
        # 7. wake long-poll starvation: latency of mcp calls with N parked listeners vs 0
        base_l = []
        for _ in range(100):
            t1 = time.perf_counter(); await m_b.call("a2a_inbox", {}); base_l.append(time.perf_counter() - t1)
        out = {"mcp_inbox_idle_ms": {"p50": round(1000 * pct(base_l, .5), 1), "p99": round(1000 * pct(base_l, .99), 1)}}
        if a.with_listeners:
            n = a.with_listeners
            async def park(i):
                try:
                    await c.post("/wake/listen", headers={**auth(), "X-Coord-Handle": f"card-a/park{i}", "X-Coord-Wait": "30"})
                except Exception:
                    pass
            ptasks = [asyncio.create_task(park(i)) for i in range(n)]
            await asyncio.sleep(3)
            mm = await metrics(c)
            lp = []
            for _ in range(100):
                t1 = time.perf_counter(); await m_b.call("a2a_inbox", {}); lp.append(time.perf_counter() - t1)
            out[f"mcp_inbox_with_{mm['listeners']}_parked_ms"] = {"p50": round(1000 * pct(lp, .5), 1), "p99": round(1000 * pct(lp, .99), 1)}
            check(f"D12 {mm['listeners']} parked /wake/listen requests do not starve MCP calls (p99 < 100ms)", pct(lp, .99) < 0.1, out)
            for t in ptasks: t.cancel()
            await asyncio.gather(*ptasks, return_exceptions=True)
        print(json.dumps(out))
        # 8. official mcp client
        try:
            from mcp import ClientSession
            from mcp.client.streamable_http import streamable_http_client
            from mcp.shared._httpx_utils import create_mcp_http_client
            hc = create_mcp_http_client(headers={"Authorization": "Bearer spike-token"})
            async with hc:
                async with streamable_http_client(base + "/mcp", http_client=hc) as streams:
                    rs, ws = streams[0], streams[1]
                    async with ClientSession(rs, ws) as s:
                        init = await s.initialize()
                        tl = await s.list_tools()
                        res = await s.call_tool("a2a_hello", {"handle": "card-a/official"})
                        check("D12 official mcp 2.3.0 client: initialize + list_tools + call_tool against the mounted app", len(tl.tools) == 5 and "bound card-a/official" in res.content[0].text, f"proto={init.protocol_version} {res.content[0].text}")
        except Exception as e:
            check("D12 official mcp 2.3.0 client against the mounted app", False, repr(e)[:300])
        mf = await metrics(c)
        print("mcp bindings:", mf["mcp_bindings"], "db_errors:", mf["db_errors"])
    bad = [x for x in R if not x["pass"]]
    print(f"\n{len(R)-len(bad)}/{len(R)} checks passed")
    log_dir = Path(a.log_dir)
    log_dir.mkdir(parents=True, exist_ok=True)
    with open(log_dir / f"{a.tag}.json", "w", encoding="utf-8") as log_file:
        json.dump(R, log_file, indent=1)
if __name__ == "__main__":
    a = parse_args()
    asyncio.run(main())
