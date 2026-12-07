"""Z22 WS2: `bin/a2a-mcp-headers`, Claude Code's MCP headersHelper (`docs/specs/harness-keys.md`
sections 2, 3, 4.1, 7) and `claude/mcp.json`.

Tests run `bin/a2a-mcp-headers` under `dash` and directly, checking:
- canonical `keys/claude-code.key` prints exact `{"Authorization":"Bearer <key>"}` and exits 0;
- one-release fallback to `api-key` when canonical is missing, and canonical wins when both exist;
- `harnesses.claude-code.key_file` of config.json is respected; `A2A_KEY_FILE`, `A2A_AGY_KEY_FILE`, the settings file and `A2A_API_KEY` are ignored;
- a config.json that is missing, invalid or not trusted, or no `jq`, fails closed like a bad key file (nothing on stdout/stderr,
  exit 1) and logs one line naming the file in `$A2A_STATE_DIR/hooks.log`;
- missing, unreadable, directory, empty, or malformed key files fail closed (nothing on stdout/stderr, exit 1);
- `set +x` suppresses tracing, only `jq` and `find` run as children and neither sees the key, shellcheck/dash-n clean;
- `claude/mcp.json` declares `headersHelper` pointing to `${CLAUDE_PLUGIN_ROOT}/bin/a2a-mcp-headers`
  with no `headers` block, and `bin/a2a-mcp-headers` has mode 0755.
"""

from __future__ import annotations

import json
import os
import re
import secrets
import shutil
import stat
import subprocess
from pathlib import Path

import pytest

pytestmark = pytest.mark.hooks

from conftest import PLUGIN_DIR
from hook_config import (
    CONSTANT_LINE,
    config_env,
    default_config_path,
    write_config,
    write_raw,
)
from hook_helpers import DASH, fake_tool

HELPER = PLUGIN_DIR / "bin" / "a2a-mcp-headers"
MCP_JSON = PLUGIN_DIR / "claude" / "mcp.json"


@pytest.fixture(autouse=True)
def _need_helper():
    if not HELPER.is_file():
        pytest.skip(f"{HELPER} is not present (the image build runs the suite with only src/ and tests/)")
    if shutil.which("dash") is None and not Path(DASH).exists():
        pytest.skip("dash is not installed")


def _throwaway_key() -> str:
    return f"a2ak_test_{secrets.token_hex(4)}_{secrets.token_urlsafe(24)}"


def _write_key(path: Path, content: str | bytes, mode: int = 0o600) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    if isinstance(content, bytes):
        path.write_bytes(content)
    else:
        path.write_text(content)
    path.chmod(mode)
    return path


def _run_helper(
    home: Path,
    *,
    env: dict[str, str] | None = None,
    dash_flags: list[str] | None = None,
    cwd: Path | None = None,
    direct: bool = True,
    key_file: Path | str | None = None,
    config: bool = True,
) -> subprocess.CompletedProcess[str]:
    """Run the helper with HOME=`home`. With `config` (the default) a valid config.json is written first at the
    default path under that HOME: `harnesses.claude-code.key_file` is `key_file` when given, else unset (the helper
    then resolves the canonical file under HOME, the fallback `api-key`, ...)."""
    if config:
        write_config(home, harnesses={"claude-code": {"key_file": str(key_file)}} if key_file is not None else None)
    full_env: dict[str, str] = {
        "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
        "HOME": str(home),
        "A2A_STATE_DIR": str(home / "state"),
    }
    if env:
        full_env.update(env)
    if dash_flags or not direct:
        cmd = [DASH, *(dash_flags or []), str(HELPER)]
    else:
        cmd = [str(HELPER)]
    return subprocess.run(
        cmd,
        capture_output=True,
        text=True,
        env=full_env,
        cwd=cwd or PLUGIN_DIR,
        timeout=10,
        check=False,
    )


def test_valid_canonical_key_prints_exact_json_and_exits_0(tmp_path):
    key = _throwaway_key()
    _write_key(tmp_path / ".config" / "a2a-coord" / "keys" / "claude-code.key", key + "\n")

    proc = _run_helper(tmp_path)
    assert (proc.returncode, proc.stderr) == (0, "")
    assert proc.stdout == f'{{"Authorization":"Bearer {key}"}}\n'
    assert json.loads(proc.stdout) == {"Authorization": f"Bearer {key}"}


def test_valid_key_without_trailing_newline_is_accepted(tmp_path):
    key = _throwaway_key()
    _write_key(tmp_path / ".config" / "a2a-coord" / "keys" / "claude-code.key", key)

    proc = _run_helper(tmp_path)
    assert (proc.returncode, proc.stderr) == (0, "")
    assert proc.stdout == f'{{"Authorization":"Bearer {key}"}}\n'


def test_fallback_to_legacy_api_key_when_canonical_missing(tmp_path):
    key = _throwaway_key()
    _write_key(tmp_path / ".config" / "a2a-coord" / "api-key", key + "\n")

    proc = _run_helper(tmp_path)
    assert (proc.returncode, proc.stderr) == (0, "")
    assert proc.stdout == f'{{"Authorization":"Bearer {key}"}}\n'


def test_canonical_wins_when_both_canonical_and_legacy_exist(tmp_path):
    canonical_key = _throwaway_key()
    legacy_key = _throwaway_key()
    cfg = tmp_path / ".config" / "a2a-coord"
    _write_key(cfg / "keys" / "claude-code.key", canonical_key + "\n")
    _write_key(cfg / "api-key", legacy_key + "\n")

    proc = _run_helper(tmp_path)
    assert (proc.returncode, proc.stderr) == (0, "")
    assert proc.stdout == f'{{"Authorization":"Bearer {canonical_key}"}}\n'
    assert legacy_key not in proc.stdout


def test_config_key_file_override_is_respected(tmp_path):
    """harnesses.claude-code.key_file of config.json names the key file (was A2A_KEY_FILE and the settings file)."""
    canonical_key = _throwaway_key()
    override_key = _throwaway_key()
    _write_key(tmp_path / ".config" / "a2a-coord" / "keys" / "claude-code.key", canonical_key + "\n")
    override_path = _write_key(tmp_path / "custom" / "override.key", override_key + "\n")

    proc = _run_helper(tmp_path, key_file=override_path)
    assert (proc.returncode, proc.stderr) == (0, "")
    assert proc.stdout == f'{{"Authorization":"Bearer {override_key}"}}\n'


def test_config_key_file_with_a_leading_tilde_is_the_home_directory(tmp_path):
    key = _throwaway_key()
    _write_key(tmp_path / "custom" / "tilde.key", key + "\n")

    proc = _run_helper(tmp_path, key_file="~/custom/tilde.key")
    assert (proc.returncode, proc.stderr) == (0, "")
    assert proc.stdout == f'{{"Authorization":"Bearer {key}"}}\n'


def test_config_in_another_place_is_read_through_a2a_config_file(tmp_path):
    key = _throwaway_key()
    key_path = _write_key(tmp_path / "custom" / "elsewhere.key", key + "\n")
    elsewhere = write_config(tmp_path / "else" / "c.json", harnesses={"claude-code": {"key_file": str(key_path)}})

    proc = _run_helper(tmp_path, config=False, env=config_env(elsewhere))
    assert (proc.returncode, proc.stderr) == (0, "")
    assert proc.stdout == f'{{"Authorization":"Bearer {key}"}}\n'


def test_a2a_key_file_and_a2a_agy_key_file_env_are_ignored(tmp_path):
    """The old variables (A2A_KEY_FILE, A2A_AGY_KEY_FILE, a settings file) name nothing now: the config's
    key_file, or the canonical file, is the only source."""
    canonical_key = _throwaway_key()
    other_key = _throwaway_key()
    _write_key(tmp_path / ".config" / "a2a-coord" / "keys" / "claude-code.key", canonical_key + "\n")
    other = _write_key(tmp_path / "custom" / "other.key", other_key + "\n")
    settings = tmp_path / ".config" / "a2a-coord" / "settings"
    settings.write_text(f"A2A_KEY_FILE={other}\n")

    proc = _run_helper(
        tmp_path,
        env={"A2A_KEY_FILE": str(other), "A2A_AGY_KEY_FILE": str(other), "A2A_SETTINGS_FILE": str(settings)},
    )
    assert (proc.returncode, proc.stderr) == (0, "")
    assert proc.stdout == f'{{"Authorization":"Bearer {canonical_key}"}}\n'
    assert other_key not in proc.stdout


def test_a2a_api_key_env_var_is_completely_ignored(tmp_path):
    env_key = _throwaway_key()
    # Missing key file + A2A_API_KEY set -> still fails closed!
    proc = _run_helper(tmp_path, env={"A2A_API_KEY": env_key})
    assert (proc.returncode, proc.stdout, proc.stderr) == (1, "", "")

    # Valid key file + different A2A_API_KEY -> uses key file, ignores A2A_API_KEY.
    file_key = _throwaway_key()
    _write_key(tmp_path / ".config" / "a2a-coord" / "keys" / "claude-code.key", file_key + "\n")
    proc2 = _run_helper(tmp_path, env={"A2A_API_KEY": env_key})
    assert (proc2.returncode, proc2.stderr) == (0, "")
    assert proc2.stdout == f'{{"Authorization":"Bearer {file_key}"}}\n'
    assert env_key not in proc2.stdout


def test_missing_key_file_fails_closed_silently(tmp_path):
    proc = _run_helper(tmp_path)
    assert (proc.returncode, proc.stdout, proc.stderr) == (1, "", "")


def test_directory_key_file_fails_closed_silently(tmp_path):
    key_dir = tmp_path / ".config" / "a2a-coord" / "keys" / "claude-code.key"
    key_dir.mkdir(parents=True)
    proc = _run_helper(tmp_path)
    assert (proc.returncode, proc.stdout, proc.stderr) == (1, "", "")


@pytest.mark.skipif(os.geteuid() == 0, reason="root can read mode-000 files")
def test_unreadable_key_file_fails_closed_silently(tmp_path):
    key = _throwaway_key()
    path = _write_key(tmp_path / "unreadable.key", key + "\n", mode=0o000)
    proc = _run_helper(tmp_path, key_file=path)
    assert (proc.returncode, proc.stdout, proc.stderr) == (1, "", "")


@pytest.mark.parametrize(
    "payload",
    [
        pytest.param(b"", id="empty"),
        pytest.param(b"\n", id="blank-newline"),
        pytest.param(b"   \n", id="whitespace-only"),
        pytest.param(b"a2ak_\n", id="prefix-only"),
        pytest.param(b"not_an_a2a_key_123\n", id="missing-prefix"),
        pytest.param(b"Bearer a2ak_test_1234_abcd\n", id="bearer-prefix"),
        pytest.param(b"a2ak_test_1234_abcd\r\n", id="crlf"),
        pytest.param(b" a2ak_test_1234_abcd\n", id="leading-space"),
        pytest.param(b"a2ak_test_1234_abcd \n", id="trailing-space"),
        pytest.param(b"a2ak_test_1234_abcd\textra\n", id="tab"),
        pytest.param(b'a2ak_test_1234_"bad"\n', id="double-quote"),
        pytest.param(b"a2ak_test_1234_'bad'\n", id="single-quote"),
        pytest.param(b"a2ak_test_1234_\\bad\n", id="backslash"),
        pytest.param(b"a2ak_test_1234_$(id)\n", id="dollar-parens"),
        pytest.param(b"a2ak_test_1234_\x07bell\n", id="control-char"),
        pytest.param(b"a2ak_test_1234_abcd\nsecond_line\n", id="two-lines"),
        pytest.param(b"a2ak_test_1234_abcd\n\n", id="trailing-blank-line"),
        pytest.param(b"a2ak_" + b"x" * 510 + b"\n", id="over-512-bytes"),
    ],
)
def test_empty_or_malformed_key_file_fails_closed_silently(tmp_path, payload):
    _write_key(tmp_path / ".config" / "a2a-coord" / "keys" / "claude-code.key", payload)
    proc = _run_helper(tmp_path)
    assert (proc.returncode, proc.stdout, proc.stderr) == (1, "", "")


def test_helper_runs_only_jq_and_find_and_no_child_ever_sees_the_key(tmp_path):
    key = _throwaway_key()
    _write_key(tmp_path / ".config" / "a2a-coord" / "keys" / "claude-code.key", key + "\n")

    # PATH holds recording wrappers of the two programs the config step needs (jq reads config.json, find checks
    # that the file is trusted) and nothing else: every other command is a shell built-in, and neither child's
    # arguments nor environment may hold the key.
    jq, find = shutil.which("jq"), shutil.which("find")
    assert jq and find, "jq and find are required by the suite"
    wrappers = tmp_path / "wrappers"
    record = tmp_path / "children.log"
    for name, real in (("jq", jq), ("find", find)):
        fake_tool(wrappers, name, f'printf "%s\\n" "{name} $*" >> "{record}"\nenv >> "{record}"\nexec "{real}" "$@"\n')
    proc_wrapped = _run_helper(tmp_path, env={"PATH": str(wrappers)}, direct=False)
    assert (proc_wrapped.returncode, proc_wrapped.stderr) == (0, "")
    assert proc_wrapped.stdout == f'{{"Authorization":"Bearer {key}"}}\n'
    seen = record.read_text()
    assert key not in seen
    assert "\njq " in "\n" + seen and "find -L" in seen

    # Even when invoked with `dash -x`, `set +x` runs before touching the key so no key leaks.
    proc_trace = _run_helper(tmp_path, dash_flags=["-x"])
    assert proc_trace.returncode == 0
    assert key not in proc_trace.stderr
    assert proc_trace.stdout == f'{{"Authorization":"Bearer {key}"}}\n'


def test_helper_invoked_by_relative_path_and_from_other_cwd(tmp_path):
    key = _throwaway_key()
    _write_key(tmp_path / ".config" / "a2a-coord" / "keys" / "claude-code.key", key + "\n")

    write_config(tmp_path)
    # From PLUGIN_DIR as `./bin/a2a-mcp-headers` (Claude Code's cwd is plugin root)
    proc_rel = subprocess.run(
        ["./bin/a2a-mcp-headers"],
        capture_output=True,
        text=True,
        env={"PATH": os.environ.get("PATH", "/usr/bin:/bin"), "HOME": str(tmp_path), "A2A_STATE_DIR": str(tmp_path / "state")},
        cwd=PLUGIN_DIR,
        timeout=10,
        check=False,
    )
    assert (proc_rel.returncode, proc_rel.stderr) == (0, "")
    assert proc_rel.stdout == f'{{"Authorization":"Bearer {key}"}}\n'


def test_helper_is_executable_0755_posix_sh_dash_and_shellcheck_clean():
    mode = stat.S_IMODE(HELPER.stat().st_mode)
    assert mode == 0o755, f"expected 0755, got {oct(mode)}"

    text = HELPER.read_text()
    assert text.startswith("#!/bin/sh\n")
    code = "\n".join(line for line in text.splitlines() if not line.lstrip().startswith("#"))
    assert "set +x" in code
    assert "unset A2A_API_KEY" in code
    assert "eval" not in code and "`" not in code
    for bashism in ("local ", "function ", "<<<", "&>", "${!", "declare ", "read -p", "echo -e", "==", "$RANDOM", "set -o pipefail"):
        assert bashism not in code, bashism
    assert not re.search(r"\[\[(?!:)", code)

    r_dash = subprocess.run([DASH, "-n", str(HELPER)], capture_output=True, text=True, check=False)
    assert r_dash.returncode == 0, r_dash.stderr

    if shutil.which("shellcheck") is not None:
        r_sc = subprocess.run(["shellcheck", "-s", "sh", "-S", "style", str(HELPER)], capture_output=True, text=True, check=False)
        assert r_sc.returncode == 0, r_sc.stdout + r_sc.stderr


def test_claude_mcp_json_uses_headers_helper_without_headers_block():
    data = json.loads(MCP_JSON.read_text())
    assert data == {
        "mcpServers": {
            "a2a-coord": {
                "type": "http",
                "url": "http://127.0.0.1:8120/mcp",
                "headersHelper": '"${CLAUDE_PLUGIN_ROOT}/bin/a2a-mcp-headers"',
            }
        }
    }
    assert "headers" not in data["mcpServers"]["a2a-coord"]
    assert "A2A_API_KEY" not in MCP_JSON.read_text()


# config.json that cannot be used: fails closed, one log line, no content ------------------------


def _hooks_log(home: Path) -> str:
    path = home / "state" / "hooks.log"
    return path.read_text() if path.is_file() else ""


def _good_key(home: Path) -> str:
    key = _throwaway_key()
    _write_key(home / ".config" / "a2a-coord" / "keys" / "claude-code.key", key + "\n")
    return key


@pytest.mark.parametrize(
    "case",
    ["missing", "bad-json", "bad-type", "out-of-bounds", "unknown-key", "unknown-section", "not-an-object"],
)
def test_a_config_that_is_missing_or_invalid_fails_closed_and_logs_one_line(tmp_path, case):
    key = _good_key(tmp_path)
    bad = {
        "bad-json": "{not json",
        "bad-type": '{"client": {"listen_round_s": "fast"}}',
        "out-of-bounds": '{"client": {"listen_round_s": 99999999}}',
        "unknown-key": '{"client": {"nope": 1}}',
        "unknown-section": '{"extra": {}}',
        "not-an-object": "[]",
    }
    if case != "missing":
        write_raw(tmp_path, bad[case])
    proc = _run_helper(tmp_path, config=False)
    # the key file is fine: only the config makes the helper fail, and it prints nothing at all
    assert (proc.returncode, proc.stdout, proc.stderr) == (1, "", "")
    log = _hooks_log(tmp_path)
    assert log.count("\n") == 1 and "hook=a2a-mcp-headers" in log
    assert str(default_config_path(tmp_path)) in log
    assert key not in log
    assert CONSTANT_LINE not in log  # the constant line is for hooks that print; the helper has no stdout


@pytest.mark.parametrize("mode", [0o620, 0o602], ids=["group-writable", "world-writable"])
def test_a_config_that_group_or_other_can_write_is_not_trusted(tmp_path, mode):
    _good_key(tmp_path)
    write_config(tmp_path, mode=mode)
    proc = _run_helper(tmp_path, config=False)
    assert (proc.returncode, proc.stdout, proc.stderr) == (1, "", "")
    assert "not trusted" in _hooks_log(tmp_path)


def test_a_config_that_is_a_directory_fails_closed(tmp_path):
    _good_key(tmp_path)
    default_config_path(tmp_path).mkdir(parents=True)
    proc = _run_helper(tmp_path, config=False)
    assert (proc.returncode, proc.stdout, proc.stderr) == (1, "", "")
    assert _hooks_log(tmp_path).count("\n") == 1


def test_a_missing_jq_fails_closed_and_logs_the_jq_note(tmp_path):
    _good_key(tmp_path)
    write_config(tmp_path)
    nojq = tmp_path / "nojq"
    nojq.mkdir()
    # every tool the log writer and the trust check use, but no jq
    for tool in ("find", "mkdir", "chmod", "date", "wc"):
        real = shutil.which(tool)
        assert real, f"{tool} is required by the suite"
        (nojq / tool).symlink_to(real)
    proc = _run_helper(tmp_path, config=False, env={"PATH": str(nojq)}, direct=False)
    assert (proc.returncode, proc.stdout, proc.stderr) == (1, "", "")
    assert "jq is not installed" in _hooks_log(tmp_path)
