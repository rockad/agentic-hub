"""The config.json of a hook run (WS-C, docs/specs/config.md): builders shared by the hook, doctor and
reader tests.

The shell half of the plugin (`bin/a2a-lib.sh`, the six hooks, `a2a-mcp-headers`, `a2a-doctor`) reads ONE
JSON file with `jq` and no tunable from the environment. A test that used to export `A2A_SERVER_URL`,
`A2A_CARD`, `A2A_AGY_KEY_FILE`, `A2A_ROUND_S` and the rest now writes the matching key:

    old variable                            key of config.json
    A2A_SERVER_URL                          client.server_url
    A2A_CARD / A2A_AGY_CARD                 harnesses.claude-code.card / harnesses.antigravity.card
    A2A_KEY_FILE / A2A_AGY_KEY_FILE         harnesses.claude-code.key_file / harnesses.antigravity.key_file
    A2A_ROUND_S, A2A_POLL_S, ...            client.listen_round_s, client.listen_poll_s, ...
    A2A_LISTEN_MAX_S, A2A_LISTEN_SAFETY_CAP_S
                                            harnesses.antigravity.listen_max_s / listen_safety_cap_s

`write_config` writes a document that `coordination.configfile.validate` accepts (a test that wants an
invalid or odd file uses `write_raw`), at the default path under a temporary HOME, or at an explicit file
path, and returns the path. `config_env` gives the one variable that points a hook at a file that is not
at the default path (`A2A_CONFIG_FILE`, a bootstrap variable the hooks do read).

The key files themselves (the bearer keys) stay where they were: the config holds their PATH, never a key.
"""

from __future__ import annotations

import itertools
import json
import os
from collections.abc import Mapping
from pathlib import Path
from typing import Any

import pytest
from conftest import PLUGIN_DIR

from coordination import configfile as cf

#: The path of config.json under a HOME (docs/specs/config.md section 1).
CONFIG_REL = Path(".config") / "a2a-coord" / "config" / "config.json"

#: The ONE line every hook that prints a line prints when config.json cannot be used (docs/specs/config.md
#: section 5). Written out here on purpose: a hook that changed its text would fail the tests, not follow it.
CONSTANT_LINE = "[a2a] config.json is missing or invalid: run bin/a2a-doctor"

_SEQ = itertools.count(1)


def default_config_path(home: Path) -> Path:
    """`<home>/.config/a2a-coord/config/config.json`, the path the hooks use when `A2A_CONFIG_FILE` is unset
    and `XDG_CONFIG_HOME` is not set."""
    return Path(home) / CONFIG_REL


def unique_config_path(base: Path) -> Path:
    """A fresh `<base>/cfg/<n>/config.json`: two environments built in one test never share a file."""
    return Path(base) / "cfg" / str(next(_SEQ)) / "config.json"


def build_document(
    *,
    client: Mapping[str, Any] | None = None,
    server: Mapping[str, Any] | None = None,
    harnesses: Mapping[str, Mapping[str, Any]] | None = None,
) -> dict[str, Any]:
    """The document: only the sections that were given a key, so every other key stays at its default."""
    doc: dict[str, Any] = {}
    if server:
        doc["server"] = dict(server)
    if client:
        doc["client"] = dict(client)
    if harnesses:
        doc["harnesses"] = {name: dict(body) for name, body in harnesses.items()}
    return doc


def _target(home_or_path: Path | str) -> Path:
    """A path ending in `.json` is the file; anything else is a HOME and the file is at the default path."""
    path = Path(home_or_path)
    return path if path.suffix == ".json" else default_config_path(path)


def write_raw(home_or_path: Path | str, text: str | bytes, *, mode: int = 0o600) -> Path:
    """Write `text` as it is (a broken or odd file), set the mode with chmod (the umask does not count)."""
    path = _target(home_or_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    if isinstance(text, str):
        path.write_text(text)
    else:
        path.write_bytes(text)
    path.chmod(mode)
    return path


def write_config(
    home_or_path: Path | str,
    *,
    client: Mapping[str, Any] | None = None,
    server: Mapping[str, Any] | None = None,
    harnesses: Mapping[str, Mapping[str, Any]] | None = None,
    mode: int = 0o600,
) -> Path:
    """Write a VALID config.json and return its path. Raises AssertionError when the document is not valid
    (the Python validator is the reference), so a typo in a test never turns into a hook that ignores it."""
    doc = build_document(client=client, server=server, harnesses=harnesses)
    problems = cf.validate(doc)
    assert not problems, f"the test wrote an invalid config.json: {problems}"
    return write_raw(home_or_path, json.dumps(doc, indent=2) + "\n", mode=mode)


def update_config(
    home_or_path: Path | str,
    *,
    client: Mapping[str, Any] | None = None,
    server: Mapping[str, Any] | None = None,
    harnesses: Mapping[str, Mapping[str, Any]] | None = None,
) -> Path:
    """Set more keys in a config.json that is already there (the keys given replace the same keys, nothing else
    changes) and write it back, valid and 0600. For a test that gets an environment from a helper and then
    wants one more key, such as a short 410 window for one listener."""
    path = _target(home_or_path)
    doc = json.loads(path.read_text())
    for section, keys in (("server", server), ("client", client)):
        if keys:
            doc.setdefault(section, {}).update(keys)
    for harness, keys in (harnesses or {}).items():
        doc.setdefault("harnesses", {}).setdefault(harness, {}).update(keys)
    problems = cf.validate(doc)
    assert not problems, f"the test wrote an invalid config.json: {problems}"
    return write_raw(path, json.dumps(doc, indent=2) + "\n")


def config_env(path: Path | str) -> dict[str, str]:
    """The one variable that points the scripts at a config.json that is not at the default path."""
    return {"A2A_CONFIG_FILE": str(path)}


def foreign_file(tmp: Path) -> Path:
    """A config file the user does not own, with no group or other write bit: only the owner check can refuse it.
    A real file of another account needs a second account, so (no skip in either case):

    - a run that is not root points at the root-owned /etc/hostname (or /etc/passwd);
    - a run that is root makes its own file and gives it to `nobody` (root may chown).
    """
    if os.geteuid() == 0:
        mine = Path(tmp) / "foreign.json"
        mine.write_text("{}\n")
        os.chown(mine, 65534, 65534)
        mine.chmod(0o600)
        return mine
    target = Path("/etc/hostname") if Path("/etc/hostname").is_file() else Path("/etc/passwd")
    assert target.is_file() and target.stat().st_uid != os.geteuid()
    return target


def path_without(directory: Path, *names: str) -> str:
    """A PATH value of one directory of symlinks to every executable on the current PATH except `names` (a tool hidden
    from the hook under test: `jq`), so the hook still finds every other tool it needs."""
    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=True)
    for entry in os.environ.get("PATH", "/usr/bin:/bin").split(os.pathsep):
        if not entry or not os.path.isdir(entry):
            continue
        for name in os.listdir(entry):
            full = os.path.join(entry, name)
            link = directory / name
            if name in names or link.is_symlink() or not os.access(full, os.X_OK) or os.path.isdir(full):
                continue
            link.symlink_to(full)
    assert not any((directory / n).exists() for n in names)
    return str(directory)


#: The image build runs the suite with only src/ and tests/: a module that reads bin/, docs/ or the
#: schema through the plugin tree skips as a whole there (and runs everywhere the repository is).
needs_plugin_tree = pytest.mark.skipif(
    not (PLUGIN_DIR / "bin" / "a2a-lib.sh").is_file(),
    reason="the plugin tree is not in this tree: the image build runs the suite with only src/ and tests/",
)
