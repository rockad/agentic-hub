"""WS4 (decision Z36): tests for `bin/a2a-to-config` and `skills/to/SKILL.md`."""

from __future__ import annotations

import json
import os
import re
import shutil
import stat
import subprocess
from pathlib import Path

import hook_helpers as hh
import pytest
import yaml
from conftest import PLUGIN_DIR
from hook_config import (
    config_env,
    needs_plugin_tree,
    path_without,
    unique_config_path,
    write_config,
    write_raw,
)

pytestmark = [pytest.mark.hooks, needs_plugin_tree]

SCRIPT = PLUGIN_DIR / "bin" / "a2a-to-config"
SKILL = PLUGIN_DIR / "skills" / "to" / "SKILL.md"


def _run_to_config(
    args: list[str],
    *,
    env: dict[str, str],
    script: Path = SCRIPT,
) -> tuple[subprocess.CompletedProcess[str], dict[str, object]]:
    proc = subprocess.run(
        [str(script), *args],
        capture_output=True,
        text=True,
        env=env,
        timeout=15,
        check=False,
    )
    assert proc.returncode == 0, (proc.returncode, proc.stdout, proc.stderr)
    data = json.loads(proc.stdout.strip())
    assert set(data) == {"route", "max_candidates", "preview_chars", "note"}
    return proc, data


def _clean_env(tmp_path: Path, cfg_path: Path | None = None, **extra: str) -> dict[str, str]:
    (tmp_path / "home").mkdir(exist_ok=True)
    env = {
        "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
        "HOME": str(tmp_path / "home"),
        "LANG": "C",
    }
    if cfg_path is not None:
        env.update(config_env(cfg_path))
    env.update(extra)
    return env


def test_script_is_executable_posix_sh_dash_and_shellcheck_clean():
    assert SCRIPT.is_file()
    mode = SCRIPT.stat().st_mode
    assert bool(mode & stat.S_IXUSR) and os.access(SCRIPT, os.X_OK)
    text = SCRIPT.read_text()
    assert text.startswith("#!/bin/sh\n")

    dash_res = subprocess.run([hh.DASH, "-n", str(SCRIPT)], capture_output=True, text=True, check=False)
    assert dash_res.returncode == 0, dash_res.stderr

    if shutil.which("shellcheck") is None:
        pytest.skip("shellcheck is not installed")
    sc_res = subprocess.run(
        ["shellcheck", "-s", "sh", "-S", "style", str(SCRIPT)],
        capture_output=True,
        text=True,
        check=False,
    )
    assert sc_res.returncode == 0, sc_res.stdout + sc_res.stderr


def test_script_has_no_bashisms():
    code = "\n".join(line for line in SCRIPT.read_text().splitlines() if not line.lstrip().startswith("#"))
    for bashism in ("local ", "function ", "<<<", "&>", "${!", "declare ", "read -p", "echo -e", "==", "$RANDOM", "10#", "set -o pipefail"):
        assert bashism not in code, bashism
    assert not re.search(r"^\s*source\s", code, re.MULTILINE)
    assert not re.search(r"\[\[(?!:)", code)


def test_to_skill_frontmatter_and_contract():
    assert SKILL.is_file()
    text = SKILL.read_text()
    assert text.startswith("---\n")
    _, fm_raw, body = text.split("---\n", 2)
    fm = yaml.safe_load(fm_raw)
    assert fm["name"] == "to"
    assert fm["disable-model-invocation"] is True
    assert "disable-model-invocation: false" not in text
    allowed = fm["allowed-tools"]
    assert "a2a-coord/*" not in allowed
    assert ", bash," not in allowed and not allowed.endswith(", bash")
    for tool_pat in ("a2a_peers", "a2a_send", "bin/a2a-to-config", "AskUserQuestion", "SendMessage"):
        assert tool_pat in allowed, tool_pat
    assert fm["metadata"]["stream"] == "WS4"
    assert fm["metadata"]["decision"] == "Z36"

    for needle in (
        "docs/specs/addressing-and-peer-trust.md",
        "bin/a2a-to-config",
        "a2a_peers",
        "a2a_send",
        "self.card",
        "cards[].machine",
        "empty or unparseable",
        "verbatim",
        "unknown_handle",
        "unavailable",
        "never both routes for one message",
        "card` id",
        "recipient.alias",
        "AskUserQuestion",
        "ask_question",
        "SendMessage",
        "More (page",
        "labels come from other sessions",
        "alias:<alias>",
        'name:"<session_name>"',
        "displayed HANDLE",
        "awaiting_human",
        "a2a-coord review approve",
        "shortest",
        "a2a-first",
        "rejected",
        "input_required",
    ):
        assert needle in body, needle


@pytest.mark.parametrize("harness", ["claude-code", "antigravity"])
def test_default_outputs_with_valid_empty_config(tmp_path: Path, harness: str):
    cfg = write_config(unique_config_path(tmp_path))
    _, data = _run_to_config([harness], env=_clean_env(tmp_path, cfg))
    assert data == {
        "route": "shortest",
        "max_candidates": 40,
        "preview_chars": 400,
        "note": None,
    }


def test_a2a_route_env_override_valid(tmp_path: Path):
    cfg = write_config(unique_config_path(tmp_path))
    _, data = _run_to_config(["claude-code"], env=_clean_env(tmp_path, cfg, A2A_ROUTE="a2a-first"))
    assert data == {
        "route": "a2a-first",
        "max_candidates": 40,
        "preview_chars": 400,
        "note": None,
    }


def test_a2a_route_env_override_bogus_falls_back_to_shortest_with_note(tmp_path: Path):
    cfg = write_config(unique_config_path(tmp_path))
    _, data = _run_to_config(["antigravity"], env=_clean_env(tmp_path, cfg, A2A_ROUTE="bogus"))
    assert data["route"] == "shortest"
    assert data["max_candidates"] == 40
    assert data["preview_chars"] == 400
    assert isinstance(data["note"], str) and "A2A_ROUTE" in data["note"]


def test_missing_config_falls_back_to_defaults_with_note(tmp_path: Path):
    missing = tmp_path / "does-not-exist" / "config.json"
    _, data = _run_to_config(["claude-code"], env=_clean_env(tmp_path, missing))
    assert data["route"] == "shortest"
    assert data["max_candidates"] == 40
    assert data["preview_chars"] == 400
    assert isinstance(data["note"], str) and "missing" in data["note"]


def test_corrupt_config_falls_back_to_defaults_with_note(tmp_path: Path):
    corrupt = write_raw(unique_config_path(tmp_path), "{not valid json\n")
    _, data = _run_to_config(["claude-code"], env=_clean_env(tmp_path, corrupt))
    assert data["route"] == "shortest"
    assert data["max_candidates"] == 40
    assert data["preview_chars"] == 400
    assert isinstance(data["note"], str) and data["note"]


def test_missing_jq_falls_back_to_valid_json_defaults_with_note(tmp_path: Path):
    cfg = write_config(unique_config_path(tmp_path))
    no_jq_path = path_without(tmp_path / "bin-no-jq", "jq")
    _, data = _run_to_config(["claude-code"], env=_clean_env(tmp_path, cfg, PATH=no_jq_path))
    assert data["route"] == "shortest"
    assert data["max_candidates"] == 40
    assert data["preview_chars"] == 400
    assert isinstance(data["note"], str) and "jq" in data["note"]


def test_missing_a2a_lib_falls_back_to_defaults_with_note(tmp_path: Path):
    isolated_bin = tmp_path / "bin"
    isolated_bin.mkdir()
    copied = isolated_bin / "a2a-to-config"
    copied.write_text(SCRIPT.read_text())
    copied.chmod(0o755)
    cfg = write_config(unique_config_path(tmp_path))
    _, data = _run_to_config(["claude-code"], env=_clean_env(tmp_path, cfg), script=copied)
    assert data["route"] == "shortest"
    assert data["max_candidates"] == 40
    assert data["preview_chars"] == 400
    assert isinstance(data["note"], str) and "a2a-lib.sh" in data["note"]


def test_simulated_unreserved_a2a_c_vars_are_honored_and_validated(tmp_path: Path):
    isolated_bin = tmp_path / "bin"
    isolated_bin.mkdir()
    copied = isolated_bin / "a2a-to-config"
    copied.write_text(SCRIPT.read_text())
    copied.chmod(0o755)
    stub_lib = isolated_bin / "a2a-lib.sh"
    stub_lib.write_text(
        "a2a_load_config() {\n"
        "  A2A_C_A2A_ROUTE=${SIM_ROUTE:-a2a-first}\n"
        "  A2A_C_PICKER_MAX_CANDIDATES=${SIM_MC:-25}\n"
        "  A2A_C_PICKER_PREVIEW_CHARS=${SIM_PC:-250}\n"
        "  return 0\n"
        "}\n"
    )

    _, data = _run_to_config(["claude-code"], env=_clean_env(tmp_path), script=copied)
    assert data == {
        "route": "a2a-first",
        "max_candidates": 25,
        "preview_chars": 250,
        "note": None,
    }

    # Leading zeros in integers must still parse safely as base-10 under dash
    _, data_padded = _run_to_config(
        ["claude-code"],
        env=_clean_env(tmp_path, SIM_ROUTE="shortest", SIM_MC="08", SIM_PC="080"),
        script=copied,
    )
    assert data_padded == {
        "route": "shortest",
        "max_candidates": 8,
        "preview_chars": 80,
        "note": None,
    }

    # A2A_ROUTE env overrides simulated config value
    _, data_override = _run_to_config(
        ["claude-code"],
        env=_clean_env(tmp_path, A2A_ROUTE="shortest"),
        script=copied,
    )
    assert data_override == {
        "route": "shortest",
        "max_candidates": 25,
        "preview_chars": 250,
        "note": None,
    }

    # Out-of-bounds / unknown simulated values fall back safely with note
    _, data_bad = _run_to_config(
        ["claude-code"],
        env=_clean_env(tmp_path, SIM_ROUTE="bad", SIM_MC="3", SIM_PC="9999"),
        script=copied,
    )
    assert data_bad["route"] == "shortest"
    assert data_bad["max_candidates"] == 40
    assert data_bad["preview_chars"] == 400
    assert isinstance(data_bad["note"], str) and "unknown a2a.route" in data_bad["note"]


def test_invalid_or_missing_harness_returns_defaults_with_note(tmp_path: Path):
    cfg = write_config(unique_config_path(tmp_path))
    for bad_args in ([], ["unknown-harness"], ["claude-code", "extra"]):
        _, data = _run_to_config(bad_args, env=_clean_env(tmp_path, cfg))
        assert data["route"] == "shortest"
        assert data["max_candidates"] == 40
        assert data["preview_chars"] == 400
        assert isinstance(data["note"], str) and data["note"]


def test_real_config_json_client_keys_are_read_end_to_end(tmp_path: Path):
    cfg = write_config(
        unique_config_path(tmp_path),
        client={"a2a_route": "a2a-first", "picker_max_candidates": 12, "picker_preview_chars": 180},
    )
    _, data = _run_to_config(["claude-code"], env=_clean_env(tmp_path, cfg))
    assert data == {
        "route": "a2a-first",
        "max_candidates": 12,
        "preview_chars": 180,
        "note": None,
    }


def test_real_config_json_harness_override_and_env_override_precedence(tmp_path: Path):
    cfg = write_config(
        unique_config_path(tmp_path),
        client={"a2a_route": "shortest", "picker_max_candidates": 20, "picker_preview_chars": 300},
        harnesses={"antigravity": {"a2a_route": "a2a-first"}},
    )
    _, claude_data = _run_to_config(["claude-code"], env=_clean_env(tmp_path, cfg))
    assert claude_data == {
        "route": "shortest",
        "max_candidates": 20,
        "preview_chars": 300,
        "note": None,
    }
    _, agy_data = _run_to_config(["antigravity"], env=_clean_env(tmp_path, cfg))
    assert agy_data == {
        "route": "a2a-first",
        "max_candidates": 20,
        "preview_chars": 300,
        "note": None,
    }
    _, env_data = _run_to_config(["antigravity"], env=_clean_env(tmp_path, cfg, A2A_ROUTE="shortest"))
    assert env_data == {
        "route": "shortest",
        "max_candidates": 20,
        "preview_chars": 300,
        "note": None,
    }
