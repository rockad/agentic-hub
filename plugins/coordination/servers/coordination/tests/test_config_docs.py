"""WS-C: docs/specs/config.md holds the inventory tables generated from the schema; it must agree with them."""

from __future__ import annotations

import re

import pytest
from conftest import PLUGIN_DIR
from hook_config import needs_plugin_tree

from coordination import config_docs
from coordination import configfile as cf

SPEC = PLUGIN_DIR / "docs" / "specs" / "config.md"
pytestmark = [pytest.mark.hooks, needs_plugin_tree]


def block(text: str, name: str) -> str:
    m = re.search(rf"<!-- config:begin {name} -->\n(.*?)\n?<!-- config:end {name} -->", text, re.S)
    assert m, f"docs/specs/config.md has no <!-- config:begin {name} --> block"
    return m.group(1)


@pytest.mark.parametrize("name", config_docs.MARKERS)
def test_the_spec_tables_are_the_generated_ones(name):
    text = SPEC.read_text()
    assert block(text, name).strip() == config_docs.render()[name].strip(), (
        f"docs/specs/config.md section {name} is out of date: regenerate it with `bin/a2a-config docs {name}`"
    )


def test_every_schema_key_is_named_in_the_spec_prose_tables():
    text = block(SPEC.read_text(), "keys")
    for key in cf.schema().keys.values():
        needle = f"`{key.key}`" if key.section != "harness" else f"harnesses.<h>.{key.name}"
        assert needle in text, key.key


def test_every_env_variable_the_code_reads_is_in_the_schema_inventory():
    """A bootstrap variable the server reads must be listed (the table is the user's map of what env still does)."""
    from coordination.config import BOOTSTRAP_ENV

    listed = {b["env"] for b in cf.schema().raw["bootstrap_env"]}
    assert set(BOOTSTRAP_ENV) <= listed
