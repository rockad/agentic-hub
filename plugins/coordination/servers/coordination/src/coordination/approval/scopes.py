"""Approval scopes and text constants (spec 7.2, 7.3).

Plain ASCII, no markdown backticks.
"""

from __future__ import annotations

SCOPES: tuple[str, ...] = ("reply", "read", "verify", "edit")

SCOPE_TEXTS: dict[str, str] = {
    "reply": "answer the question or give an opinion in a2a_respond; no other tool actions beyond the a2a tools, not even reading files",
    "read": "reply, plus read files and state in its own workspace",
    "verify": "read, plus run the project's own build, test and lint commands",
    "edit": (
        "verify, plus edit files in its own workspace; no commit, no push; "
        "edit never covers VCS hooks, CI config, harness or agent settings, MCP or hook files, "
        "or build, test or lint configuration and runner scripts (for example Makefile, package.json scripts, "
        "conftest.py, tox/nox, pre-commit config). "
        "No scope covers: push, publish, send, delete, reading or revealing secrets, spending, changing settings."
    ),
}

EDIT_EXCLUSIONS = (
    "edit never covers VCS hooks, CI config, harness or agent settings, MCP or hook files, "
    "or build, test or lint configuration and runner scripts (for example Makefile, package.json scripts, "
    "conftest.py, tox/nox, pre-commit config)."
)


def valid_scope(scope: str) -> bool:
    return scope in SCOPES


def scope_text(scope: str) -> str:
    if not valid_scope(scope):
        raise ValueError(f"Unknown scope: {scope}")
    return SCOPE_TEXTS[scope]
