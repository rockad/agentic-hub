"""`config.json`: the schema, the loader, the validator and the effective-value resolver.

The schema is `config_schema.json` next to this file. It is the single source for the server loader
(`coordination.config`), the `a2a-coord config` commands, the doctor (through `jq`), the hook scripts
(through `jq`) and `docs/specs/config.md`. Nothing here opens a socket, reads a key or reads the
environment except the variables the schema names as `env-override` and the bootstrap path variable.

Rules (docs/specs/config.md):

- One JSON file with the sections `server`, `client` and `harnesses.<harness>`. No secret in it.
- A key that is not in the schema is an error (a typo must not pass), a value of the wrong type or
  outside its bounds is an error that names the key. Nothing is clamped or defaulted silently.
- Precedence per key: environment (only a key marked `env-override`) > `harnesses.<harness>` >
  the `client` or `server` section > the schema default.
"""

from __future__ import annotations

import ipaddress
import json
import os
import re
import tempfile
from collections.abc import Mapping
from dataclasses import dataclass
from importlib import resources
from pathlib import Path
from typing import Any

SECTIONS = ("server", "client", "harnesses")
CARD_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,31}@[a-z0-9][a-z0-9-]{0,31}$")
URL_RE = re.compile(r"^https?://[A-Za-z0-9._~:/@%\[\]-]+$")
FILE_MODE = 0o600
#: The file is read through this limit; a config file is a few KiB.
MAX_FILE_BYTES = 262144


class ConfigError(ValueError):
    """A setting cannot be used. The message is one line and names the variable or the key."""


class ConfigFileError(ConfigError):
    """The config file is missing, unreadable or invalid. The message is one line and names the file."""


@dataclass(frozen=True)
class Key:
    key: str  # "server.max_pages", "client.listen_round_s", "harness.card"
    type: str  # int | number | bool | str | enum | list
    default: Any
    cls: str  # "file-only" | "env-override"
    security: bool
    restart: str  # "server" | "hook" | "none"
    doc: str
    old: str
    env: str | None = None
    min: float | None = None
    max: float | None = None
    enum: tuple[str, ...] = ()
    nullable: bool = False
    fmt: str | None = None
    harnesses: tuple[str, ...] = ()  # only for `harness.*` keys: the harnesses that have it
    reserved: str | None = None  # work stream that will read the key; None: read today

    @property
    def section(self) -> str:
        return self.key.split(".", 1)[0]

    @property
    def name(self) -> str:
        return self.key.split(".", 1)[1]

    @property
    def harness_overridable(self) -> bool:
        """A `client.*` key (except the CLI ones) can be set per harness; a `harness.*` key lives only there."""
        return self.section == "client" and self.restart != "none"

    def bounds_text(self) -> str:
        if self.type == "enum":
            return "|".join(self.enum)
        if self.type in ("int", "number") and self.min is not None and self.max is not None:
            return f"{_num_text(self.min)}..{_num_text(self.max)}"
        if self.type == "bool":
            return "true|false"
        if self.type == "list":
            return "list of strings" + (" (CIDR)" if self.fmt == "cidr" else "")
        return self.fmt or "text"


def _num_text(value: float) -> str:
    return str(int(value)) if float(value).is_integer() else str(value)


class Schema:
    def __init__(self, raw: Mapping[str, Any]) -> None:
        self.raw = raw
        self.harnesses: tuple[str, ...] = tuple(raw["harnesses"])
        self.keys: dict[str, Key] = {}
        for entry in raw["keys"]:
            key = Key(
                key=entry["key"],
                type=entry["type"],
                default=entry["default"],
                cls=entry["class"],
                security=bool(entry["security"]),
                restart=entry["restart"],
                doc=entry["doc"],
                old=entry["old"],
                env=entry.get("env"),
                min=entry.get("min"),
                max=entry.get("max"),
                enum=tuple(entry.get("enum", ())),
                nullable=bool(entry.get("nullable", False)),
                fmt=entry.get("format"),
                harnesses=tuple(entry.get("harnesses", ())),
                reserved=entry.get("reserved"),
            )
            self.keys[key.key] = key
        self.constraints: list[Mapping[str, str]] = list(raw.get("constraints", []))

    def get(self, key: str) -> Key | None:
        return self.keys.get(key)

    def server_keys(self) -> list[Key]:
        return [k for k in self.keys.values() if k.section == "server"]


_SCHEMA: Schema | None = None


def schema() -> Schema:
    global _SCHEMA
    if _SCHEMA is None:
        text = resources.files("coordination").joinpath("config_schema.json").read_text(encoding="utf-8")
        _SCHEMA = Schema(json.loads(text))
    return _SCHEMA


# -- where the file is --------------------------------------------------------------------------


def default_path(environ: Mapping[str, str]) -> Path:
    """`A2A_CONFIG_FILE`, else `<XDG_CONFIG_HOME or ~/.config>/a2a-coord/config/config.json`. This is the
    host path of the file the compose file mounts (read-only) at /config/config.json."""
    explicit = environ.get("A2A_CONFIG_FILE")
    if explicit:
        return Path(explicit).expanduser()
    base = environ.get("XDG_CONFIG_HOME") or os.path.join(environ.get("HOME") or str(Path.home()), ".config")
    return Path(base) / "a2a-coord" / "config" / "config.json"


# -- value checks -------------------------------------------------------------------------------


def check_value(key: Key, value: Any) -> str | None:
    """None when `value` is valid for `key`, else a one-line reason (without the key name)."""
    if value is None:
        return None if key.nullable else "null is not allowed"
    if key.type == "bool":
        return None if isinstance(value, bool) else f"expected true or false, got {_show(value)}"
    if key.type in ("int", "number"):
        if isinstance(value, bool) or not isinstance(value, int | float):
            return f"expected a number, got {_show(value)}"
        if key.type == "int" and not float(value).is_integer():
            return f"expected a whole number, got {_show(value)}"
        if isinstance(value, float) and (value != value or value in (float("inf"), float("-inf"))):
            return f"expected a finite number, got {_show(value)}"
        if key.min is not None and value < key.min or key.max is not None and value > key.max:
            return f"{_show(value)} is outside {key.bounds_text()}"
        return None
    if key.type == "enum":
        return None if isinstance(value, str) and value in key.enum else f"expected one of {', '.join(key.enum)}, got {_show(value)}"
    if key.type == "list":
        if not isinstance(value, list) or not all(isinstance(v, str) and v.strip() for v in value):
            return "expected a list of non-empty strings"
        if key.fmt == "cidr":
            for item in value:
                try:
                    ipaddress.ip_network(item, strict=False)
                except ValueError:
                    return f"expected IP addresses or CIDR ranges, got {_show(item)}"
        return None
    if not isinstance(value, str):
        return f"expected text, got {_show(value)}"
    if key.fmt == "url" and not URL_RE.match(value):
        return f"expected a plain http(s) URL, got {_show(value)}"
    if key.fmt == "card" and not CARD_RE.match(value):
        return f"expected a card like claude-code@host, got {_show(value)}"
    if any(ord(ch) < 32 or ord(ch) == 127 for ch in value) or len(value.encode()) > 512:
        return "text has a control character or is longer than 512 bytes"
    return None


def _show(value: Any) -> str:
    text = json.dumps(value) if not isinstance(value, str) else repr(value)
    return text if len(text) <= 60 else text[:57] + "..."


def parse_text(key: Key, text: str) -> Any:
    """Turn text (a CLI argument or an environment value) into the key's type. Raises ConfigFileError
    with a one-line reason; the value is checked afterwards by `check_value`."""
    if key.type == "bool":
        if text in ("true", "1"):
            return True
        if text in ("false", "0"):
            return False
        raise ConfigFileError(f"{key.key}: expected true or false, got {_show(text)}")
    if key.type in ("int", "number"):
        try:
            number = float(text)
        except ValueError:
            raise ConfigFileError(f"{key.key}: expected a number, got {_show(text)}") from None
        if key.type == "int":
            if not number.is_integer() or not re.fullmatch(r"-?[0-9]+", text.strip()):
                raise ConfigFileError(f"{key.key}: expected a whole number, got {_show(text)}")
            return int(text)
        return int(number) if re.fullmatch(r"-?[0-9]+", text.strip()) else number
    if key.type == "list":
        stripped = text.strip()
        if stripped.startswith("["):
            try:
                value = json.loads(stripped)
            except ValueError:
                raise ConfigFileError(f"{key.key}: expected a JSON list or comma-separated text") from None
            return value
        return [part.strip() for part in text.split(",") if part.strip()]
    if key.nullable and text == "null":
        return None
    if key.type == "enum" and text.strip().lower() in key.enum:
        return text.strip().lower()
    return text


# -- validate a whole document ------------------------------------------------------------------


def validate(data: Any, sch: Schema | None = None) -> list[str]:
    """Every problem of a parsed document, one line each (empty list: valid)."""
    sch = sch or schema()
    problems: list[str] = []
    if not isinstance(data, dict):
        return ["the top level must be a JSON object"]
    for section in data:
        if section not in SECTIONS:
            problems.append(f"unknown section {section!r} (allowed: {', '.join(SECTIONS)})")
    for section in ("server", "client"):
        body = data.get(section, {})
        if not isinstance(body, dict):
            problems.append(f"{section}: must be an object")
            continue
        for name, value in body.items():
            key = sch.get(f"{section}.{name}")
            if key is None:
                problems.append(f"{section}.{name}: unknown key")
                continue
            reason = check_value(key, value)
            if reason:
                problems.append(f"{key.key}: {reason}")
    harnesses = data.get("harnesses", {})
    if not isinstance(harnesses, dict):
        problems.append("harnesses: must be an object")
        harnesses = {}
    for harness, body in harnesses.items():
        if harness not in sch.harnesses:
            problems.append(f"harnesses.{harness}: unknown harness (allowed: {', '.join(sch.harnesses)})")
            continue
        if not isinstance(body, dict):
            problems.append(f"harnesses.{harness}: must be an object")
            continue
        for name, value in body.items():
            key = sch.get(f"harness.{name}")
            if key is not None:
                if harness not in key.harnesses:
                    problems.append(f"harnesses.{harness}.{name}: not a key of this harness")
                    continue
            else:
                key = sch.get(f"client.{name}")
                if key is None or not key.harness_overridable:
                    problems.append(f"harnesses.{harness}.{name}: unknown key")
                    continue
            reason = check_value(key, value)
            if reason:
                problems.append(f"harnesses.{harness}.{name}: {reason}")
    if not problems:
        problems.extend(_constraint_problems(data, sch))
    return problems


def _constraint_problems(data: Mapping[str, Any], sch: Schema) -> list[str]:
    out: list[str] = []
    for rule in sch.constraints:
        if rule.get("rule") != "le":
            continue
        ka, kb = sch.keys[rule["a"]], sch.keys[rule["b"]]
        if ka.section == "harness" or kb.section == "harness":
            # A pair of per-harness keys is compared inside each harness that has both.
            for harness in sch.harnesses:
                if harness in ka.harnesses and harness in kb.harnesses:
                    va, vb = _harness_value(data, ka, harness), _harness_value(data, kb, harness)
                    if va is not None and vb is not None and va > vb:
                        out.append(f"harnesses.{harness}: {rule['message']}")
            continue
        va = _section_value(data, ka)
        vb = _section_value(data, kb)
        if va is not None and vb is not None and va > vb:
            out.append(rule["message"])
    return out


def _harness_value(data: Mapping[str, Any], key: Key, harness: str) -> Any:
    harnesses = data.get("harnesses", {})
    body = harnesses.get(harness, {}) if isinstance(harnesses, dict) else {}
    return body.get(key.name, key.default) if isinstance(body, dict) else key.default


def _section_value(data: Mapping[str, Any], key: Key) -> Any:
    body = data.get(key.section, {})
    return body.get(key.name, key.default) if isinstance(body, dict) else key.default


# -- reading and writing the file ---------------------------------------------------------------


def trust_problem(mode: int, uid: int, euid: int) -> str | None:
    """Why a config file cannot be trusted, or None. This is the SERVER's rule, which is looser than the
    hooks' (bin/a2a-lib.sh): the hooks need the file owned by the user who runs them, the server accepts the
    running user or root. Both refuse a group or other write bit.

    - Group or other write bit (`mode & 0o022`): another account could change `allow_writes`, `exposure_stage`,
      `allowed_hosts` or `client.server_url`, so it is refused whatever the owner is.
    - Owner: the file is bind-mounted into the container, where ownership is the numeric uid of the host
      file. Compose runs the server as `${A2A_UID}:${A2A_GID}`, which is the host user's id (rootful), or 0
      under rootless Docker, where the host user is container root; in both cases `uid == euid`. A file owned
      by root is trusted too (root can change anything anyway). A file owned by any other account is not.
    """
    if mode & 0o022:
        return f"is writable by group or others (mode {mode & 0o777:03o}); fix: chmod 600 on the host"
    if uid not in (euid, 0):
        return f"is owned by uid {uid}, not by the account that runs the reader (uid {euid}); fix: chown it, or run the container as its owner (A2A_UID)"
    return None


def read_text(path: Path) -> str:
    try:
        with open(path, "rb") as fh:
            st = os.fstat(fh.fileno())
            problem = trust_problem(st.st_mode, st.st_uid, os.geteuid())
            if problem:
                raise ConfigFileError(f"config file {path} {problem}")
            raw = fh.read(MAX_FILE_BYTES + 1)
    except FileNotFoundError:
        raise ConfigFileError(_missing_message(path)) from None
    except IsADirectoryError:
        raise ConfigFileError(f"config file {path} is a directory: it must be a file; fix: a2a-coord config init") from None
    except OSError as exc:
        raise ConfigFileError(f"config file {path} cannot be read ({exc.strerror or type(exc).__name__}); fix the permissions") from None
    if len(raw) > MAX_FILE_BYTES:
        raise ConfigFileError(f"config file {path} is larger than {MAX_FILE_BYTES} bytes")
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError:
        raise ConfigFileError(f"config file {path} is not UTF-8 text") from None


def _missing_message(path: Path) -> str:
    return f"config file {path} is missing: create it with `a2a-coord config init` (bin/a2a-config init)"


def load_file(path: Path, sch: Schema | None = None) -> dict[str, Any]:
    """The validated document at `path`. Raises ConfigFileError with a one-line message naming the file."""
    sch = sch or schema()
    text = read_text(path)
    try:
        data = json.loads(text)
    except ValueError as exc:
        raise ConfigFileError(f"config file {path} is not valid JSON ({exc}); fix: a2a-coord config validate") from None
    problems = validate(data, sch)
    if problems:
        extra = f" (and {len(problems) - 1} more)" if len(problems) > 1 else ""
        raise ConfigFileError(f"config file {path} is invalid: {problems[0]}{extra}; fix: a2a-coord config validate")
    return data


def render(data: Mapping[str, Any]) -> str:
    return json.dumps(data, indent=2, sort_keys=False) + "\n"


def write_atomic(path: Path, data: Mapping[str, Any]) -> None:
    """Write `data` to `path` through a temporary file in the same directory (fsync, mode 0600, rename), so a
    reader sees the old file or the new one, never a half-written one."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=".config-", suffix=".tmp", dir=path.parent)
    try:
        os.fchmod(fd, FILE_MODE)
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(render(data))
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise
    try:
        dir_fd = os.open(path.parent, os.O_RDONLY)
        try:
            os.fsync(dir_fd)
        finally:
            os.close(dir_fd)
    except OSError:
        pass


def defaults_document(sch: Schema | None = None) -> dict[str, Any]:
    """A valid starting file: the server and client keys at their defaults, each harness with its card and
    key file left at null (derived). `config init` writes this."""
    sch = sch or schema()
    doc: dict[str, Any] = {"server": {}, "client": {}, "harnesses": {h: {} for h in sch.harnesses}}
    for key in sch.keys.values():
        if key.section in ("server", "client"):
            doc[key.section][key.name] = list(key.default) if isinstance(key.default, list) else key.default
    for harness in sch.harnesses:
        for key in sch.keys.values():
            if key.section == "harness" and harness in key.harnesses and key.name in ("card", "key_file"):
                doc["harnesses"][harness][key.name] = key.default
    return doc


# -- effective values ---------------------------------------------------------------------------


@dataclass(frozen=True)
class Effective:
    key: str
    value: Any
    source: str  # env | harness | section | default
    detail: Key


def effective(
    data: Mapping[str, Any],
    environ: Mapping[str, str],
    sch: Schema | None = None,
    harness: str | None = None,
) -> dict[str, Effective]:
    """The effective value, and where it came from, of every key that applies (the `server` and `client`
    keys, plus the `harness.*` keys of `harness` when one is given). An environment variable is read only
    for a key the schema marks `env-override`; an invalid one raises ConfigFileError."""
    sch = sch or schema()
    out: dict[str, Effective] = {}
    for key in sch.keys.values():
        if key.section == "harness":
            if harness is None or harness not in key.harnesses:
                continue
        value, source = key.default, "default"
        section_body = data.get(key.section, {}) if key.section in ("server", "client") else {}
        if isinstance(section_body, dict) and key.name in section_body:
            value, source = section_body[key.name], "section"
        if harness is not None and (key.harness_overridable or key.section == "harness"):
            hbody = data.get("harnesses", {}).get(harness, {})
            if isinstance(hbody, dict) and key.name in hbody:
                value, source = hbody[key.name], "harness"
        if key.cls == "env-override" and key.env:
            raw = environ.get(key.env)
            if raw is not None and raw != "":
                try:
                    parsed = parse_text(key, raw)
                except ConfigFileError as exc:
                    raise ConfigFileError(f"{key.env}: {exc}") from None
                reason = check_value(key, parsed)
                if reason:
                    raise ConfigFileError(f"{key.env}: {reason}")
                value, source = parsed, "env"
        if key.type == "int" and isinstance(value, float):
            value = int(value)  # a whole-number float (16.0) is valid JSON for an int key: the consumers get an int
        out[key.key] = Effective(key.key, value, source, key)
    return out


def ignored_env(environ: Mapping[str, str], sch: Schema | None = None) -> list[tuple[str, str]]:
    """`A2A_*` variables that are set but are not a source: (name, what to do). A bootstrap, per-job,
    env-override or test variable is fine; every other one is ignored by the server and the hooks, and the
    doctor names the config.json key it maps to."""
    sch = sch or schema()
    allowed = {b["env"] for b in sch.raw["bootstrap_env"]} | {p["env"] for p in sch.raw["per_job_env"]}
    allowed |= {k.env for k in sch.keys.values() if k.env}
    old_to_key: dict[str, str] = {}
    for key in sch.keys.values():
        for token in re.findall(r"\bA2A_[A-Z0-9_]+\b", key.old):
            old_to_key.setdefault(token, key.key if key.section != "harness" else f"harnesses.<harness>.{key.name}")
    out: list[tuple[str, str]] = []
    for name in sorted(environ):
        if not name.startswith("A2A_") or name in allowed or name.startswith(("A2A_TEST_", "A2A_TCK_")):
            continue
        if name in old_to_key:
            out.append((name, f"ignored; set {old_to_key[name]} in config.json"))
        elif name == "A2A_LISTEN_BACKGROUND":
            out.append((name, "ignored; a background Claude session now listens without it (it needs a numeric CLAUDE_PID or A2A_OWNER_PID above 1)"))
        elif name == "A2A_SETTINGS_FILE":
            out.append((name, "ignored; the settings file is gone, use config.json"))
        else:
            out.append((name, "ignored; not a source of any setting"))
    return out
