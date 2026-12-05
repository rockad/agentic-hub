"""The opaque cursor of the paged MCP reads (#144): `cursor` in, `nextCursor` out.

A page of a result is a pure function of the stored task and the page number, so the cursor does not hold a
page: it holds what the next call must reuse to give the same result (the task or the frozen list of tasks,
the fields the first call computed that a later call cannot, a digest of the content that was paged), and it
binds that to the tool and the calling session. Rules:

- Signed (HMAC-SHA256) with a key the server generates per process, so a client cannot write or edit one, and a
  cursor from before a restart is simply invalid; the client starts again without it.
- Bound to the tool and the session handle that got it: both are covered by the signature but not carried in
  the token, so another tool, another session, or a changed handle cannot use it. The token is signed, not
  sealed: whoever holds it can read its state (task ids and counters, never any text), so it is not a secret.
- Expires (`ttl_s`).
- The signature is checked BEFORE anything is decoded, so an unsigned body is never inflated.
- Size-bounded both ways: a token longer than `MAX_CURSOR_CHARS` is refused, a state too big to fit one is a
  programming error at `encode` (never a silently truncated cursor), and an inflated body is capped.
- Every failure is the same constant `CursorError`: it never says which check failed.

The cursor grants nothing by itself. Every page is read again through the service with the caller's own
identity, so a revoked grant or a changed task is seen on each page, and what the cursor names is only a
selection among what the caller may read anyway.
"""

from __future__ import annotations

import base64
import binascii
import hashlib
import hmac
import json
import os
import zlib
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

#: The longest cursor a client may send or the server may issue: also the `maxLength` of the tool schemas.
MAX_CURSOR_CHARS = 16384
#: The most the signed body may inflate to.
_MAX_INFLATED = 128 * 1024
_VERSION = "v1"
_MESSAGE = "invalid or expired cursor"


class CursorError(Exception):
    """A cursor that cannot be used. The text is one constant, whatever was wrong."""

    def __init__(self) -> None:
        super().__init__(_MESSAGE)
        self.message = _MESSAGE


@dataclass(frozen=True)
class Cursor:
    tool: str
    handle: str
    page: int
    digest: str
    state: Mapping[str, Any]


def _b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).decode().rstrip("=")


def _unb64(text: str) -> bytes:
    if not text.isascii():
        raise CursorError
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


class CursorCodec:
    def __init__(self, key: bytes | None = None, *, ttl_s: int = 900) -> None:
        self._key = key if key is not None else os.urandom(32)
        self._ttl = ttl_s

    def _mac(self, body: str, tool: str, handle: str) -> str:
        # The tool and the session handle are authenticated but NOT in the token: the cursor is signed, not sealed
        # (anyone holding it can read the state, the task ids), so the raw handle is not put where a model could
        # echo it into a message. A reader that names another tool or handle computes another MAC and is refused.
        return _b64(hmac.new(self._key, f"{_VERSION}\x00{tool}\x00{handle}\x00{body}".encode(), hashlib.sha256).digest())

    def encode(self, *, tool: str, handle: str, page: int, digest: str, state: Mapping[str, Any], now: int) -> str:
        payload = {"p": page, "d": digest, "s": dict(state), "x": now + self._ttl}
        body = _b64(zlib.compress(json.dumps(payload, separators=(",", ":"), sort_keys=True).encode(), 9))
        token = f"{_VERSION}.{body}.{self._mac(body, tool, handle)}"
        if len(token) > MAX_CURSOR_CHARS:
            raise ValueError("the state of this cursor does not fit the cursor size bound")
        return token

    def decode(self, token: str, *, tool: str, handle: str, now: int) -> Cursor:
        try:
            return self._decode(token, tool, handle, now)
        except CursorError:
            raise
        except (ValueError, TypeError, KeyError, binascii.Error, zlib.error, UnicodeError):
            raise CursorError from None

    def _decode(self, token: str, tool: str, handle: str, now: int) -> Cursor:
        if not isinstance(token, str) or len(token) > MAX_CURSOR_CHARS:
            raise CursorError
        version, _, rest = token.partition(".")
        body, _, mac = rest.partition(".")
        if version != _VERSION or not body or not mac or not hmac.compare_digest(mac.encode(), self._mac(body, tool, handle).encode()):
            raise CursorError
        inflater = zlib.decompressobj()
        raw = inflater.decompress(_unb64(body), _MAX_INFLATED)
        if inflater.unconsumed_tail:  # more than the cap: not something this server wrote
            raise CursorError
        payload = json.loads(raw)
        page, digest, state = payload["p"], payload["d"], payload["s"]
        if (
            not isinstance(payload["x"], int)
            or payload["x"] < now
            or isinstance(page, bool)
            or not isinstance(page, int)
            or page < 2
            or not isinstance(digest, str)
            or not isinstance(state, dict)
        ):
            raise CursorError
        return Cursor(tool, handle, page, digest, state)
