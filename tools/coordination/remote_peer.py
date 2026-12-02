#!/usr/bin/env python3
"""Standalone remote-peer test CLI for the A2A coordination server (Z34).

Uses Python standard library only. Reads the bearer API key from a mode-0600
(or stricter) regular file owned by the current user and never logs or prints
the key value. Supports `send` and `get` over the A2A `/a2a/v1` binding.
"""

from __future__ import annotations

import argparse
import http.client
import ipaddress
import json
import math
import os
import stat
import sys
import urllib.error
import urllib.parse
import urllib.request
import uuid
from pathlib import Path
from typing import Any

A2A_VERSION = "1.0"
DEFAULT_TIMEOUT_S = 30.0


class PeerError(Exception):
    """Base error whose message never contains the bearer API key."""


class KeyFileError(PeerError):
    """Raised when the key file is missing, unsafe, unreadable, or malformed."""


def redact_secret(text: str, secret: str) -> str:
    """Replace any occurrence of `secret` in `text` with `[REDACTED]`."""
    if not secret:
        return text
    return text.replace(secret, "[REDACTED]")


def read_key_file(path: str | os.PathLike[str]) -> str:
    """Read a single-line API key from a 0600 (or stricter) owner-only regular file."""
    key_path = Path(path)
    try:
        lstat_res = os.lstat(key_path)
    except OSError as exc:
        raise KeyFileError(f"Cannot inspect key file {key_path}: {exc.strerror or exc}") from None

    if stat.S_ISLNK(lstat_res.st_mode):
        raise KeyFileError(f"Key file must not be a symlink: {key_path}")
    if not stat.S_ISREG(lstat_res.st_mode):
        raise KeyFileError(f"Key file must be a regular file: {key_path}")

    if hasattr(os, "getuid") and lstat_res.st_uid != os.getuid():
        raise KeyFileError(f"Key file must be owned by uid {os.getuid()}: {key_path}")

    mode = stat.S_IMODE(lstat_res.st_mode)
    if mode & ~0o600:
        raise KeyFileError(
            f"Key file {key_path} permissions {oct(mode)} are too open; require 0600 or 0400"
        )

    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
    try:
        fd = os.open(key_path, flags)
    except OSError as exc:
        raise KeyFileError(f"Cannot open key file {key_path}: {exc.strerror or exc}") from None

    try:
        fstat_res = os.fstat(fd)
        if not stat.S_ISREG(fstat_res.st_mode):
            raise KeyFileError(f"Key file must be a regular file: {key_path}")
        if hasattr(os, "getuid") and fstat_res.st_uid != os.getuid():
            raise KeyFileError(f"Key file must be owned by uid {os.getuid()}: {key_path}")
        if stat.S_IMODE(fstat_res.st_mode) & ~0o600:
            raise KeyFileError(f"Key file permissions are too open: {key_path}")
        with os.fdopen(fd, "r", encoding="utf-8") as handle:
            fd = -1
            raw = handle.read()
    except UnicodeDecodeError:
        raise KeyFileError(f"Key file is not valid UTF-8: {key_path}") from None
    finally:
        if fd >= 0:
            os.close(fd)

    key = raw.rstrip("\r\n")
    if not key:
        raise KeyFileError(f"Key file is empty: {key_path}")
    if any(ch.isspace() for ch in key):
        raise KeyFileError(f"Key file must contain a single key without whitespace: {key_path}")
    return key


def _is_loopback_host(hostname: str | None) -> bool:
    if not hostname:
        return False
    host = hostname.strip().lower()
    if host == "localhost":
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def normalize_base_url(url: str, *, allow_insecure_http: bool = False) -> str:
    """Validate target URL and strip any trailing `/a2a/v1` suffix."""
    parsed = urllib.parse.urlsplit(url.strip())
    if parsed.scheme not in ("https", "http") or not parsed.netloc:
        raise PeerError(f"Invalid server URL (expected https:// or http://): {url!r}")
    if parsed.username or parsed.password:
        raise PeerError("Server URL must not embed credentials")
    if parsed.scheme == "http" and not allow_insecure_http and not _is_loopback_host(parsed.hostname):
        raise PeerError(
            "Refusing plain http:// to non-loopback host; use https:// or pass --allow-insecure-http"
        )
    path = parsed.path.rstrip("/")
    if path.endswith("/a2a/v1"):
        path = path[: -len("/a2a/v1")]
    return urllib.parse.urlunsplit((parsed.scheme, parsed.netloc, path, "", ""))


class _NoRedirectHandler(urllib.request.HTTPRedirectHandler):
    """Refuse all 3xx redirects so bearer credentials never cross origins."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise urllib.error.HTTPError(
            req.full_url,
            code,
            f"HTTP redirect ({code}) refused without following",
            headers,
            fp,
        )


_OPENER = urllib.request.build_opener(_NoRedirectHandler())


def _validate_timeout(timeout: float) -> float:
    if not math.isfinite(timeout) or timeout <= 0:
        raise PeerError(f"Timeout must be a positive finite number, got {timeout!r}")
    return timeout


def _request_json(
    method: str,
    url: str,
    key: str,
    payload: dict[str, Any] | None = None,
    *,
    timeout: float = DEFAULT_TIMEOUT_S,
) -> tuple[int, Any]:
    timeout = _validate_timeout(timeout)
    headers: dict[str, str] = {
        "Authorization": f"Bearer {key}",
        "A2A-Version": A2A_VERSION,
        "Accept": "application/a2a+json, application/json",
    }
    data: bytes | None = None
    if payload is not None:
        headers["Content-Type"] = "application/a2a+json"
        data = json.dumps(payload).encode("utf-8")

    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with _OPENER.open(req, timeout=timeout) as resp:
            raw_body = resp.read().decode("utf-8", "replace")
            status = resp.status
    except urllib.error.HTTPError as exc:
        err_body = exc.read().decode("utf-8", "replace") if exc.fp is not None else ""
        safe_body = redact_secret(err_body, key)
        if not safe_body.strip():
            raise PeerError(f"HTTP {exc.code}: {redact_secret(str(exc.reason), key)}") from None
        try:
            parsed_err = json.loads(safe_body)
        except json.JSONDecodeError:
            parsed_err = safe_body
        raise PeerError(
            f"HTTP {exc.code}: {json.dumps(parsed_err) if isinstance(parsed_err, dict) else parsed_err}"
        ) from None
    except urllib.error.URLError as exc:
        reason = redact_secret(str(exc.reason), key)
        raise PeerError(f"Request failed: {reason}") from None
    except (OSError, http.client.HTTPException) as exc:
        raise PeerError(f"Network error: {redact_secret(str(exc), key)}") from None

    safe_text = redact_secret(raw_body, key)
    if not safe_text.strip():
        return status, {}
    try:
        return status, json.loads(safe_text)
    except json.JSONDecodeError:
        return status, {"raw": safe_text}


def send_message(
    *,
    base_url: str,
    key: str,
    text: str,
    tenant: str | None = None,
    to: str | None = None,
    message_id: str | None = None,
    context_id: str | None = None,
    task_id: str | None = None,
    return_immediately: bool = True,
    use_rpc: bool = False,
    timeout: float = DEFAULT_TIMEOUT_S,
) -> Any:
    """Send a text message using the A2A REST or JSON-RPC binding."""
    resolved_tenant = tenant
    if not resolved_tenant and to and "/" in to:
        resolved_tenant = to.split("/", 1)[0]
    if not resolved_tenant:
        raise PeerError("Missing --tenant (required unless derivable from --to <card>/<handle>)")

    message: dict[str, Any] = {
        "messageId": message_id or str(uuid.uuid4()),
        "role": "ROLE_USER",
        "parts": [{"text": text}],
    }
    if context_id:
        message["contextId"] = context_id
    if task_id:
        message["taskId"] = task_id
    if to:
        message["metadata"] = {"coord": {"to": to}}

    configuration = {"returnImmediately": return_immediately}

    if use_rpc:
        rpc_body = {
            "jsonrpc": "2.0",
            "id": str(uuid.uuid4()),
            "method": "SendMessage",
            "params": {
                "tenant": resolved_tenant,
                "message": message,
                "configuration": configuration,
            },
        }
        _, body = _request_json("POST", f"{base_url}/a2a/v1", key, rpc_body, timeout=timeout)
        return body

    quoted_tenant = urllib.parse.quote(resolved_tenant, safe="@")
    rest_body = {
        "message": message,
        "configuration": configuration,
    }
    _, body = _request_json(
        "POST",
        f"{base_url}/a2a/v1/{quoted_tenant}/message:send",
        key,
        rest_body,
        timeout=timeout,
    )
    return body


def get_task(
    *,
    base_url: str,
    key: str,
    task_id: str,
    tenant: str | None = None,
    history_length: int | None = None,
    use_rpc: bool = False,
    timeout: float = DEFAULT_TIMEOUT_S,
) -> Any:
    """Fetch a task by id using the A2A REST or JSON-RPC binding."""
    if not task_id:
        raise PeerError("Missing --task-id")

    if use_rpc:
        params: dict[str, Any] = {"id": task_id}
        if tenant:
            params["tenant"] = tenant
        if history_length is not None:
            params["historyLength"] = history_length
        rpc_body = {
            "jsonrpc": "2.0",
            "id": str(uuid.uuid4()),
            "method": "GetTask",
            "params": params,
        }
        _, body = _request_json("POST", f"{base_url}/a2a/v1", key, rpc_body, timeout=timeout)
        return body

    quoted_id = urllib.parse.quote(task_id, safe="")
    if tenant:
        quoted_tenant = urllib.parse.quote(tenant, safe="@")
        url = f"{base_url}/a2a/v1/{quoted_tenant}/tasks/{quoted_id}"
    else:
        url = f"{base_url}/a2a/v1/tasks/{quoted_id}"
    if history_length is not None:
        url = f"{url}?historyLength={int(history_length)}"
    _, body = _request_json("GET", url, key, None, timeout=timeout)
    return body


def build_parser() -> argparse.ArgumentParser:
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument(
        "--url",
        default=os.environ.get("A2A_PEER_URL"),
        help="Base A2A server URL (or set A2A_PEER_URL)",
    )
    common.add_argument(
        "--key-file",
        default=os.environ.get("A2A_PEER_KEY_FILE"),
        help="Path to mode-0600 file holding the bearer API key (or set A2A_PEER_KEY_FILE)",
    )
    common.add_argument(
        "--timeout",
        type=float,
        default=DEFAULT_TIMEOUT_S,
        help=f"Request timeout in seconds (default: {DEFAULT_TIMEOUT_S})",
    )
    common.add_argument(
        "--allow-insecure-http",
        action="store_true",
        help="Allow plain http:// to non-loopback hosts (test only)",
    )
    common.add_argument(
        "--rpc",
        action="store_true",
        help="Use JSON-RPC POST /a2a/v1 instead of HTTP+JSON REST",
    )

    parser = argparse.ArgumentParser(
        prog="remote-peer",
        description="Standalone stdlib A2A 1.0 remote-peer test CLI (Z34).",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    p_send = sub.add_parser("send", parents=[common], help="Send a message via SendMessage")
    p_send.add_argument("--tenant", help="Target card id (derived from --to <card>/<handle> if omitted)")
    p_send.add_argument("--to", help="Recipient handle (sets metadata.coord.to)")
    p_send.add_argument("--text", required=True, help="Message text to send (use '-' to read stdin)")
    p_send.add_argument("--message-id", help="Explicit messageId (defaults to UUIDv4)")
    p_send.add_argument("--context-id", help="Optional contextId")
    p_send.add_argument("--task-id", help="Optional taskId for follow-up messages")
    p_send.add_argument(
        "--blocking",
        action="store_true",
        help="Request blocking delivery (configuration.returnImmediately=false)",
    )

    p_get = sub.add_parser("get", parents=[common], help="Fetch task status via GetTask")
    p_get.add_argument("--task-id", required=True, help="Task id to retrieve")
    p_get.add_argument("--tenant", help="Optional tenant card id")
    p_get.add_argument("--history-length", type=int, help="Optional max history items")

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    if not args.url:
        print("Error: --url or A2A_PEER_URL is required", file=sys.stderr)
        return 2
    if not args.key_file:
        print("Error: --key-file or A2A_PEER_KEY_FILE is required", file=sys.stderr)
        return 2
    if not math.isfinite(args.timeout) or args.timeout <= 0:
        print(f"Error: --timeout must be a positive finite number, got {args.timeout!r}", file=sys.stderr)
        return 2

    key = ""
    try:
        key = read_key_file(args.key_file)
        base_url = normalize_base_url(args.url, allow_insecure_http=args.allow_insecure_http)
        if args.command == "send":
            text = sys.stdin.read() if args.text == "-" else args.text
            result = send_message(
                base_url=base_url,
                key=key,
                text=text,
                tenant=args.tenant,
                to=args.to,
                message_id=args.message_id,
                context_id=args.context_id,
                task_id=args.task_id,
                return_immediately=not args.blocking,
                use_rpc=args.rpc,
                timeout=args.timeout,
            )
        else:
            result = get_task(
                base_url=base_url,
                key=key,
                task_id=args.task_id,
                tenant=args.tenant,
                history_length=args.history_length,
                use_rpc=args.rpc,
                timeout=args.timeout,
            )
    except KeyFileError as exc:
        print(f"Error: {redact_secret(str(exc), key)}", file=sys.stderr)
        return 2
    except PeerError as exc:
        print(f"Error: {redact_secret(str(exc), key)}", file=sys.stderr)
        return 1

    print(redact_secret(json.dumps(result, indent=2), key))
    if args.rpc and isinstance(result, dict) and "error" in result:
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
