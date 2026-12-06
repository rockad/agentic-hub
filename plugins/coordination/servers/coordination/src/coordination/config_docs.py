"""The inventory tables of docs/specs/config.md, generated from `config_schema.json`.

`a2a-coord config docs` prints them. The spec holds them between marker comments and a test fails when the
text there differs from what this module renders, so the schema and the document cannot drift apart.
"""

from __future__ import annotations

import json
from typing import Any

from coordination.configfile import Key, Schema, schema

MARKERS = ("keys", "bootstrap", "constants")


def _cell(text: Any) -> str:
    return str(text).replace("|", "\\|").replace("\n", " ")


def _default_text(key: Key) -> str:
    if key.default is None:
        return "null"
    return json.dumps(key.default) if not isinstance(key.default, str) else f'"{key.default}"'


def _table(header: list[str], rows: list[list[str]]) -> str:
    out = ["| " + " | ".join(header) + " |", "| " + " | ".join("---" for _ in header) + " |"]
    out.extend("| " + " | ".join(_cell(c) for c in row) + " |" for row in rows)
    return "\n".join(out)


def keys_table(sch: Schema | None = None) -> str:
    sch = sch or schema()
    rows = []
    for key in sch.keys.values():
        where = key.key if key.section != "harness" else "harnesses.<h>." + key.name + " (" + ", ".join(key.harnesses) + ")"
        klass = "env override `" + str(key.env) + "`" if key.cls == "env-override" else "file only"
        rows.append(
            [
                f"`{where}`",
                f"`{_default_text(key)}`",
                key.bounds_text(),
                klass,
                "yes" if key.security else "no",
                {"server": "server restart", "hook": "next hook run", "none": "none"}[key.restart],
                key.old,
                (f"Reserved for {key.reserved}: no code reads it yet. " if key.reserved else "") + key.doc,
            ]
        )
    return _table(["key", "default", "bounds", "class", "security", "takes effect", "old env var or literal", "what it does"], rows)


def bootstrap_table(sch: Schema | None = None) -> str:
    sch = sch or schema()
    rows = [[f"`{b['env']}`", "bootstrap", f"`{b['default']}`", b["purpose"]] for b in sch.raw["bootstrap_env"]]
    rows += [[f"`{p['env']}`", "per job", "unset", p["purpose"]] for p in sch.raw["per_job_env"]]
    rows += [[f"`{k.env}`", "env override", f"key `{k.key}`", "Wins over the file for one run."] for k in sch.keys.values() if k.env]
    rows += [[f"`{name}`", "tests", "unset", "Test seams; never read by a running install."] for name in sch.raw["test_env"]]
    return _table(["variable", "class", "default", "purpose"], rows)


def constants_table(sch: Schema | None = None) -> str:
    sch = sch or schema()
    rows = [[f"`{c['name']}`", c["where"], c["value"], c["reason"]] for c in sch.raw["constants"]]
    return _table(["constant", "where", "value", "why it stays in code"], rows)


def render(sch: Schema | None = None) -> dict[str, str]:
    sch = sch or schema()
    return {"keys": keys_table(sch), "bootstrap": bootstrap_table(sch), "constants": constants_table(sch)}


def marked(name: str, body: str) -> str:
    return f"<!-- config:begin {name} -->\n{body}\n<!-- config:end {name} -->"
