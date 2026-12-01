"""Runtime process-launch audit hook for `tests/security/` (S1-SEC, api 9 / D9 / DDR-003).

`sys.addaudithook` cannot be uninstalled, so one hook is registered for the session and armed only
while `tests/security/` modules run. Putting the state in this module (instead of `conftest.py`)
guarantees one singleton state whether callers import `sec_audit` directly or pytest loads
`tests/security/conftest.py` as a plugin.
"""

from __future__ import annotations

import contextlib
import os
import subprocess
import sys
from collections.abc import Iterator
from pathlib import Path
from typing import Any

LAUNCH_AUDIT_EVENTS = frozenset(
    {
        "subprocess.Popen",
        "_posixsubprocess.fork_exec",
        "os.system",
        "os.exec",
        "os.posix_spawn",
        "pty.spawn",
        "os.forkpty",
    }
)

_HERE = Path(__file__).resolve().parent
TESTS_CONFTEST = (_HERE.parent / "conftest.py").resolve()
SBX_TEST = (_HERE / "test_sbx_never_reaches_the_service.py").resolve()
_ALLOWED_DOCKER_CALLERS = frozenset({TESTS_CONFTEST, SBX_TEST})
_SUBPROCESS_FILE = Path(subprocess.__file__).resolve()
_THIS_FILE = Path(__file__).resolve()

_hook_installed = False
_armed = False
_violations: list[tuple[str, str]] = []
_expected_capture: list[tuple[str, str]] | None = None


def _is_docker_executable(event: str, args: tuple[Any, ...]) -> bool:
    if event == "subprocess.Popen":
        if args and args[0] is not None:
            cmd = os.fsdecode(args[0])
        elif len(args) > 1 and isinstance(args[1], (list, tuple)) and args[1]:
            cmd = os.fsdecode(args[1][0])
        else:
            return False
        return Path(cmd).name == "docker"
    if event == "_posixsubprocess.fork_exec":
        if len(args) < 2 or not args[0] or not args[1]:
            return False
        return all(Path(os.fsdecode(p)).name == "docker" for p in args[0]) and Path(os.fsdecode(args[1][0])).name == "docker"
    return False


def _first_non_subprocess_caller() -> Path | None:
    frame = sys._getframe(1)
    while frame is not None:
        path = Path(frame.f_code.co_filename).resolve()
        if path != _THIS_FILE and path != _SUBPROCESS_FILE:
            return path
        frame = frame.f_back
    return None


def _is_allowed_docker_call(event: str, args: tuple[Any, ...]) -> bool:
    if not _is_docker_executable(event, args):
        return False
    return _first_non_subprocess_caller() in _ALLOWED_DOCKER_CALLERS


def _no_launch_audit_hook(event: str, args: tuple[Any, ...]) -> None:
    if not _armed or event not in LAUNCH_AUDIT_EVENTS:
        return
    if _is_allowed_docker_call(event, args):
        return
    summary = f"{event}: {repr(args)[:160]}"
    if _expected_capture is not None:
        _expected_capture.append((event, summary))
        raise RuntimeError(f"runtime launch audit event blocked: {summary}")
    _violations.append((event, summary))
    raise RuntimeError(f"runtime launch audit event blocked: {summary}")


def install_hook() -> None:
    global _hook_installed
    if not _hook_installed:
        sys.addaudithook(_no_launch_audit_hook)
        _hook_installed = True


def arm() -> None:
    global _armed
    _violations.clear()
    _armed = True


def disarm_and_collect() -> list[tuple[str, str]]:
    global _armed
    _armed = False
    return pop_violations()


def pop_violations() -> list[tuple[str, str]]:
    found = list(_violations)
    _violations.clear()
    return found


@contextlib.contextmanager
def expect_audit_block() -> Iterator[list[tuple[str, str]]]:
    """Capture expected blocks inside meta-tests proving the audit hook is live."""
    global _expected_capture
    assert _armed, "runtime audit hook is not armed"
    captured: list[tuple[str, str]] = []
    prev = _expected_capture
    _expected_capture = captured
    try:
        yield captured
    finally:
        _expected_capture = prev
