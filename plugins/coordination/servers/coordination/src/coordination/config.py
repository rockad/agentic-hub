"""The one configuration module.

Two sources, nothing else (docs/specs/config.md):

- `config.json` (the schema is `config_schema.json`, the loader and validator are in
  `coordination.configfile`): every setting of the server is a key of its `server` section. A missing,
  unreadable or invalid file stops the server at start with a one-line message; there is no default
  that stands in for a missing file.
- A small set of bootstrap environment variables (`BOOTSTRAP_ENV`): where the file is, the address the
  server binds, the database URL and the paths of secret files. These cannot be in `config.json`
  because they say where to find it, or they are secrets or compose plumbing. No other environment
  variable is read: a tunable in the environment is ignored and `a2a-doctor` says so.

Nothing else in the server reads `os.environ`. The files it opens are `config.json` and the secret file
`A2A_KEY_PEPPER_FILE` names (a pepper kept out of the container environment), read once here and never
logged.

Start-up checks (spec 1.6) are not part of this module (they are `coordination.auth.startup`). It
only parses and types, plus the derived fields `public_listener_enabled` and `key_pepper_source`.
"""

from __future__ import annotations

import os
from collections.abc import Mapping
from dataclasses import dataclass, field, fields
from typing import Any

from coordination import configfile
from coordination.configfile import ConfigError

ENVS = ("dev", "live")
STAGES = ("s1", "s2", "s3")
#: `server.log_level` values. Lower-case names that both `logging` and uvicorn accept.
LOG_LEVELS = ("debug", "info", "warning", "error", "critical")

#: The most a secret file may hold. A pepper is a few dozen characters; a bigger file is a mistake.
MAX_SECRET_FILE_BYTES = 65536


def _read_secret_file(name: str, path: str) -> str | None:
    """The content of a secret file as text, minus one trailing newline; None when it is empty. Errors
    name the variable and the path, never the content."""
    try:
        with open(path, "rb") as fh:
            raw = fh.read(MAX_SECRET_FILE_BYTES + 1)
    except OSError as exc:
        raise ConfigError(f"{name}: cannot read {path} ({exc.strerror or type(exc).__name__})") from None
    if len(raw) > MAX_SECRET_FILE_BYTES:
        raise ConfigError(f"{name}: {path} is larger than {MAX_SECRET_FILE_BYTES} bytes")
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError:
        raise ConfigError(f"{name}: {path} is not UTF-8 text") from None
    # one trailing line ending, the way `echo` and an editor leave one; nothing else is trimmed
    text = text.removesuffix("\r\n") if text.endswith("\r\n") else text.removesuffix("\n")
    return text if text.strip() else None


def _int(name: str, raw: str) -> int:
    try:
        return int(raw)
    except ValueError:
        raise ConfigError(f"{name}: expected an integer, got {raw!r}") from None


def _opt_str(raw: str) -> str | None:
    """Empty string means unset (matches Compose `${VAR:-}` fallback)."""
    return raw if raw else None


@dataclass(frozen=True)
class Config:
    """Typed server configuration. Build it with `Config.load` (the real file) or `Config.from_data`."""

    # -- bootstrap environment (BOOTSTRAP_ENV) ----------------------------------------------------
    port: int = 8120  # A2A_PORT, compose host port
    public_port: int = 8121  # A2A_PUBLIC_PORT, compose host port
    listen: str = "0.0.0.0:8120"  # A2A_LISTEN
    db_url: str = "postgresql+asyncpg://coordination@postgres:5432/coordination"
    db_password_file: str = "/run/secrets/a2a_db_password"
    dump_last_ok_file: str = "/dumps/last_ok"
    admin_socket: str = "/run/a2a/admin.sock"
    key_pepper: str | None = field(default=None, repr=False)  # secret: from A2A_KEY_PEPPER_FILE, else A2A_KEY_PEPPER
    key_pepper_file: str | None = None  # A2A_KEY_PEPPER_FILE, a path
    push_enc_key: str | None = field(default=None, repr=False)  # secret
    config_file: str | None = None  # where the settings below were read from (None: built from data)
    # -- config.json, section `server` ------------------------------------------------------------
    env: str = "dev"
    exposure_stage: str = "s1"
    allow_writes: bool = False
    allowed_hosts: tuple[str, ...] = ("127.0.0.1:8120", "localhost:8120")
    allowed_origins: tuple[str, ...] = ()
    trusted_proxy_ips: tuple[str, ...] = ()
    public_url: str = "http://127.0.0.1:8120"
    public_listen: str | None = None  # null follows the stage, "" is off, a value is on
    deploy_host: str = "local"  # a label, never a trust input (D23)
    cards_file: str = "/config/cards.yaml"
    push_enabled: bool = False
    push_allow_hosts: tuple[str, ...] = ()
    status_enabled: bool = False
    enforce_tailnet_identity: bool = False  # null in the file follows the stage, see from_data
    log_level: str = "info"
    wake_round_s: int = 900
    wake_budget_per_h: int = 20
    reoffer_after_s: int = 600
    reoffer_max: int = 5
    submitted_ttl_h: int = 168
    quarantine_ttl_h: int = 72
    working_ttl_h: int = 24
    session_idle_ttl_h: int = 12
    retain_days: int = 30  # terminal tasks are purged after this (spec 1.3)
    max_body_bytes: int = 65536
    max_wait_s: int = 50
    send_block_max_s: int = 60
    max_pages: int = 16
    max_result_bytes: int = 65536
    max_part_bytes: int = 32768
    max_data_bytes: int = 16384
    max_scan_bytes: int = 4194304
    max_scan_parts: int = 1024
    cursor_ttl_s: int = 900
    wait_default_s: int = 30
    max_watched_tasks: int = 20
    max_parts: int = 8
    max_history: int = 200
    max_reason_bytes: int = 1024
    held_per_peer_max: int = 20
    sends_per_window: int = 10
    send_window_s: float = 60
    held_quota_retry_after_s: int = 60
    wake_park_limit: int = 30
    wake_park_window_s: float = 60
    wake_recheck_s: float = 20
    wake_antiloop_streak: int = 3
    wake_antiloop_hold_h: float = 1
    wake_announce_repeat_s: int = 600
    wake_confirm_window_s: int = 120
    wake_shutdown_retry_after_s: int = 5
    stale_dump_after_h: float = 36
    retention_interval_s: float = 3600
    retention_batch: int = 500
    remote_rejected_retain_h: int = 24
    max_mcp_sessions: int = 4096
    max_mcp_sessions_per_key: int = 256
    active_window_min: int = 15
    auth_failure_window_s: float = 60
    admin_read_timeout_s: float = 30
    push_timeout_s: float = 5
    push_max_configs_per_task: int = 3
    db_pool_size: int = 5
    db_max_overflow: int = 10
    db_pool_timeout_s: int = 30
    db_connect_timeout_s: int = 10
    sweep_interval_s: float = 60
    key_rotate_grace_h: int = 24
    key_min_expires_h: int = 1
    # Reserved for the Z36/Z37 work streams (WS1-WS5): schema keys with no reader yet.
    approval_ttl_h: int = 24
    approval_max_active_per_session: int = 10
    approval_view_ttl_s: int = 900
    approval_max_followups: int = 5
    alias_stale_after_s: int = 900
    alias_max_per_card: int = 32
    state_write_limit_per_min: int = 30
    state_working_max_s: int = 3600
    # -- derived, not keys of their own -----------------------------------------------------------
    # Is the public listener on? Unset (null) it follows the stage (not at s1); set to a value, it is on;
    # set to the empty string, it is off.
    public_listener_enabled: bool = False
    # Where `key_pepper` came from: `file`, `env` (deprecated for one release) or `none`.
    key_pepper_source: str = "none"

    @classmethod
    def from_data(cls, data: Mapping[str, Any] | None = None, environ: Mapping[str, str] | None = None) -> Config:
        """Build the configuration from a parsed `config.json` document (`{}` is all defaults) and the
        bootstrap environment. The document is validated first, so a bad value is an error that names its
        key, never a silent default. Only the variables in `BOOTSTRAP_ENV` and the `env-override` keys of
        the schema are looked at in `environ`."""
        data = data or {}
        environ = environ or {}
        sch = configfile.schema()
        problems = configfile.validate(data, sch)
        if problems:
            raise ConfigError(problems[0])
        values: dict[str, Any] = {}
        # bootstrap environment
        for attr, (name, kind) in _BOOTSTRAP.items():
            raw = environ.get(name)
            if raw is None:
                continue
            values[attr] = _int(name, raw) if kind == "int" else (_opt_str(raw) if kind == "opt" else raw)
        port = values.get("port", cls.port)
        if not 1 <= port <= 65535:
            raise ConfigError(f"A2A_PORT: expected a port in 1..65535, got {port}")
        # config.json, section `server`; an env-override key is resolved by `effective`
        eff = configfile.effective(data, environ, sch)
        server = data.get("server", {})
        for key in sch.server_keys():
            value = eff[key.key].value
            if key.type == "list":
                value = tuple(value)
            values[key.name] = value
        if "allowed_hosts" not in server and port != cls.port:
            values["allowed_hosts"] = (f"127.0.0.1:{port}", f"localhost:{port}")
        if "public_url" not in server and port != cls.port:
            values["public_url"] = f"http://127.0.0.1:{port}"
        stage = values["exposure_stage"]
        if values["enforce_tailnet_identity"] is None:
            # Spec 1.5: "0 at s1, 1 at s2 and s3".
            values["enforce_tailnet_identity"] = stage != "s1"
        explicit = values["public_listen"]
        values["public_listener_enabled"] = (stage != "s1") if explicit is None else explicit.strip() != ""
        _resolve_pepper(values)
        return cls(**values)

    @classmethod
    def load(cls, environ: Mapping[str, str]) -> Config:
        """The real thing: read and validate `config.json` (`A2A_CONFIG_FILE`, else the default path), then
        the bootstrap environment. Raises ConfigError with a one-line message when the file is missing or
        invalid."""
        path = configfile.default_path(environ)
        data = configfile.load_file(path)
        config = cls.from_data(data, environ)
        return _replace_config_file(config, str(path))

    @property
    def listen_host_port(self) -> tuple[str, int]:
        """`A2A_LISTEN` split into (host, port)."""
        host, sep, port = self.listen.rpartition(":")
        if not sep or not host:
            raise ConfigError(f"A2A_LISTEN: expected host:port, got {self.listen!r}")
        return host, _int("A2A_LISTEN", port)


def _replace_config_file(config: Config, path: str) -> Config:
    from dataclasses import replace

    return replace(config, config_file=path)


def _resolve_pepper(values: dict[str, Any]) -> None:
    """The pepper comes from the file when there is one, else from the deprecated plain variable. An
    empty or whitespace-only file is "no file pepper" (compose mounts `/dev/null` when no pepper secret is
    set up). Both with a value is an error: a silent winner could hash new keys with the wrong pepper."""
    path = values.get("key_pepper_file")
    plain_raw = values.get("key_pepper")
    plain = plain_raw if plain_raw and plain_raw.strip() else None
    from_file = _read_secret_file("A2A_KEY_PEPPER_FILE", path) if path else None
    if from_file is not None and plain is not None:
        raise ConfigError("A2A_KEY_PEPPER and A2A_KEY_PEPPER_FILE are both set; use A2A_KEY_PEPPER_FILE only")
    if from_file is not None:
        values["key_pepper"], values["key_pepper_source"] = from_file, "file"
    elif plain is not None:
        values["key_pepper"], values["key_pepper_source"] = plain, "env"
    else:
        values["key_pepper"], values["key_pepper_source"] = None, "none"


# attribute -> (environment variable, kind). Secrets (key_pepper, push_enc_key) stay plain strings here and
# are marked repr=False on the dataclass.
_BOOTSTRAP: dict[str, tuple[str, str]] = {
    "port": ("A2A_PORT", "int"),
    "public_port": ("A2A_PUBLIC_PORT", "int"),
    "listen": ("A2A_LISTEN", "str"),
    "db_url": ("A2A_DB_URL", "str"),
    "db_password_file": ("A2A_DB_PASSWORD_FILE", "str"),
    "dump_last_ok_file": ("A2A_DUMP_LAST_OK_FILE", "str"),
    "admin_socket": ("A2A_ADMIN_SOCKET", "str"),
    "key_pepper": ("A2A_KEY_PEPPER", "opt"),
    "key_pepper_file": ("A2A_KEY_PEPPER_FILE", "opt"),
    "push_enc_key": ("A2A_PUSH_ENC_KEY", "str"),
}

#: Every bootstrap environment variable this module reads, in table order.
BOOTSTRAP_ENV: tuple[str, ...] = tuple(name for name, _ in _BOOTSTRAP.values())

#: Fields that are computed and are not variables or keys themselves.
DERIVED = frozenset({"public_listener_enabled", "key_pepper_source", "config_file"})


def _check_fields() -> None:
    sch = configfile.schema()
    names = {f.name for f in fields(Config)}
    expected = set(_BOOTSTRAP) | {k.name for k in sch.server_keys()} | DERIVED
    assert names == expected, f"Config fields and the schema differ: {sorted(names ^ expected)}"


_check_fields()


def load() -> Config:
    """Read the process environment and `config.json`."""
    return Config.load(os.environ)
