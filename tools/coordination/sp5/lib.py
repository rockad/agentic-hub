import asyncio
import json
import os
import time
import uuid

import httpx

BASE = os.environ.get("A2A_SPIKE_URL", "http://127.0.0.1:18130")
TOK = os.environ.get("A2A_SPIKE_TOKEN", "spike-token")
HDR = {"A2A-Version": "1.0"}


def auth(tok=TOK):
    return {"Authorization": f"Bearer {tok}", **HDR}


def new_client(base=None, **kw):
    return httpx.AsyncClient(base_url=base or BASE, timeout=httpx.Timeout(30.0, read=300.0),
                             limits=httpx.Limits(max_connections=1200, max_keepalive_connections=600), **kw)


def sse_json(text: str):
    """Parse a text/event-stream body (or plain JSON) into the last JSON-RPC message."""
    text = text.strip()
    if text.startswith("{"):
        return json.loads(text)
    last = None
    for line in text.splitlines():
        if line.startswith("data:"):
            last = json.loads(line[5:].strip())
    return last


class A2A:
    def __init__(self, client: httpx.AsyncClient, tok=TOK):
        self.c, self.tok = client, tok
        self.h = {**auth(tok), "Content-Type": "application/json"}

    async def rpc(self, method, params):
        r = await self.c.post("/a2a/v1", headers=self.h,
                              json={"jsonrpc": "2.0", "id": uuid.uuid4().hex[:8], "method": method, "params": params})
        return r.status_code, r.json()

    def send_params(self, to, text, mid=None, **meta):
        return {"message": {"messageId": mid or uuid.uuid4().hex, "role": "ROLE_USER", "parts": [{"text": text}],
                            "metadata": {"coord": {"to": to, **meta}}}}

    async def send_rpc(self, to, text, mid=None, **meta):
        sc, j = await self.rpc("SendMessage", self.send_params(to, text, mid, **meta))
        return sc, j, (j.get("result", {}).get("task", {}) or {}).get("id")

    async def send_rest(self, to, text, mid=None, **meta):
        r = await self.c.post("/a2a/v1/message:send", headers=self.h, json=self.send_params(to, text, mid, **meta))
        j = r.json()
        return r.status_code, j, (j.get("task") or {}).get("id")

    async def get_rpc(self, tid):
        return await self.rpc("GetTask", {"id": tid})

    async def get_rest(self, tid):
        r = await self.c.get(f"/a2a/v1/tasks/{tid}", headers=self.h)
        return r.status_code, r.json()

    async def list_rpc(self, **p):
        return await self.rpc("ListTasks", p)

    async def list_rest(self, **q):
        r = await self.c.get("/a2a/v1/tasks", headers=self.h, params=q)
        return r.status_code, r.json()

    async def cancel_rpc(self, tid):
        return await self.rpc("CancelTask", {"id": tid})

    async def cancel_rest(self, tid):
        r = await self.c.post(f"/a2a/v1/tasks/{tid}:cancel", headers=self.h)
        return r.status_code, r.json()


class Mcp:
    """Minimal legacy stateful streamable-HTTP MCP client (what Claude Code / agy do)."""
    PV = "2025-06-18"

    def __init__(self, client, tok=TOK):
        self.c, self.tok, self.sid = client, tok, None
        self.h = {"Authorization": f"Bearer {tok}", "Content-Type": "application/json",
                  "Accept": "application/json, text/event-stream"}
        self._id = 0

    async def init(self):
        r = await self.c.post("/mcp", headers=self.h, json={"jsonrpc": "2.0", "id": 0, "method": "initialize",
                              "params": {"protocolVersion": self.PV, "capabilities": {},
                                         "clientInfo": {"name": "spike", "version": "1"}}})
        r.raise_for_status()
        self.sid = r.headers.get("mcp-session-id")
        h2 = {**self.h, "Mcp-Session-Id": self.sid, "MCP-Protocol-Version": self.PV}
        r2 = await self.c.post("/mcp", headers=h2, json={"jsonrpc": "2.0", "method": "notifications/initialized"})
        self.h = h2
        return self.sid, r.headers, r2.status_code

    async def call(self, name, args):
        self._id += 1
        r = await self.c.post("/mcp", headers=self.h, json={"jsonrpc": "2.0", "id": self._id, "method": "tools/call",
                              "params": {"name": name, "arguments": args}})
        if r.status_code != 200:
            return r.status_code, None
        msg = sse_json(r.text)
        if msg and "result" in msg:
            res = msg["result"]
            txt = "".join(c.get("text", "") for c in res.get("content", []))
            return 200, (txt, res.get("isError", False))
        return 200, (json.dumps(msg), True)


async def metrics(c, tok=TOK):
    r = await c.get("/spike/metrics", headers=auth(tok))
    return r.json()


async def reset(c, tok=TOK):
    await c.post("/spike/reset", headers=auth(tok))


async def wait_ready(base=None, secs=60):
    async with new_client(base) as c:
        t0 = time.time()
        while time.time() - t0 < secs:
            try:
                r = await c.get("/healthz")
                if r.status_code == 200:
                    return True
            except Exception:
                pass
            await asyncio.sleep(0.5)
    return False


def pct(xs, q):
    if not xs:
        return None
    s = sorted(xs)
    return s[min(len(s) - 1, int(q * len(s)))]
