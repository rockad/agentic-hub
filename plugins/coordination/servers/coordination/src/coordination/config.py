"""The one configuration module.

Reads exactly the variables listed in docs/specs/server-api.md section 1.5, from
the environment and nowhere else (no `.env`). Nothing else in the server reads
`os.environ`. Defaults are the ones the spec states. The one file it opens is the
secret file `A2A_KEY_PEPPER_FILE` names (S-d: a pepper kept out of the container
environment), read once here and never logged.

Two rows of that table are not read here because they are not server variables:
`COMPOSE_PROFILES` belongs to Docker Compose. `A2A_PORT` and `A2A_PUBLIC_PORT`
are the host side of the compose port mapping (the server itself listens on
`A2A_LISTEN`/`A2A_PUBLIC_LISTEN`), and `A2A_PORT` also sizes the default
loopback `allowed_hosts` and `public_url` when those variables are unset.

Start-up checks (spec 1.6) are not part of this module (they are `coordination.auth.startup`). It
only parses and types, plus the one derived field `public_listener_enabled`.
"""

from __future__ import annotations

import ipaddress
import os
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field, fields
from typing import Any

ENVS = ("dev", "live")
STAGES = ("s1", "s2", "s3")
#: `A2A_LOG_LEVEL` values (S1-OBS). Lower-case names that both `logging` and uvicorn accept.
LOG_LEVELS = ("debug", "info", "warning", "error", "critical")


class ConfigError(ValueError):
    """A variable is present but cannot be parsed. The message names the variable."""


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


def _str(name: str, raw: str) -> str:
    return raw


def _opt_str(name: str, raw: str) -> str | None:
    """Empty string means unset (matches Compose `${VAR:-}` fallback)."""
    return raw if raw else None


def _int(name: str, raw: str) -> int:
    try:
        return int(raw)
    except ValueError:
        raise ConfigError(f"{name}: expected an integer, got {raw!r}") from None


def _flag(name: str, raw: str) -> bool:
    if raw in ("0", "1"):
        return raw == "1"
    raise ConfigError(f"{name}: expected 0 or 1, got {raw!r}")


def _csv(name: str, raw: str) -> tuple[str, ...]:
    return tuple(part.strip() for part in raw.split(",") if part.strip())


def _trusted_proxy_ips(name: str, raw: str) -> tuple[str, ...]:
    entries = _csv(name, raw)
    for entry in entries:
        try:
            ipaddress.ip_network(entry, strict=False)
        except ValueError:
            raise ConfigError(f"{name}: expected IP address or CIDR range, got {entry!r}") from None
    return entries


def _choice(options: tuple[str, ...]) -> Callable[[str, str], str]:
    def parse(name: str, raw: str) -> str:
        if raw in options:
            return raw
        raise ConfigError(f"{name}: expected one of {', '.join(options)}, got {raw!r}")

    return parse


def _log_level(name: str, raw: str) -> str:
    """Case-insensitive, stored lower-case. An unknown level is an error, not a silent `info`."""
    level = raw.strip().lower()
    if level in LOG_LEVELS:
        return level
    raise ConfigError(f"{name}: expected one of {', '.join(LOG_LEVELS)}, got {raw!r}")


@dataclass(frozen=True)
class Config:
    """Typed server configuration. Build it with `Config.from_env`."""

    port: int = 8120  # A2A_PORT, compose host port
    public_port: int = 8121  # A2A_PUBLIC_PORT, compose host port
    listen: str = "0.0.0.0:8120"  # A2A_LISTEN
    public_listen: str = "0.0.0.0:8121"  # A2A_PUBLIC_LISTEN
    db_url: str = "postgresql+asyncpg://coordination@postgres:5432/coordination"
    db_password_file: str = "/run/secrets/a2a_db_password"
    dump_last_ok_file: str = "/dumps/last_ok"
    public_url: str = "http://127.0.0.1:8120"
    deploy_host: str = "local"  # a label, never a trust input (D23)
    env: str = "dev"
    exposure_stage: str = "s1"
    allow_writes: bool = False
    allowed_hosts: tuple[str, ...] = ("127.0.0.1:8120", "localhost:8120")
    allowed_origins: tuple[str, ...] = ()
    trusted_proxy_ips: tuple[str, ...] = ()
    cards_file: str = "/config/cards.yaml"
    key_pepper: str | None = field(default=None, repr=False)  # secret: from A2A_KEY_PEPPER_FILE, else A2A_KEY_PEPPER
    key_pepper_file: str | None = None  # A2A_KEY_PEPPER_FILE, a path (S-d)
    wake_round_s: int = 900
    wake_budget_per_h: int = 20
    reoffer_after_s: int = 600
    reoffer_max: int = 5
    submitted_ttl_h: int = 168
    quarantine_ttl_h: int = 72
    working_ttl_h: int = 24
    session_idle_ttl_h: int = 12
    retain_days: int = 30  # A2A_RETAIN_DAYS: terminal tasks are purged after this (spec 1.3)
    max_body_bytes: int = 65536
    max_wait_s: int = 50
    send_block_max_s: int = 60
    push_enabled: bool = False
    push_allow_hosts: tuple[str, ...] = ()
    push_enc_key: str | None = field(default=None, repr=False)  # secret
    status_enabled: bool = False
    enforce_tailnet_identity: bool = False  # default is stage-dependent, see from_env
    admin_socket: str = "/run/a2a/admin.sock"
    log_level: str = "info"
    # Derived, not a variable of its own (S1-AUTH, [design]): is the public listener on? Spec 1.5:
    # `A2A_PUBLIC_LISTEN` is "started at s2 and s3, not at s1". Unset, it follows the stage; set to
    # a value, it is on; set to the empty string, it is off. See `from_env`.
    public_listener_enabled: bool = False
    # Derived (S-d): where `key_pepper` came from, `file`, `env` (deprecated for one release) or `none`.
    key_pepper_source: str = "none"

    @classmethod
    def from_env(cls, environ: Mapping[str, str]) -> Config:
        """Parse `environ`. Only the variables in `ENV_VARS` are looked at."""
        values: dict[str, Any] = {}
        for attr, (name, parse) in _SPEC.items():
            raw = environ.get(name)
            if raw is not None:
                values[attr] = parse(name, raw)
        port = values.get("port", cls.port)
        if not 1 <= port <= 65535:
            raise ConfigError(f"A2A_PORT: expected a port in 1..65535, got {port}")
        if "allowed_hosts" not in values and port != cls.port:
            values["allowed_hosts"] = (f"127.0.0.1:{port}", f"localhost:{port}")
        if "public_url" not in values and port != cls.port:
            values["public_url"] = f"http://127.0.0.1:{port}"
        if "enforce_tailnet_identity" not in values:
            # Spec 1.5: "0 at s1, 1 at s2 and s3".
            stage = values.get("exposure_stage", cls.exposure_stage)
            values["enforce_tailnet_identity"] = stage != "s1"
        stage = values.get("exposure_stage", cls.exposure_stage)
        explicit = environ.get("A2A_PUBLIC_LISTEN")
        values["public_listener_enabled"] = (stage != "s1") if explicit is None else explicit.strip() != ""
        _resolve_pepper(values)
        return cls(**values)

    @property
    def listen_host_port(self) -> tuple[str, int]:
        """`A2A_LISTEN` split into (host, port)."""
        host, sep, port = self.listen.rpartition(":")
        if not sep or not host:
            raise ConfigError(f"A2A_LISTEN: expected host:port, got {self.listen!r}")
        return host, _int("A2A_LISTEN", port)


def _resolve_pepper(values: dict[str, Any]) -> None:
    """S-d: the pepper comes from the file when there is one, else from the deprecated plain variable. An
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


# attribute -> (environment variable, parser). Secrets (key_pepper, push_enc_key)
# stay plain strings here and are marked repr=False on the dataclass.
_SPEC: dict[str, tuple[str, Callable[[str, str], Any]]] = {
    "port": ("A2A_PORT", _int),
    "public_port": ("A2A_PUBLIC_PORT", _int),
    "listen": ("A2A_LISTEN", _str),
    "public_listen": ("A2A_PUBLIC_LISTEN", _str),
    "db_url": ("A2A_DB_URL", _str),
    "db_password_file": ("A2A_DB_PASSWORD_FILE", _str),
    "dump_last_ok_file": ("A2A_DUMP_LAST_OK_FILE", _str),
    "public_url": ("A2A_PUBLIC_URL", _str),
    "deploy_host": ("A2A_DEPLOY_HOST", _str),
    "env": ("A2A_ENV", _choice(ENVS)),
    "exposure_stage": ("A2A_EXPOSURE_STAGE", _choice(STAGES)),
    "allow_writes": ("A2A_ALLOW_WRITES", _flag),
    "allowed_hosts": ("A2A_ALLOWED_HOSTS", _csv),
    "allowed_origins": ("A2A_ALLOWED_ORIGINS", _csv),
    "trusted_proxy_ips": ("A2A_TRUSTED_PROXY_IPS", _trusted_proxy_ips),
    "cards_file": ("A2A_CARDS_FILE", _str),
    "key_pepper": ("A2A_KEY_PEPPER", _opt_str),
    "key_pepper_file": ("A2A_KEY_PEPPER_FILE", _opt_str),
    "wake_round_s": ("A2A_WAKE_ROUND_S", _int),
    "wake_budget_per_h": ("A2A_WAKE_BUDGET_PER_H", _int),
    "reoffer_after_s": ("A2A_REOFFER_AFTER_S", _int),
    "reoffer_max": ("A2A_REOFFER_MAX", _int),
    "submitted_ttl_h": ("A2A_SUBMITTED_TTL_H", _int),
    "quarantine_ttl_h": ("A2A_QUARANTINE_TTL_H", _int),
    "working_ttl_h": ("A2A_WORKING_TTL_H", _int),
    "session_idle_ttl_h": ("A2A_SESSION_IDLE_TTL_H", _int),
    "retain_days": ("A2A_RETAIN_DAYS", _int),
    "max_body_bytes": ("A2A_MAX_BODY_BYTES", _int),
    "max_wait_s": ("A2A_MAX_WAIT_S", _int),
    "send_block_max_s": ("A2A_SEND_BLOCK_MAX_S", _int),
    "push_enabled": ("A2A_PUSH_ENABLED", _flag),
    "push_allow_hosts": ("A2A_PUSH_ALLOW_HOSTS", _csv),
    "push_enc_key": ("A2A_PUSH_ENC_KEY", _str),
    "status_enabled": ("A2A_STATUS_ENABLED", _flag),
    "enforce_tailnet_identity": ("A2A_ENFORCE_TAILNET_IDENTITY", _flag),
    "admin_socket": ("A2A_ADMIN_SOCKET", _str),
    "log_level": ("A2A_LOG_LEVEL", _log_level),
}

#: Every environment variable this module reads, in table order.
ENV_VARS: tuple[str, ...] = tuple(name for name, _ in _SPEC.values())

#: Fields that are computed from variables in `_SPEC` and are not variables themselves.
DERIVED = frozenset({"public_listener_enabled", "key_pepper_source"})

assert set(_SPEC) | DERIVED == {f.name for f in fields(Config)}, "Config fields and _SPEC differ"


def load() -> Config:
    """Read the process environment."""
    return Config.from_env(os.environ)
