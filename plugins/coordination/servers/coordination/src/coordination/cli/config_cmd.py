"""`a2a-coord config list|get|set|unset|validate|init|docs`: the host commands that edit `config.json`.

These run on the HOST (`bin/a2a-config`), never over the admin socket: the container sees the file
read-only, and nothing the server or an agent tool can call writes it (docs/specs/config.md). The
server reads the file only when it starts, so a change to a `server.*` key needs
`docker compose restart coordination`; `list` marks those keys.

Rules
- `set` and `unset` check the value against the schema (type, bounds, the cross-key constraints) and
  write nothing when it is invalid. The write is atomic (temporary file in the same directory, fsync,
  mode 0600, rename).
- A key the schema flags `security` needs a real terminal, no agent-session variable in the
  environment, and the typed phrase `set <key name>` (or `unset <key name>`) read from `/dev/tty`.
  There is no flag that skips this.
- `init` writes a valid defaults file and never overwrites an existing one.
"""

from __future__ import annotations

import argparse
import copy
import json
from collections.abc import Mapping
from pathlib import Path
from typing import Any, TextIO

from coordination import config_docs, configfile
from coordination.cli.tty import Terminal, TtyRefused, confirm, require_real_terminal
from coordination.configfile import ConfigFileError, Key, Schema

RESTART_HINT = "docker compose restart coordination"


def add_parser(sub: Any) -> None:
    config = sub.add_parser("config", allow_abbrev=False, help="the config.json file (host command; set needs the file to be valid)")
    config.add_argument("--file", help="config.json to use (default: A2A_CONFIG_FILE, else ~/.config/a2a-coord/config/config.json)")
    cs = config.add_subparsers(dest="config_command", required=True)
    lst = cs.add_parser("list", allow_abbrev=False, help="every key: effective value, source, bounds, flags")
    lst.add_argument("--json", action="store_true", help="print as JSON")
    lst.add_argument("--harness", choices=configfile.schema().harnesses, help="resolve one harness (default: both)")
    get = cs.add_parser("get", allow_abbrev=False, help="print the effective value of one key")
    get.add_argument("key", help="server.<name>, client.<name> or harnesses.<harness>.<name>")
    st = cs.add_parser("set", allow_abbrev=False, help="set one key (schema-checked, atomic, mode 0600; security keys need a terminal and a typed phrase)")
    st.add_argument("key")
    st.add_argument("value", help="text; a list is comma-separated or a JSON list; null for a nullable key")
    un = cs.add_parser("unset", allow_abbrev=False, help="remove one key from the file (back to the next level)")
    un.add_argument("key")
    cs.add_parser("validate", allow_abbrev=False, help="check the file against the schema; exit 0 valid, 1 problems")
    cs.add_parser("init", allow_abbrev=False, help="write a valid defaults file (refuses to overwrite)")
    docs = cs.add_parser("docs", allow_abbrev=False, help="print the inventory tables generated from the schema")
    docs.add_argument("table", nargs="?", choices=config_docs.MARKERS)


class _Run:
    def __init__(self, args: argparse.Namespace, environ: Mapping[str, str], terminal: Terminal, out: TextIO, err: TextIO) -> None:
        self.a, self.environ, self.terminal, self.out, self.err = args, environ, terminal, out, err
        self.sch: Schema = configfile.schema()
        self.path = Path(args.file).expanduser() if args.file else configfile.default_path(environ)

    def fail(self, message: str, code: int = 1) -> int:
        print(f"a2a-coord config: {message}", file=self.err)
        return code

    # -- addresses ---------------------------------------------------------------------------

    def resolve(self, address: str) -> tuple[Key, str | None]:
        parts = address.split(".")
        if len(parts) == 2 and parts[0] in ("server", "client"):
            key = self.sch.get(address)
            if key is None:
                raise ConfigFileError(f"{address}: unknown key (a2a-coord config list shows them)")
            return key, None
        if len(parts) == 3 and parts[0] == "harnesses":
            harness, name = parts[1], parts[2]
            if harness not in self.sch.harnesses:
                raise ConfigFileError(f"{address}: unknown harness {harness!r} (allowed: {', '.join(self.sch.harnesses)})")
            key = self.sch.get(f"harness.{name}")
            if key is not None:
                if harness not in key.harnesses:
                    raise ConfigFileError(f"{address}: {name} is not a key of {harness}")
                return key, harness
            key = self.sch.get(f"client.{name}")
            if key is None or not key.harness_overridable:
                raise ConfigFileError(f"{address}: unknown key (a2a-coord config list shows them)")
            return key, harness
        raise ConfigFileError(f"{address}: expected server.<name>, client.<name> or harnesses.<harness>.<name>")

    @staticmethod
    def address(key: Key, harness: str | None) -> str:
        return key.key if harness is None else f"harnesses.{harness}.{key.name}"

    def load(self) -> dict[str, Any]:
        return configfile.load_file(self.path, self.sch)

    # -- commands ----------------------------------------------------------------------------

    def list(self) -> int:
        data = self.load()
        rows: list[dict[str, Any]] = []
        for key, eff in configfile.effective(data, self.environ, self.sch).items():
            if key.split(".")[0] in ("server", "client"):
                rows.append(self._row(eff, None))
        harnesses = [self.a.harness] if self.a.harness else list(self.sch.harnesses)
        for harness in harnesses:
            body = data.get("harnesses", {}).get(harness, {})
            for key, eff in configfile.effective(data, self.environ, self.sch, harness).items():
                if key.startswith("harness.") or (key.startswith("client.") and eff.detail.harness_overridable and eff.detail.name in body):
                    rows.append(self._row(eff, harness))
        if self.a.json:
            print(json.dumps(rows, indent=2), file=self.out)
            return 0
        width = max(len(r["key"]) for r in rows)
        vwidth = min(max(len(json.dumps(r["value"])) for r in rows), 40)
        print(f"{'KEY'.ljust(width)}  {'VALUE'.ljust(vwidth)}  {'SOURCE':7}  {'BOUNDS':22}  FLAGS", file=self.out)
        for r in rows:
            flags = []
            if r["security"]:
                flags.append("security")
            if r["restart"] == "server":
                flags.append("restart needed")
            if r["reserved"]:
                flags.append(f"reserved for {r['reserved']}")
            print(
                f"{r['key'].ljust(width)}  {json.dumps(r['value'])[:vwidth].ljust(vwidth)}  {r['source']:7}  {r['bounds'][:22]:22}  {', '.join(flags)}",
                file=self.out,
            )
        print(f"\nfile: {self.path}\nrestart needed: changes to those keys apply after `{RESTART_HINT}`; hook keys apply at the next hook run.", file=self.out)
        return 0

    def _row(self, eff: configfile.Effective, harness: str | None) -> dict[str, Any]:
        return {
            "key": self.address(eff.detail, harness),
            "value": eff.value,
            "source": eff.source,
            "bounds": eff.detail.bounds_text(),
            "default": eff.detail.default,
            "security": eff.detail.security,
            "restart": eff.detail.restart,
            "reserved": eff.detail.reserved,
            "doc": eff.detail.doc,
        }

    def get(self) -> int:
        data = self.load()
        key, harness = self.resolve(self.a.key)
        eff = configfile.effective(data, self.environ, self.sch, harness)[key.key]
        value = eff.value
        print(value if isinstance(value, str) else json.dumps(value), file=self.out)
        return 0

    def _gate(self, key: Key, harness: str | None, verb: str, current: Any, new: Any) -> int | None:
        """The terminal rule and the typed phrase of a `security` key. None: go on."""
        if not key.security:
            return None
        require_real_terminal(self.terminal, self.environ, f"config {verb}")
        phrase = f"{verb} {key.name}"
        print(f"{self.address(key, harness)} is a security setting: {json.dumps(current)} -> {json.dumps(new)}", file=self.out)
        if not confirm(self.terminal, f"Type '{phrase}' to {verb} it: ", phrase):
            return self.fail("the phrase did not match; nothing was written")
        return None

    def set(self) -> int:
        data = self.load()
        key, harness = self.resolve(self.a.key)
        value = configfile.parse_text(key, self.a.value)
        reason = configfile.check_value(key, value)
        if reason:
            return self.fail(f"{self.address(key, harness)}: {reason}; nothing was written")
        new = copy.deepcopy(data)
        body = self._body(new, key, harness, create=True)
        body[key.name] = value
        problems = configfile.validate(new, self.sch)
        if problems:
            return self.fail(f"{problems[0]}; nothing was written")
        current = configfile.effective(data, {}, self.sch, harness)[key.key].value
        refused = self._gate(key, harness, "set", current, value)
        if refused is not None:
            return refused
        configfile.write_atomic(self.path, new)
        print(f"{self.address(key, harness)} = {json.dumps(value)}", file=self.out)
        self._after(key)
        return 0

    def unset(self) -> int:
        data = self.load()
        key, harness = self.resolve(self.a.key)
        new = copy.deepcopy(data)
        body = self._body(new, key, harness, create=False)
        if body is None or key.name not in body:
            return self.fail(f"{self.address(key, harness)} is not in the file; nothing to remove")
        del body[key.name]
        problems = configfile.validate(new, self.sch)
        if problems:
            return self.fail(f"{problems[0]}; nothing was written")
        current = configfile.effective(data, {}, self.sch, harness)[key.key].value
        after = configfile.effective(new, {}, self.sch, harness)[key.key].value
        refused = self._gate(key, harness, "unset", current, after)
        if refused is not None:
            return refused
        configfile.write_atomic(self.path, new)
        print(f"{self.address(key, harness)} removed; now {json.dumps(after)}", file=self.out)
        self._after(key)
        return 0

    @staticmethod
    def _body(doc: dict[str, Any], key: Key, harness: str | None, *, create: bool) -> dict[str, Any] | None:
        if harness is None:
            section = doc.setdefault(key.section, {}) if create else doc.get(key.section)
            return section
        harnesses = doc.setdefault("harnesses", {}) if create else doc.get("harnesses", {})
        return harnesses.setdefault(harness, {}) if create else harnesses.get(harness)

    def _after(self, key: Key) -> None:
        if key.restart == "server":
            print(f"restart needed: {RESTART_HINT}", file=self.out)

    def validate(self) -> int:
        try:
            text = configfile.read_text(self.path)
            data = json.loads(text)
        except ConfigFileError as exc:
            return self.fail(str(exc))
        except ValueError as exc:
            return self.fail(f"config file {self.path} is not valid JSON ({exc})")
        problems = configfile.validate(data, self.sch)
        if problems:
            for problem in problems:
                print(f"INVALID {problem}", file=self.out)
            return 1
        print(f"config file {self.path} is valid", file=self.out)
        return 0

    def init(self) -> int:
        if self.path.exists() or self.path.is_symlink():
            return self.fail(f"{self.path} already exists; init never overwrites a file (edit it, or use `config set`)")
        self.path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        configfile.write_atomic(self.path, configfile.defaults_document(self.sch))
        print(f"wrote {self.path} (mode 0600, all defaults); check it with: a2a-coord config validate", file=self.out)
        return 0

    def docs(self) -> int:
        tables = config_docs.render(self.sch)
        names = [self.a.table] if self.a.table else list(config_docs.MARKERS)
        for name in names:
            print(config_docs.marked(name, tables[name]), file=self.out)
        return 0


def run(args: argparse.Namespace, environ: Mapping[str, str], terminal: Terminal, out: TextIO, err: TextIO) -> int:
    runner = _Run(args, environ, terminal, out, err)
    try:
        return getattr(runner, args.config_command)()
    except ConfigFileError as exc:
        return runner.fail(str(exc))
    except TtyRefused as exc:
        return runner.fail(str(exc))
