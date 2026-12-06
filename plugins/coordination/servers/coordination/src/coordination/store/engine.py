"""The async Postgres engine (spec 1.2, D4, D37).

`A2A_DB_URL` carries no password. The password comes from the mode-0600 file named by
`A2A_DB_PASSWORD_FILE` and reaches asyncpg as a connect argument, so it is never in a URL, a
repr, a log line or an exception message. No `BEGIN IMMEDIATE`, no single-connection write
engine and no PRAGMA setup: those were the SQLite design and D4 retired them.

Pool settings are [design] and are the `server.db_pool_*` keys of config.json. SP5b ran SQLAlchemy's
defaults (pool of 5 with an overflow of 10; its scratch driver passes pool arguments only for SQLite
URLs), and that run met every gate, so the schema keeps them as defaults. `pool_pre_ping` is ours: after a
restart of the Postgres container the pool would otherwise hand out dead connections once each.
"""

from __future__ import annotations

from sqlalchemy import URL
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine

from coordination import tunables
from coordination.config import Config
from coordination.store.connect import ConnectParams, params_from_config

DRIVER = "postgresql+asyncpg"
APPLICATION_NAME = "a2a-coord"


def make_engine_from_params(params: ConnectParams, config: Config | None = None) -> AsyncEngine:
    """The pool is sized by `server.db_pool_size`, `server.db_max_overflow` and `server.db_pool_timeout_s` of
    `config` (unset: the installed one)."""
    cfg = config if config is not None else tunables.get()
    # The URL has no password; asyncpg gets it from connect_args only.
    url = URL.create(DRIVER, username=params.user, host=params.host, port=params.port, database=params.database)
    return create_async_engine(
        url,
        connect_args={
            "password": params.password,
            "timeout": cfg.db_connect_timeout_s,
            "server_settings": {"application_name": APPLICATION_NAME},
        },
        pool_size=cfg.db_pool_size,
        max_overflow=cfg.db_max_overflow,
        pool_timeout=cfg.db_pool_timeout_s,
        pool_pre_ping=True,
        # Statement parameters can hold task bodies. They stay out of SQLAlchemy error text.
        hide_parameters=True,
    )


def make_engine(config: Config) -> AsyncEngine:
    """Build the engine from `A2A_DB_URL` and `A2A_DB_PASSWORD_FILE`. Raises `DbConfigError`."""
    return make_engine_from_params(params_from_config(config), config)
