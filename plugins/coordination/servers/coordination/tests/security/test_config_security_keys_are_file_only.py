"""WS5 security red test (spec 10, 12.4 WS-C seam, m-3): security config keys are file-only and terminal-gated."""

from __future__ import annotations

import io
import json
from pathlib import Path

import pytest
from admin_helpers import FakeTerminal
from coordination import configfile as cf
from coordination.admin.protocol import COMMANDS
from coordination.cli import main
from coordination.config import Config
from mcp_helpers import H_CLAUDE, make_env

SECURITY_KEYS = (
    "server.approval_ttl_h",
    "server.approval_max_active_per_session",
    "server.approval_view_ttl_s",
    "server.approval_max_followups",
    "server.alias_stale_after_s",
    "harness.listen_max_s",
    "harness.listen_safety_cap_s",
)


def test_security_keys_are_marked_file_only_and_ignore_environment():
    sch = cf.schema()
    for key_name in SECURITY_KEYS:
        key = sch.get(key_name)
        assert key is not None, key_name
        assert key.security is True, key_name
        assert key.cls == "file-only", key_name
        assert key.env is None, key_name

    # Only client.a2a_route among Z36 keys is env-override
    assert sch.get("client.a2a_route").cls == "env-override"
    assert sch.get("client.a2a_route").env == "A2A_ROUTE"

    env = {
        "A2A_APPROVAL_TTL_H": "72",
        "A2A_APPROVAL_MAX_ACTIVE_PER_SESSION": "99",
        "A2A_APPROVAL_VIEW_TTL_S": "3600",
        "A2A_APPROVAL_MAX_FOLLOWUPS": "50",
        "A2A_ALIAS_STALE_AFTER_S": "60",
        "A2A_LISTEN_MAX_S": "50",
        "A2A_LISTEN_SAFETY_CAP_S": "60",
    }
    cfg = Config.from_data({}, env)
    assert cfg.approval_ttl_h == 24
    assert cfg.approval_max_followups == 5
    assert cfg.alias_stale_after_s == 900
    ignored = dict(cf.ignored_env(env, sch))
    assert "A2A_LISTEN_MAX_S" in ignored


def test_no_mcp_tool_or_admin_socket_command_writes_config(pg_db):
    env = make_env(pg_db)
    env.add_session(H_CLAUDE)
    c = env.client()
    c.initialize(env.keys.claude)
    tool_names = {t["name"] for t in c.tools(env.keys.claude)}
    assert not any("config" in name for name in tool_names)
    assert not any(cmd.startswith("config.") for cmd in COMMANDS)


@pytest.mark.parametrize("key_name", ["server.approval_ttl_h", "server.approval_max_followups", "server.alias_stale_after_s", "harnesses.antigravity.listen_max_s"])
def test_config_set_on_security_key_requires_terminal_and_typed_phrase(tmp_path: Path, key_name: str):
    cfg_path = tmp_path / "config.json"
    cf.write_atomic(cfg_path, {})
    out, err = io.StringIO(), io.StringIO()
    val = "120" if key_name == "server.alias_stale_after_s" else "10"

    # No terminal -> refused
    code = main(
        ["config", "--file", str(cfg_path), "set", key_name, val],
        environ={"A2A_CONFIG_FILE": str(cfg_path)},
        terminal=FakeTerminal(stdin=False, stdout=False, typed=f"set {key_name}"),
        out=out,
        err=err,
    )
    assert code == 1 and "terminal" in err.getvalue()
    assert json.loads(cfg_path.read_text()) == {}

    # Agent-session variable -> refused
    err2 = io.StringIO()
    code2 = main(
        ["config", "--file", str(cfg_path), "set", key_name, val],
        environ={"A2A_CONFIG_FILE": str(cfg_path), "CLAUDECODE": "1"},
        terminal=FakeTerminal(stdin=True, stdout=True, typed=f"set {key_name}"),
        out=io.StringIO(),
        err=err2,
    )
    assert code2 == 1 and "CLAUDECODE" in err2.getvalue()
    assert json.loads(cfg_path.read_text()) == {}

    # Wrong phrase -> refused
    err3 = io.StringIO()
    code3 = main(
        ["config", "--file", str(cfg_path), "set", key_name, val],
        environ={"A2A_CONFIG_FILE": str(cfg_path)},
        terminal=FakeTerminal(stdin=True, stdout=True, typed="yes"),
        out=io.StringIO(),
        err=err3,
    )
    assert code3 == 1 and "phrase did not match" in err3.getvalue()
    assert json.loads(cfg_path.read_text()) == {}

    # Correct typed phrase on a real terminal -> accepted and written
    short_name = key_name.rsplit(".", 1)[1]
    out4, err4 = io.StringIO(), io.StringIO()
    term4 = FakeTerminal(stdin=True, stdout=True, typed=f"set {short_name}")
    code4 = main(
        ["config", "--file", str(cfg_path), "set", key_name, val],
        environ={"A2A_CONFIG_FILE": str(cfg_path)},
        terminal=term4,
        out=out4,
        err=err4,
    )
    assert code4 == 0 and err4.getvalue() == ""
    assert f"set {short_name}" in term4.prompts[0]
    written = json.loads(cfg_path.read_text())
    if key_name.startswith("harnesses."):
        _, harness, field = key_name.split(".")
        assert written["harnesses"][harness][field] == int(val)
    else:
        section, field = key_name.split(".")
        assert written[section][field] == int(val)


def test_symlinked_or_group_writable_config_file_is_refused(tmp_path: Path):
    real = tmp_path / "real.json"
    real.write_text("{}")
    real.chmod(0o664)
    link = tmp_path / "config.json"
    link.symlink_to(real)
    with pytest.raises(cf.ConfigFileError, match="writable by group or others"):
        cf.load_file(link)
