"""The client end of the admin socket (S1-ADMIN): connect, send one line, read one line."""

from __future__ import annotations

import socket
from typing import Any, Protocol

from coordination import configfile
from coordination.admin.protocol import (
    MAX_LINE,
    AdminError,
    decode_reply,
    encode_request,
)


def default_timeouts() -> tuple[float, float]:
    """The (connect, reply) timeouts of the schema defaults, `client.cli_connect_timeout_s` and
    `client.cli_reply_timeout_s`. The CLI passes the values it read from `config.json` instead."""
    sch = configfile.schema()
    connect, reply = sch.get("client.cli_connect_timeout_s"), sch.get("client.cli_reply_timeout_s")
    assert connect is not None and reply is not None
    return float(connect.default), float(reply.default)


class Unreachable(Exception):
    """The socket cannot be reached: not running here, wrong path, or no permission."""


class AdminClient(Protocol):
    def call(self, cmd: str, args: dict[str, Any] | None = None) -> dict[str, Any]:
        """Run a command and return its result. Raises `AdminError` (the server refused or failed)
        or `Unreachable`."""
        ...


class UnixClient:
    def __init__(self, path: str, *, connect_timeout_s: float | None = None, reply_timeout_s: float | None = None) -> None:
        default_connect, default_reply = default_timeouts()
        self._path = path
        self._connect_timeout_s = default_connect if connect_timeout_s is None else connect_timeout_s
        self._reply_timeout_s = default_reply if reply_timeout_s is None else reply_timeout_s

    @property
    def path(self) -> str:
        return self._path

    def call(self, cmd: str, args: dict[str, Any] | None = None) -> dict[str, Any]:
        sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        try:
            sock.settimeout(self._connect_timeout_s)
            try:
                sock.connect(self._path)
            except FileNotFoundError:
                raise Unreachable(f"no admin socket at {self._path}; is the server running in this container?") from None
            except PermissionError:
                raise Unreachable(f"no permission to use the admin socket at {self._path} (it is mode 0600)") from None
            except OSError as exc:
                raise Unreachable(f"cannot connect to {self._path}: {exc.strerror or type(exc).__name__}") from None
            sock.settimeout(self._reply_timeout_s)
            sock.sendall(encode_request(cmd, args))
            buf = bytearray()
            while b"\n" not in buf:
                try:
                    chunk = sock.recv(65536)
                except TimeoutError:
                    raise AdminError("timeout", "the server did not answer in time") from None
                if not chunk:
                    break
                buf += chunk
                if len(buf) > MAX_LINE:
                    raise AdminError("bad_reply", "the server's reply is too long")
        finally:
            sock.close()
        if b"\n" not in buf:
            raise AdminError("bad_reply", "the server closed the connection without a complete reply")
        return decode_reply(bytes(buf).split(b"\n", 1)[0])
