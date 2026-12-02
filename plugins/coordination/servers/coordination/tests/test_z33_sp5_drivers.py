"""Source-only hygiene, syntax, and CLI smoke tests for Z33 SP5 drivers."""

from __future__ import annotations

import ast
import re
import subprocess
import sys
from pathlib import Path

import pytest
from conftest import PLUGIN_DIR

try:
    REPO_ROOT: Path | None = PLUGIN_DIR.parents[1]
except IndexError:
    REPO_ROOT = None

TOOLS_DIR = REPO_ROOT / "tools" / "coordination" if REPO_ROOT is not None else Path("/nonexistent")
SP5_DIR = TOOLS_DIR / "sp5"

pytestmark = pytest.mark.skipif(
    not TOOLS_DIR.is_dir(),
    reason="tools/coordination outside server Docker build context",
)

EXPECTED_FILES = {
    "README.md",
    "d12_mcp.py",
    "d3_race.py",
    "d4_d5_d11.py",
    "d7_backup.sh",
    "d7_backup_pg.sh",
    "d8_crash.sh",
    "d8_crash_pg.sh",
    "lib.py",
    "load.py",
}

FORBIDDEN_PATTERNS = [
    re.compile(r"/home/[A-Za-z0-9_.-]+"),
    re.compile(r"/Users/[A-Za-z0-9_.-]+"),
    re.compile(r"scratch/a2a-spikes"),
    re.compile(r"\ba2ak_[A-Za-z0-9_]{10,}"),
    re.compile(r"\b(?:192\.168|100\.6[4-9]|100\.[7-9][0-9]|100\.1[01][0-9]|100\.12[0-7])\."),
]


def test_sp5_contains_expected_source_files_only():
    assert not SP5_DIR.is_relative_to(PLUGIN_DIR)
    actual = {p.name for p in SP5_DIR.iterdir() if p.name != "__pycache__"}
    assert actual == EXPECTED_FILES


def test_sp5_python_files_parse_cleanly():
    for py_file in sorted(SP5_DIR.glob("*.py")):
        source = py_file.read_text(encoding="utf-8")
        ast.parse(source, filename=str(py_file))
        compile(source, str(py_file), "exec")


def test_sp5_shell_scripts_pass_sh_syntax_check():
    for sh_file in sorted(SP5_DIR.glob("*.sh")):
        res = subprocess.run(["sh", "-n", str(sh_file)], capture_output=True, text=True, timeout=10)
        assert res.returncode == 0, f"{sh_file.name}: {res.stderr}"


def test_tools_tree_contains_no_personal_paths_or_secrets():
    for path in sorted(TOOLS_DIR.rglob("*")):
        if not path.is_file() or "__pycache__" in path.parts:
            continue
        text = path.read_text(encoding="utf-8")
        for pattern in FORBIDDEN_PATTERNS:
            match = pattern.search(text)
            assert match is None, f"Forbidden pattern {pattern.pattern!r} matched {match.group(0)!r} in {path}"


def test_sp5_python_drivers_help_smoke():
    for script in ("load.py", "d3_race.py", "d4_d5_d11.py", "d12_mcp.py"):
        res = subprocess.run(
            [sys.executable, str(SP5_DIR / script), "--help"],
            capture_output=True,
            text=True,
            timeout=10,
        )
        assert res.returncode == 0, f"{script} --help failed: {res.stderr}"
        assert "--log-dir" in res.stdout
