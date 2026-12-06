"""Container healthcheck: `python3 -m coordination.healthcheck`. Exit 0 if /healthz answers ok."""

from __future__ import annotations

import json
import os
import sys
import urllib.request

from coordination.config import Config, ConfigError


def check(timeout: float = 3.0) -> bool:
    """True if `/healthz` answers exactly `{"ok":true}`. Prints nothing, whatever happens.

    Only the listen address is needed, and that is a bootstrap environment variable (`A2A_LISTEN`), so
    `config.json` is not read here: the server itself refuses to start without it. A bad environment is
    unhealthy too, and is reported as False rather than as a traceback."""
    try:
        host, port = Config.from_data({}, os.environ).listen_host_port
    except ConfigError:
        return False
    if host in ("0.0.0.0", "::"):
        host = "127.0.0.1"
    try:
        with urllib.request.urlopen(f"http://{host}:{port}/healthz", timeout=timeout) as resp:
            return resp.status == 200 and json.load(resp) == {"ok": True}
    except (OSError, ValueError):
        return False


if __name__ == "__main__":
    sys.exit(0 if check() else 1)
