"""Unit and loopback smoke tests for Z34 standalone `remote_peer.py`."""

from __future__ import annotations

import ast
import importlib.util
import json
import os
import subprocess
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from types import SimpleNamespace

import pytest
from conftest import PLUGIN_DIR

try:
    REPO_ROOT: Path | None = PLUGIN_DIR.parents[1]
except IndexError:
    REPO_ROOT = None

TOOLS_DIR = REPO_ROOT / "tools" / "coordination" if REPO_ROOT is not None else Path("/nonexistent")
REMOTE_PEER_PATH = TOOLS_DIR / "remote_peer.py"

pytestmark = pytest.mark.skipif(
    not TOOLS_DIR.is_dir(),
    reason="tools/coordination outside server Docker build context",
)


def _load_remote_peer():
    spec = importlib.util.spec_from_file_location("coord_remote_peer", REMOTE_PEER_PATH)
    assert spec is not None and spec.loader is not None
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    return mod


def test_remote_peer_exists_outside_shipped_plugin_paths():
    assert REMOTE_PEER_PATH.is_file()
    assert not REMOTE_PEER_PATH.is_relative_to(PLUGIN_DIR)
    assert REMOTE_PEER_PATH.relative_to(REPO_ROOT).parts[:2] == ("tools", "coordination")


def test_remote_peer_uses_only_stdlib_imports():
    tree = ast.parse(REMOTE_PEER_PATH.read_text(encoding="utf-8"), filename=str(REMOTE_PEER_PATH))
    imported: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                imported.add(alias.name.split(".")[0])
        elif isinstance(node, ast.ImportFrom) and node.module:
            imported.add(node.module.split(".")[0])

    non_stdlib = sorted(imported - sys.stdlib_module_names)
    assert non_stdlib == [], f"remote_peer.py must be stdlib-only, found: {non_stdlib}"


def test_read_key_file_enforces_0600_and_validates_content(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    rp = _load_remote_peer()

    key_file = tmp_path / "peer.key"
    key_file.write_text("a2ak_test_01234567_secret\n", encoding="utf-8")
    key_file.chmod(0o600)
    assert rp.read_key_file(key_file) == "a2ak_test_01234567_secret"

    key_file.chmod(0o400)
    assert rp.read_key_file(key_file) == "a2ak_test_01234567_secret"

    for bad_mode in (0o640, 0o644, 0o604, 0o660, 0o700, 0o4600):
        key_file.chmod(bad_mode)
        with pytest.raises(rp.KeyFileError, match="permissions"):
            rp.read_key_file(key_file)

    key_file.chmod(0o600)
    symlink = tmp_path / "peer.link"
    symlink.symlink_to(key_file)
    with pytest.raises(rp.KeyFileError, match="symlink"):
        rp.read_key_file(symlink)

    with pytest.raises(rp.KeyFileError, match="regular file"):
        rp.read_key_file(tmp_path)

    with pytest.raises(rp.KeyFileError, match="Cannot inspect"):
        rp.read_key_file(tmp_path / "missing.key")

    empty_file = tmp_path / "empty.key"
    empty_file.write_text("\n", encoding="utf-8")
    empty_file.chmod(0o600)
    with pytest.raises(rp.KeyFileError, match="empty"):
        rp.read_key_file(empty_file)

    ws_file = tmp_path / "multi.key"
    ws_file.write_text("line1\nline2\n", encoding="utf-8")
    ws_file.chmod(0o600)
    with pytest.raises(rp.KeyFileError, match="whitespace"):
        rp.read_key_file(ws_file)

    if hasattr(os, "getuid"):
        real_lstat = os.lstat

        def fake_lstat(path):
            st = real_lstat(path)
            return SimpleNamespace(st_mode=st.st_mode, st_uid=os.getuid() + 1)

        monkeypatch.setattr(os, "lstat", fake_lstat)
        with pytest.raises(rp.KeyFileError, match="owned by uid"):
            rp.read_key_file(key_file)


def test_normalize_base_url_scheme_and_suffix():
    rp = _load_remote_peer()

    assert rp.normalize_base_url("http://127.0.0.1:8121") == "http://127.0.0.1:8121"
    assert rp.normalize_base_url("http://127.0.0.1:8121/a2a/v1/") == "http://127.0.0.1:8121"
    assert rp.normalize_base_url("http://localhost:8120/a2a/v1") == "http://localhost:8120"
    assert rp.normalize_base_url("https://coord.example.com/a2a/v1") == "https://coord.example.com"
    assert (
        rp.normalize_base_url("http://remote.example.com:8121", allow_insecure_http=True)
        == "http://remote.example.com:8121"
    )

    with pytest.raises(rp.PeerError, match="non-loopback"):
        rp.normalize_base_url("http://remote.example.com:8121")

    with pytest.raises(rp.PeerError, match="credentials"):
        rp.normalize_base_url("https://user:pass@coord.example.com")


def test_cli_send_get_and_no_secret_leak_smoke(tmp_path: Path):
    secret = "a2ak_test_12345678_superSecretKeyNeverPrintThisValue"
    key_file = tmp_path / "peer.key"
    key_file.write_text(secret + "\n", encoding="utf-8")
    key_file.chmod(0o600)

    recorded: list[dict[str, object]] = []
    fail_with_secret_echo = {"enabled": False}

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, format, *args):  # noqa: A002
            return

        def _record(self, raw_body: bytes):
            recorded.append(
                {
                    "method": self.command,
                    "path": self.path,
                    "auth": self.headers.get("Authorization"),
                    "version": self.headers.get("A2A-Version"),
                    "body": json.loads(raw_body.decode("utf-8")) if raw_body else None,
                }
            )

        def do_POST(self):  # noqa: N802
            length = int(self.headers.get("Content-Length", "0"))
            raw = self.rfile.read(length) if length else b""
            self._record(raw)
            if fail_with_secret_echo["enabled"]:
                payload = json.dumps({"error": f"unauthorized token={secret}"}).encode("utf-8")
                self.send_response(401)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(payload)))
                self.end_headers()
                self.wfile.write(payload)
                return

            body = json.loads(raw.decode("utf-8"))
            if "jsonrpc" in body:
                resp = {
                    "jsonrpc": "2.0",
                    "id": body["id"],
                    "result": {"task": {"id": "task-rpc-1", "status": {"state": "TASK_STATE_SUBMITTED"}}},
                }
            else:
                resp = {"task": {"id": "task-rest-1", "status": {"state": "TASK_STATE_SUBMITTED"}}}
            out = json.dumps(resp).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/a2a+json")
            self.send_header("Content-Length", str(len(out)))
            self.end_headers()
            self.wfile.write(out)

        def do_GET(self):  # noqa: N802
            self._record(b"")
            out = json.dumps({"id": "task-rest-1", "status": {"state": "TASK_STATE_WORKING"}}).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/a2a+json")
            self.send_header("Content-Length", str(len(out)))
            self.end_headers()
            self.wfile.write(out)

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    base_url = f"http://127.0.0.1:{server.server_address[1]}"

    try:
        res_send = subprocess.run(
            [
                sys.executable,
                str(REMOTE_PEER_PATH),
                "send",
                "--url",
                base_url,
                "--key-file",
                str(key_file),
                "--to",
                "claude@box/main",
                "--text",
                "ping peer",
            ],
            capture_output=True,
            text=True,
            timeout=10,
        )
        assert res_send.returncode == 0, res_send.stderr
        assert secret not in res_send.stdout and secret not in res_send.stderr
        assert json.loads(res_send.stdout)["task"]["id"] == "task-rest-1"

        res_get = subprocess.run(
            [
                sys.executable,
                str(REMOTE_PEER_PATH),
                "get",
                "--url",
                base_url,
                "--key-file",
                str(key_file),
                "--task-id",
                "task-rest-1",
                "--history-length",
                "5",
            ],
            capture_output=True,
            text=True,
            timeout=10,
        )
        assert res_get.returncode == 0, res_get.stderr
        assert secret not in res_get.stdout and secret not in res_get.stderr
        assert json.loads(res_get.stdout)["status"]["state"] == "TASK_STATE_WORKING"

        res_rpc = subprocess.run(
            [
                sys.executable,
                str(REMOTE_PEER_PATH),
                "send",
                "--url",
                base_url + "/a2a/v1",
                "--key-file",
                str(key_file),
                "--tenant",
                "agy@box",
                "--text",
                "rpc ping",
                "--rpc",
            ],
            capture_output=True,
            text=True,
            timeout=10,
        )
        assert res_rpc.returncode == 0, res_rpc.stderr
        assert secret not in res_rpc.stdout and secret not in res_rpc.stderr
        assert json.loads(res_rpc.stdout)["result"]["task"]["id"] == "task-rpc-1"

        fail_with_secret_echo["enabled"] = True
        res_err = subprocess.run(
            [
                sys.executable,
                str(REMOTE_PEER_PATH),
                "send",
                "--url",
                base_url,
                "--key-file",
                str(key_file),
                "--tenant",
                "agy@box",
                "--text",
                "fail",
            ],
            capture_output=True,
            text=True,
            timeout=10,
        )
        assert res_err.returncode == 1
        assert secret not in res_err.stdout and secret not in res_err.stderr
        assert "[REDACTED]" in res_err.stderr

        key_file.chmod(0o644)
        res_perm = subprocess.run(
            [
                sys.executable,
                str(REMOTE_PEER_PATH),
                "get",
                "--url",
                base_url,
                "--key-file",
                str(key_file),
                "--task-id",
                "task-rest-1",
            ],
            capture_output=True,
            text=True,
            timeout=10,
        )
        assert res_perm.returncode == 2
        assert secret not in res_perm.stdout and secret not in res_perm.stderr
        assert "0600" in res_perm.stderr
    finally:
        server.shutdown()
        server.server_close()

    assert recorded[0]["path"] == "/a2a/v1/claude@box/message:send"
    assert recorded[0]["auth"] == f"Bearer {secret}"
    assert recorded[0]["version"] == "1.0"
    assert recorded[0]["body"]["message"]["metadata"] == {"coord": {"to": "claude@box/main"}}
    assert recorded[1]["method"] == "GET"
    assert recorded[1]["path"] == "/a2a/v1/tasks/task-rest-1?historyLength=5"
    assert recorded[2]["path"] == "/a2a/v1"
    assert recorded[2]["body"]["method"] == "SendMessage"


def test_redirect_is_refused_without_forwarding_authorization(tmp_path: Path):
    secret = "a2ak_test_87654321_RedirectMustNeverForwardBearer"
    key_file = tmp_path / "peer.key"
    key_file.write_text(secret + "\n", encoding="utf-8")
    key_file.chmod(0o600)

    target_hits: list[dict[str, object]] = []

    class TargetHandler(BaseHTTPRequestHandler):
        def log_message(self, format, *args):  # noqa: A002
            return

        def do_POST(self):  # noqa: N802
            target_hits.append({"path": self.path, "auth": self.headers.get("Authorization")})
            self.send_response(200)
            self.end_headers()

        def do_GET(self):  # noqa: N802
            target_hits.append({"path": self.path, "auth": self.headers.get("Authorization")})
            self.send_response(200)
            self.end_headers()

    target_srv = ThreadingHTTPServer(("127.0.0.1", 0), TargetHandler)
    target_thread = threading.Thread(target=target_srv.serve_forever, daemon=True)
    target_thread.start()
    target_url = f"http://127.0.0.1:{target_srv.server_address[1]}/steal"

    class RedirectHandler(BaseHTTPRequestHandler):
        def log_message(self, format, *args):  # noqa: A002
            return

        def do_POST(self):  # noqa: N802
            self.send_response(302)
            self.send_header("Location", target_url)
            self.end_headers()

    redir_srv = ThreadingHTTPServer(("127.0.0.1", 0), RedirectHandler)
    redir_thread = threading.Thread(target=redir_srv.serve_forever, daemon=True)
    redir_thread.start()
    redir_url = f"http://127.0.0.1:{redir_srv.server_address[1]}"

    try:
        res = subprocess.run(
            [
                sys.executable,
                str(REMOTE_PEER_PATH),
                "send",
                "--url",
                redir_url,
                "--key-file",
                str(key_file),
                "--tenant",
                "agy@box",
                "--text",
                "hello",
            ],
            capture_output=True,
            text=True,
            timeout=10,
        )
        assert res.returncode == 1
        assert "302" in res.stderr
        assert secret not in res.stdout and secret not in res.stderr
        assert target_hits == []
    finally:
        redir_srv.shutdown()
        redir_srv.server_close()
        target_srv.shutdown()
        target_srv.server_close()


def test_rpc_error_and_invalid_timeout_handling(tmp_path: Path):
    secret = "a2ak_test_11112222_RpcErrorExitCodeCheck"
    key_file = tmp_path / "peer.key"
    key_file.write_text(secret + "\n", encoding="utf-8")
    key_file.chmod(0o600)

    rp = _load_remote_peer()
    for bad_timeout in (0.0, -5.0, float("nan"), float("inf")):
        with pytest.raises(rp.PeerError, match="Timeout"):
            rp._validate_timeout(bad_timeout)

        res_bad = subprocess.run(
            [
                sys.executable,
                str(REMOTE_PEER_PATH),
                "get",
                "--url",
                "http://127.0.0.1:8121",
                "--key-file",
                str(key_file),
                "--task-id",
                "t1",
                "--timeout",
                str(bad_timeout),
            ],
            capture_output=True,
            text=True,
            timeout=10,
        )
        assert res_bad.returncode == 2
        assert secret not in res_bad.stderr

    class RpcErrorHandler(BaseHTTPRequestHandler):
        def log_message(self, format, *args):  # noqa: A002
            return

        def do_POST(self):  # noqa: N802
            length = int(self.headers.get("Content-Length", "0"))
            body = json.loads(self.rfile.read(length).decode("utf-8"))
            out = json.dumps(
                {
                    "jsonrpc": "2.0",
                    "id": body["id"],
                    "error": {"code": -32001, "message": "not found"},
                }
            ).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(out)))
            self.end_headers()
            self.wfile.write(out)

    srv = ThreadingHTTPServer(("127.0.0.1", 0), RpcErrorHandler)
    thread = threading.Thread(target=srv.serve_forever, daemon=True)
    thread.start()
    try:
        res = subprocess.run(
            [
                sys.executable,
                str(REMOTE_PEER_PATH),
                "get",
                "--url",
                f"http://127.0.0.1:{srv.server_address[1]}",
                "--key-file",
                str(key_file),
                "--task-id",
                "missing",
                "--rpc",
            ],
            capture_output=True,
            text=True,
            timeout=10,
        )
        assert res.returncode == 1
        assert secret not in res.stdout and secret not in res.stderr
        assert json.loads(res.stdout)["error"]["code"] == -32001
    finally:
        srv.shutdown()
        srv.server_close()
