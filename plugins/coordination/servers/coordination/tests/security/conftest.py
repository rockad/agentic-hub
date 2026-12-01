"""Security-suite pytest fixtures (S1-SEC).

Installs and arms the runtime no-launch `sys.addaudithook` from `sec_audit` for every module in
`tests/security/`, and re-exports the non-fixture helper symbols from `tests/conftest.py` so
`from conftest import ...` in security tests keeps resolving to the shared helpers without
re-declaring session/function fixtures.
"""

from __future__ import annotations

import importlib.util
import sys
from collections.abc import Iterator
from pathlib import Path
from types import ModuleType

import pytest
import sec_audit


def _root_conftest() -> ModuleType:
    target = sec_audit.TESTS_CONFTEST
    for mod in list(sys.modules.values()):
        path = getattr(mod, "__file__", None)
        if path and Path(path).resolve() == target:
            return mod
    spec = importlib.util.spec_from_file_location("_root_conftest", str(target))
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    return mod


_ROOT = _root_conftest()
PLUGIN_DIR = _ROOT.PLUGIN_DIR
COMPOSE_FILE = _ROOT.COMPOSE_FILE
PG_USER = _ROOT.PG_USER
PgServer = _ROOT.PgServer
_unavailable = _ROOT._unavailable
free_port = _ROOT.free_port
pinned_postgres_image = _ROOT.pinned_postgres_image
run = _ROOT.run
start_postgres = _ROOT.start_postgres


@pytest.fixture(scope="session", autouse=True)
def _install_no_launch_audit_hook() -> None:
    sec_audit.install_hook()


@pytest.fixture(scope="module", autouse=True)
def _arm_no_launch_audit_hook(_install_no_launch_audit_hook: None) -> Iterator[None]:
    sec_audit.arm()
    try:
        yield
    finally:
        found = sec_audit.disarm_and_collect()
        assert not found, f"runtime process launch detected in security suite: {found}"


@pytest.fixture(autouse=True)
def _check_no_launch_violations_per_test() -> Iterator[None]:
    yield
    found = sec_audit.pop_violations()
    if found:
        pytest.fail(f"runtime process launch detected during security test: {found}")
