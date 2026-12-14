"""WS-C drift guard: the keys of the schema and the branches of `a2a_load_config` in `bin/a2a-lib.sh`.

`a2a_load_config` assigns one `A2A_C_<NAME>` variable per key the hooks read, by one explicit `case` branch per
name (no `eval`, no indirect expansion). A name with no branch is DROPPED without a message, so a key added to
`src/coordination/config_schema.json` and forgotten in the library would be accepted by the validator and never
reach a hook. These tests parse the library text and fail on any drift, in both directions:

- every `client.*` and `harness.*` key of the schema that is not reserved has a branch;
- every branch is a key of the schema (a stale branch is a dead name);
- a reserved key (if any exist in the schema) has none, and is not emitted by the jq program;
- the names the jq program really emits (for both harnesses, with the defaults only) are exactly the branches;
- the constant line in the library is the one the tests and the doctor spec name.

Naming rule (docs/specs/config.md): `client.<key>` is `A2A_C_<KEY>`; a `harness.<key>` is `A2A_C_<KEY>`, except
that a harness key which has the same name as a `client` key is `A2A_C_H_<KEY>` so both stay reachable.
"""

from __future__ import annotations

import json
import re
import shutil
import subprocess

import pytest
from conftest import PLUGIN_DIR
from hook_config import CONSTANT_LINE, needs_plugin_tree, write_raw

pytestmark = [pytest.mark.hooks, needs_plugin_tree]

BIN = PLUGIN_DIR / "bin"
LIB = BIN / "a2a-lib.sh"
SCHEMA = PLUGIN_DIR / "servers" / "coordination" / "src" / "coordination" / "config_schema.json"

BRANCH = re.compile(r"^\s+([A-Z0-9_]+)\) (A2A_C_[A-Z0-9_]+)=\$a2a_cfg_val ;;\s*$")


def lib_text() -> str:
    assert LIB.is_file(), f"{LIB} is missing"
    return LIB.read_text()


def load_config_body(text: str | None = None) -> str:
    """The text of `a2a_load_config()`, from its definition to the end of the function."""
    text = lib_text() if text is None else text
    start = text.index("\na2a_load_config() {\n")
    end = text.index("\n}\n", start)
    return text[start:end]


def branches(text: str | None = None) -> dict[str, str]:
    """name -> variable of every `NAME) A2A_C_NAME=$a2a_cfg_val ;;` branch of the case in `a2a_load_config`."""
    found: dict[str, str] = {}
    for line in load_config_body(text).splitlines():
        m = BRANCH.match(line)
        if m:
            assert m.group(1) not in found, f"{m.group(1)} has two branches"
            found[m.group(1)] = m.group(2)
    return found


def schema_keys() -> list[dict]:
    return json.loads(SCHEMA.read_text())["keys"]


def schema_names(*, reserved: bool, keys: list[dict] | None = None) -> set[str]:
    """The `A2A_C_` names (without the prefix) of the client.* and harness.* keys of the schema."""
    keys = schema_keys() if keys is None else keys
    client = {k["key"].split(".", 1)[1] for k in keys if k["key"].startswith("client.")}
    names: set[str] = set()
    for k in keys:
        section, _, name = k["key"].partition(".")
        if section not in ("client", "harness") or bool(k.get("reserved")) != reserved:
            continue
        shell = name.upper()
        names.add(f"H_{shell}" if section == "harness" and name in client else shell)
    return names


def test_the_library_and_the_schema_are_where_the_tests_expect_them():
    assert LIB.is_file() and SCHEMA.is_file()
    assert len(branches()) >= 20, "the case of a2a_load_config was not found: the parser needs updating"


def test_every_non_reserved_schema_key_has_a_branch():
    missing = sorted(schema_names(reserved=False) - set(branches()))
    assert not missing, f"keys of the schema with no branch in a2a_load_config (they are dropped silently): {missing}"


def test_every_branch_is_a_non_reserved_schema_key():
    stale = sorted(set(branches()) - schema_names(reserved=False))
    assert not stale, f"branches of a2a_load_config that are no client.* or harness.* key (or are reserved): {stale}"


def test_every_branch_assigns_the_variable_of_its_own_name():
    wrong = {name: var for name, var in branches().items() if var != f"A2A_C_{name}"}
    assert not wrong, wrong


def test_a_reserved_key_has_no_branch():
    reserved = schema_names(reserved=True)
    assert not reserved & set(branches()), sorted(reserved & set(branches()))


def test_the_schema_counts_match_the_branches():
    keys = schema_keys()
    client = [k for k in keys if k["key"].startswith("client.") and not k.get("reserved")]
    harness = [k for k in keys if k["key"].startswith("harness.") and not k.get("reserved")]
    assert len(branches()) == len(client) + len(harness)


@pytest.mark.parametrize("harness", ["claude-code", "antigravity"])
def test_the_jq_program_emits_only_names_that_have_a_branch(tmp_path, harness):
    if shutil.which("jq") is None:
        pytest.fail("jq is not installed: the drift guard needs it")
    cfg = write_raw(tmp_path / "c.json", "{}\n")
    out = subprocess.run(
        ["sh", "-c", f'. "{LIB}"; a2a_jq_config load {harness} "{cfg}" "{SCHEMA}"'],
        capture_output=True, text=True, check=True,
    ).stdout
    emitted = {line.split("\t", 1)[0] for line in out.splitlines()}
    assert emitted, "the jq program emitted nothing for an empty document"
    assert emitted <= set(branches()), sorted(emitted - set(branches()))


def test_both_harnesses_together_emit_every_branch(tmp_path):
    """No branch is dead: each name is emitted for at least one harness."""
    cfg = write_raw(tmp_path / "c.json", "{}\n")
    emitted: set[str] = set()
    for harness in ("claude-code", "antigravity"):
        out = subprocess.run(
            ["sh", "-c", f'. "{LIB}"; a2a_jq_config load {harness} "{cfg}" "{SCHEMA}"'],
            capture_output=True, text=True, check=True,
        ).stdout
        emitted |= {line.split("\t", 1)[0] for line in out.splitlines()}
    assert emitted == set(branches())


def test_the_branches_are_sorted_into_no_eval_no_indirection():
    body = load_config_body()
    assert "eval " not in body and "${!" not in body, "a2a_load_config must assign by explicit branches only"


def test_the_hook_line_of_the_library_is_the_constant_line():
    m = re.search(r"^A2A_CFG_HOOK_LINE='([^']*)'$", lib_text(), re.MULTILINE)
    assert m and m.group(1) == CONSTANT_LINE


# ---- the guard itself: a drifted copy of the library text is noticed ------------------------------


def test_the_guard_notices_a_branch_that_was_deleted():
    mutated = lib_text().replace("      LISTEN_POLL_S) A2A_C_LISTEN_POLL_S=$a2a_cfg_val ;;\n", "")
    assert mutated != lib_text()
    assert "LISTEN_POLL_S" in schema_names(reserved=False) - set(branches(mutated))


def test_the_guard_notices_a_branch_that_has_no_key():
    mutated = lib_text().replace(
        "      LISTEN_POLL_S) A2A_C_LISTEN_POLL_S=$a2a_cfg_val ;;\n",
        "      LISTEN_POLL_S) A2A_C_LISTEN_POLL_S=$a2a_cfg_val ;;\n      NO_SUCH_KEY) A2A_C_NO_SUCH_KEY=$a2a_cfg_val ;;\n",
    )
    assert set(branches(mutated)) - schema_names(reserved=False) == {"NO_SUCH_KEY"}


def test_the_guard_notices_a_branch_for_a_reserved_key():
    synthetic_keys = [*schema_keys(), {"key": "client.future_reserved", "reserved": "future"}]
    mutated = lib_text().replace(
        "      LISTEN_POLL_S) A2A_C_LISTEN_POLL_S=$a2a_cfg_val ;;\n",
        "      LISTEN_POLL_S) A2A_C_LISTEN_POLL_S=$a2a_cfg_val ;;\n      FUTURE_RESERVED) A2A_C_FUTURE_RESERVED=$a2a_cfg_val ;;\n",
    )
    assert schema_names(reserved=True, keys=synthetic_keys) & set(branches(mutated)) == {"FUTURE_RESERVED"}
