"""B22 (field test, 2026-11-29): one version for the server, the plugin and its manifests.

`coordination.__version__` is read from the installed package metadata, which is `version` in
`pyproject.toml`: that file is the single place the server version is written. `a2a_hello`
(`server_version`), the MCP server info and the agent cards all print it, so a rebuilt server can
be told from an old one. These tests fail when the server version and the plugin version drift:

- `__version__` equals `pyproject.toml` (a stale install of the package fails here);
- `pyproject.toml` equals the four plugin manifests, `plugin.json`, `.claude-plugin/plugin.json`,
  `.claude-plugin/marketplace.json` and the root `marketplace.json` (a bump of one place only fails here).

The image build runs the suite with only `src/`, `tests/`, `pyproject.toml` and `uv.lock`: the
manifest tests skip with a reason when the plugin directory is not there, as the layout tests do.
"""

from __future__ import annotations

import json
import re
import tomllib
from pathlib import Path

import pytest
from conftest import PLUGIN_DIR

import coordination

SERVER_DIR = Path(__file__).resolve().parents[1]
SEMVER = re.compile(r"\d+\.\d+\.\d+")


def pyproject_version() -> str:
    return tomllib.loads((SERVER_DIR / "pyproject.toml").read_text())["project"]["version"]


def load(path: Path) -> dict:
    return json.loads(path.read_text())


def test_the_server_version_is_the_pyproject_version():
    assert SEMVER.fullmatch(pyproject_version())
    assert coordination.__version__ == pyproject_version(), "the installed package is stale: run `uv sync`"


def test_the_server_version_equals_every_plugin_manifest_version():
    if not (PLUGIN_DIR / "plugin.json").is_file():
        pytest.skip(f"{PLUGIN_DIR} is not present (the image build runs the suite with only src/ and tests/)")
    repo = PLUGIN_DIR.parents[1]
    manifests = {
        "plugin.json": load(PLUGIN_DIR / "plugin.json")["version"],
        ".claude-plugin/plugin.json": load(PLUGIN_DIR / ".claude-plugin" / "plugin.json")["version"],
    }
    for rel in (".claude-plugin/marketplace.json", "marketplace.json"):
        path = repo / rel
        if not path.is_file():
            pytest.skip(f"{rel} is not reachable from {PLUGIN_DIR}")
        entries = [p for p in load(path)["plugins"] if p.get("name") == "coordination" or p.get("id") == "coordination"]
        assert len(entries) == 1, f"{rel} lists the coordination plugin {len(entries)} times"
        manifests[rel] = entries[0]["version"]
    server = coordination.__version__
    assert manifests == dict.fromkeys(manifests, server), f"server {server}, manifests {manifests}"
