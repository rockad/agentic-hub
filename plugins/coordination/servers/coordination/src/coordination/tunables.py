"""The process-wide tunables: the `Config` the running server was built from.

Modules that are not handed a `Config` read a tunable (a limit, a window, a cap) from `get()` at the time
they need it, never at import time, so one object holds every setting and `config.json` is the only place
a value is chosen. `app.create_app` and the server start-up call `install`. Until something installs one,
`get()` returns the schema defaults (what a unit test of one module wants).
"""

from __future__ import annotations

from coordination.config import Config

_current: Config = Config.from_data({})


def get() -> Config:
    return _current


def install(config: Config) -> None:
    global _current
    _current = config


def reset() -> None:
    """Back to the schema defaults (the tests call this between tests)."""
    install(Config.from_data({}))
