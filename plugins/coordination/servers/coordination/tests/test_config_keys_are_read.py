"""Every `server.*` key of the schema is read by some module of the server.

A key nothing reads is a setting that does nothing: an operator sets it and the server ignores it, which is
worse than having no key. The scan looks for `<config object>.<field>` (`config.max_pages`,
`tunables.get().max_pages`, `cfg.max_pages`, `self._config.max_pages`, ...) in the sources under `src/`,
leaving out the modules that only define, validate, document or list the keys.

Not read, on purpose (each is checked in BOTH directions, so a stale entry fails the test):

- a key whose schema entry has a `reserved` field: a work stream that is not built yet will read it;
- `server.retention_interval_s` and `server.retention_batch`: `RetentionJob` exists but `app.py` does not
  start it yet, so no running server reads them (known; the job reads them when it is wired);
- `server.public_listen`: read through the derived `Config.public_listener_enabled`, not by its own name.

Reported by this test, not hidden: see `UNREAD_REPORTED`.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from coordination import configfile
from coordination.config import Config

SRC = Path(__file__).resolve().parents[1] / "src" / "coordination"
SCHEMA = configfile.schema()
SERVER_KEYS = SCHEMA.server_keys()

#: Modules that define, validate, document or list the keys: a mention there is not a reader.
NOT_READERS = {"config.py", "configfile.py", "config_docs.py", "tunables.py", "cli/config_cmd.py"}

#: Read by RetentionJob (store/retention.py, store/postgres.py) which `app.py` does not start (known).
RETENTION_NOT_STARTED = {"retention_interval_s", "retention_batch"}

#: Read through a derived field of Config rather than by their own name.
DERIVED_READER = {"public_listen": "public_listener_enabled"}

#: Keys with no reader and no `reserved` mark: a finding, listed so the suite stays green while it is open.
#: `server.deploy_host` is a label ("a label for where the server runs, never a trust input") that no module
#: reads or prints. Remove the entry when a module reads it, or when the key is removed or marked reserved.
UNREAD_REPORTED = {"deploy_host"}

_SOURCES = [
    (path.relative_to(SRC).as_posix(), path.read_text(encoding="utf-8"))
    for path in sorted(SRC.rglob("*.py"))
    if path.relative_to(SRC).as_posix() not in NOT_READERS
]


def readers(field: str) -> list[str]:
    """The modules that read `field` from a config object."""
    pattern = re.compile(rf"(?<![\w])(?:\w*config\w*|\w*cfg\w*|\w*settings\w*|get\(\))\.{re.escape(field)}\b")
    return [name for name, text in _SOURCES if pattern.search(text)]


RESERVED = {k.name for k in SERVER_KEYS if k.reserved}


def test_the_scan_sees_the_sources():
    assert len(_SOURCES) > 40
    assert readers("max_pages") and readers("session_idle_ttl_h")  # a plain reader and a tunables.get() reader


def test_the_reserved_marks_are_read_from_the_schema_and_name_server_keys():
    assert RESERVED, "the schema marks no server key as reserved: this test's allowlist is out of date"
    assert RESERVED <= {k.name for k in SERVER_KEYS}


EXPECTED_READ = [k for k in SERVER_KEYS if k.name not in RESERVED | RETENTION_NOT_STARTED | UNREAD_REPORTED]


@pytest.mark.parametrize("key", EXPECTED_READ, ids=lambda k: k.key)
def test_every_server_key_is_read_by_some_module(key):
    name = key.name
    found = readers(DERIVED_READER.get(name, name))
    assert found, f"{key.key}: nothing under src/ reads Config.{DERIVED_READER.get(name, name)}"


@pytest.mark.parametrize("name", sorted(RESERVED))
def test_a_reserved_key_has_no_reader_yet(name):
    """Once a work stream reads a reserved key the schema entry must drop its `reserved` field."""
    assert readers(name) == [], f"server.{name} is read by {readers(name)}: remove its `reserved` mark from the schema"


def test_the_retention_job_is_not_started_by_the_app_yet():
    """The allowlist above holds while `app.py` never builds or runs a RetentionJob; wire it and drop the
    two keys from RETENTION_NOT_STARTED."""
    app = (SRC / "app.py").read_text(encoding="utf-8")
    assert "RetentionJob" not in app and "retention" not in app.lower().replace("server.retention", "")
    for name in RETENTION_NOT_STARTED:
        assert SCHEMA.get(f"server.{name}") is not None


@pytest.mark.parametrize("name", sorted(UNREAD_REPORTED))
def test_a_reported_unread_key_is_still_unread(name):
    assert readers(name) == [], f"server.{name} has a reader now: remove it from UNREAD_REPORTED"


def test_the_derived_reader_exists():
    for name, derived in DERIVED_READER.items():
        assert hasattr(Config(), derived) and readers(derived), f"server.{name}: nothing reads Config.{derived}"
