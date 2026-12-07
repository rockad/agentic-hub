"""WS-C: the schema, the loader, the validator and the precedence of config.json (docs/specs/config.md)."""

from __future__ import annotations

import dataclasses
import json
import os
import stat

import pytest

from coordination import config as cfg
from coordination import configfile as cf
from coordination.config import Config, ConfigError

SCH = cf.schema()


def test_the_schema_is_well_formed_and_every_default_is_valid():
    assert len(SCH.keys) == len({k.key for k in SCH.keys.values()})
    for key in SCH.keys.values():
        assert key.section in ("server", "client", "harness"), key.key
        assert key.restart in ("server", "hook", "none"), key.key
        assert key.cls in ("file-only", "env-override"), key.key
        assert (key.cls == "env-override") == bool(key.env), key.key
        assert cf.check_value(key, key.default) is None, (key.key, key.default)
        if key.type in ("int", "number"):
            assert key.min is not None and key.max is not None and key.min <= key.max, key.key
            assert key.min <= key.default <= key.max or key.default is None, key.key
        if key.section == "harness":
            assert key.harnesses and set(key.harnesses) <= set(SCH.harnesses), key.key
        assert key.doc and key.old, key.key


def test_the_defaults_document_is_valid_and_complete():
    doc = cf.defaults_document()
    assert cf.validate(doc) == []
    assert set(doc["server"]) == {k.name for k in SCH.keys.values() if k.section == "server"}
    assert set(doc["client"]) == {k.name for k in SCH.keys.values() if k.section == "client"}


def test_the_config_dataclass_defaults_equal_the_schema_defaults():
    """Drift guard: Config(...) has a literal default per key; it must be the schema's default."""
    defaults = {f.name: f.default for f in dataclasses.fields(Config)}
    for key in SCH.server_keys():
        want = key.default
        if key.name == "enforce_tailnet_identity":
            want = False  # null follows the stage; the dataclass holds the s1 value
        if isinstance(want, list):
            want = tuple(want)
        assert defaults[key.name] == want, key.key


def test_from_data_with_nothing_is_the_defaults():
    config = Config.from_data({})
    for key in SCH.server_keys():
        if key.name in ("enforce_tailnet_identity", "public_listen"):
            continue
        want = tuple(key.default) if isinstance(key.default, list) else key.default
        assert getattr(config, key.name) == want, key.key
    assert config.enforce_tailnet_identity is False and config.public_listener_enabled is False


@pytest.mark.parametrize(
    ("doc", "text"),
    [
        ({"server": {"nope": 1}}, "server.nope: unknown key"),
        ({"cliente": {}}, "unknown section"),
        ({"server": {"max_pages": "16"}}, "server.max_pages: expected a number"),
        ({"server": {"max_pages": 16.5}}, "expected a whole number"),
        ({"server": {"max_pages": True}}, "expected a number"),
        ({"server": {"max_pages": 0}}, "outside 1..64"),
        ({"server": {"max_pages": 65}}, "outside 1..64"),
        ({"server": {"session_idle_ttl_h": -1}}, "outside"),
        ({"server": {"allow_writes": "yes"}}, "expected true or false"),
        ({"server": {"exposure_stage": "s9"}}, "expected one of s1, s2, s3"),
        ({"server": {"trusted_proxy_ips": ["not-an-ip"]}}, "IP addresses or CIDR"),
        ({"server": {"allowed_hosts": "a,b"}}, "expected a list"),
        ({"server": {"public_url": "ftp://x"}}, "plain http(s) URL"),
        ({"server": {"max_pages": None}}, "null is not allowed"),
        ({"client": {"server_url": "http://host with space"}}, "plain http(s) URL"),
        ({"client": {"cli_reply_timeout_s": 0}}, "outside"),
        ({"harnesses": {"codex": {}}}, "unknown harness"),
        ({"harnesses": {"claude-code": {"listen_max_s": 5}}}, "not a key of this harness"),
        ({"harnesses": {"claude-code": {"cli_reply_timeout_s": 5}}}, "unknown key"),
        ({"harnesses": {"claude-code": {"card": "NOT A CARD"}}}, "expected a card"),
        ({"harnesses": {"antigravity": {"listen_max_s": 604801}}}, "outside"),
        ({"server": {"wait_default_s": 52, "max_wait_s": 50}}, "must not exceed"),
        ({"server": {"max_wait_s": 56}}, "outside 1..55"),
        ({"server": {"wait_default_s": 56}}, "outside 1..55"),
        ({"server": {"max_data_bytes": 60000}}, "must not exceed server.max_part_bytes"),
        ([], "top level must be a JSON object"),
    ],
)
def test_validate_refuses_with_a_message_that_names_the_key(doc, text):
    problems = cf.validate(doc)
    assert problems and any(text in p for p in problems), problems


def test_bounds_are_refused_loudly_not_clamped():
    with pytest.raises(ConfigError, match="server.max_pages"):
        Config.from_data({"server": {"max_pages": 10000}})
    with pytest.raises(ConfigError, match="server.max_pages"):
        Config.from_data({"server": {"max_pages": "lots"}})


def test_a_harness_value_can_override_a_client_key():
    doc = {"client": {"listen_round_s": 600}, "harnesses": {"antigravity": {"listen_round_s": 300}}}
    assert cf.validate(doc) == []
    eff = cf.effective(doc, {}, SCH, "antigravity")
    assert (eff["client.listen_round_s"].value, eff["client.listen_round_s"].source) == (300, "harness")
    eff = cf.effective(doc, {}, SCH, "claude-code")
    assert (eff["client.listen_round_s"].value, eff["client.listen_round_s"].source) == (600, "section")
    eff = cf.effective({}, {}, SCH, "claude-code")
    assert (eff["client.listen_round_s"].value, eff["client.listen_round_s"].source) == (900, "default")


def test_precedence_env_beats_harness_beats_section_beats_default_for_a_marked_key():
    doc = {"client": {"a2a_route": "a2a-first"}, "harnesses": {"antigravity": {"a2a_route": "shortest"}}}
    assert cf.effective({}, {}, SCH, "antigravity")["client.a2a_route"].source == "default"
    assert cf.effective(doc, {}, SCH, "claude-code")["client.a2a_route"].source == "section"
    assert cf.effective(doc, {}, SCH, "antigravity")["client.a2a_route"].source == "harness"
    got = cf.effective(doc, {"A2A_ROUTE": "a2a-first"}, SCH, "antigravity")["client.a2a_route"]
    assert (got.value, got.source) == ("a2a-first", "env")
    got = cf.effective({}, {"A2A_LOG_LEVEL": "WARNING"}, SCH)["server.log_level"]
    assert (got.value, got.source) == ("warning", "env")


def test_the_agy_listener_lifetime_is_a_file_only_security_key():
    key = SCH.get("harness.listen_max_s")
    assert key.security and key.cls == "file-only" and key.env is None
    env = {"A2A_LISTEN_MAX_S": "50"}
    assert cf.effective({}, env, SCH, "antigravity")["harness.listen_max_s"].source == "default"
    assert dict(cf.ignored_env(env))["A2A_LISTEN_MAX_S"].startswith("ignored; set harnesses.<harness>.listen_max_s")


def test_the_listener_lifetime_may_not_exceed_the_safety_cap():
    doc = {"harnesses": {"antigravity": {"listen_max_s": 5000, "listen_safety_cap_s": 3600}}}
    assert any("listen_max_s must not exceed" in p for p in cf.validate(doc, SCH))
    doc["harnesses"]["antigravity"]["listen_safety_cap_s"] = 7200
    assert cf.validate(doc, SCH) == []
    assert any("outside" in p for p in cf.validate({"harnesses": {"antigravity": {"listen_safety_cap_s": 59}}}, SCH))
    # 7 days is the maximum of both keys (0.2.13 never lengthened the cap; a longer one is unverified in agy)
    assert cf.validate({"harnesses": {"antigravity": {"listen_safety_cap_s": 604800, "listen_max_s": 604800}}}, SCH) == []
    assert any("outside" in p for p in cf.validate({"harnesses": {"antigravity": {"listen_safety_cap_s": 604801}}}, SCH))
    assert any("outside" in p for p in cf.validate({"harnesses": {"antigravity": {"listen_max_s": 604801}}}, SCH))


def test_an_environment_variable_for_an_unmarked_key_is_ignored():
    env = {"A2A_SESSION_IDLE_TTL_H": "99", "A2A_ROUND_S": "5", "A2A_SERVER_URL": "http://elsewhere", "A2A_ENV": "live"}
    config = Config.from_data({}, env)
    assert config.session_idle_ttl_h == 12 and config.env == "dev"
    eff = cf.effective({}, env, SCH, "claude-code")
    assert eff["client.server_url"].value == "http://127.0.0.1:8120" and eff["client.server_url"].source == "default"
    assert eff["client.listen_round_s"].value == 900


def test_an_invalid_env_override_is_an_error_not_a_fallback():
    with pytest.raises(ConfigError, match="A2A_LOG_LEVEL"):
        Config.from_data({}, {"A2A_LOG_LEVEL": "chatty"})
    with pytest.raises(ConfigError, match="A2A_ROUTE"):
        cf.effective({}, {"A2A_ROUTE": "fastest"}, SCH, "antigravity")


def test_ignored_env_names_the_key_each_old_variable_maps_to():
    env = {
        "A2A_SESSION_IDLE_TTL_H": "1",
        "A2A_SERVER_URL": "x",
        "A2A_SETTINGS_FILE": "y",
        "A2A_UNKNOWN_THING": "z",
        "A2A_PORT": "1",
        "A2A_LISTEN_BACKGROUND": "1",
        "A2A_ROUTE": "shortest",
        "A2A_TEST_ANYTHING": "1",
        "PATH": "/bin",
    }
    got = dict(cf.ignored_env(env))
    assert set(got) == {"A2A_SESSION_IDLE_TTL_H", "A2A_SERVER_URL", "A2A_SETTINGS_FILE", "A2A_UNKNOWN_THING", "A2A_LISTEN_BACKGROUND"}
    assert "numeric CLAUDE_PID" in got["A2A_LISTEN_BACKGROUND"]  # Z39: retired, a background session listens without it
    assert "server.session_idle_ttl_h" in got["A2A_SESSION_IDLE_TTL_H"]
    assert "client.server_url" in got["A2A_SERVER_URL"]


def test_public_listen_and_tailnet_follow_the_stage_when_null():
    assert Config.from_data({"server": {"exposure_stage": "s2"}}).public_listener_enabled is True
    assert Config.from_data({"server": {"exposure_stage": "s2"}}).enforce_tailnet_identity is True
    assert Config.from_data({"server": {"exposure_stage": "s2", "public_listen": ""}}).public_listener_enabled is False
    assert Config.from_data({"server": {"public_listen": "0.0.0.0:8121"}}).public_listener_enabled is True


def test_the_bootstrap_port_sizes_the_default_hosts_only_when_the_key_is_absent():
    c = Config.from_data({}, {"A2A_PORT": "9000"})
    assert c.allowed_hosts == ("127.0.0.1:9000", "localhost:9000") and c.public_url == "http://127.0.0.1:9000"
    c = Config.from_data({"server": {"allowed_hosts": ["h:1"]}}, {"A2A_PORT": "9000"})
    assert c.allowed_hosts == ("h:1",)
    with pytest.raises(ConfigError, match="A2A_PORT"):
        Config.from_data({}, {"A2A_PORT": "70000"})


def test_load_names_the_file_and_the_fix_when_it_is_missing_or_invalid(tmp_path):
    path = tmp_path / "config.json"
    with pytest.raises(ConfigError) as exc:
        Config.load({"A2A_CONFIG_FILE": str(path)})
    assert str(path) in str(exc.value) and "a2a-coord config init" in str(exc.value) and "\n" not in str(exc.value)
    path.write_text("{not json")
    with pytest.raises(ConfigError, match="not valid JSON"):
        Config.load({"A2A_CONFIG_FILE": str(path)})
    path.write_text(json.dumps({"server": {"max_pages": 0}}))
    with pytest.raises(ConfigError) as exc:
        Config.load({"A2A_CONFIG_FILE": str(path)})
    assert str(path) in str(exc.value) and "server.max_pages" in str(exc.value) and "config validate" in str(exc.value)
    path.unlink()
    path.mkdir()
    with pytest.raises(ConfigError, match="is a directory"):
        Config.load({"A2A_CONFIG_FILE": str(path)})


def test_load_reads_the_file_and_records_where_it_came_from(tmp_path):
    path = tmp_path / "config.json"
    cf.write_atomic(path, {"server": {"max_pages": 4}})
    config = Config.load({"A2A_CONFIG_FILE": str(path)})
    assert config.max_pages == 4 and config.config_file == str(path)


def test_default_path_is_inside_the_config_directory_not_its_parent(tmp_path):
    assert str(cf.default_path({"XDG_CONFIG_HOME": str(tmp_path)})) == f"{tmp_path}/a2a-coord/config/config.json"
    assert str(cf.default_path({"HOME": str(tmp_path)})) == f"{tmp_path}/.config/a2a-coord/config/config.json"
    assert str(cf.default_path({"A2A_CONFIG_FILE": "/config/config.json"})) == "/config/config.json"


def test_write_atomic_is_0600_leaves_no_temp_file_and_survives_a_failed_write(tmp_path, monkeypatch):
    path = tmp_path / "sub" / "config.json"
    cf.write_atomic(path, {"server": {"max_pages": 2}})
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    assert [p.name for p in path.parent.iterdir()] == ["config.json"]
    before = path.read_text()

    def boom(*_a, **_k):
        raise OSError("disk full")

    monkeypatch.setattr(os, "replace", boom)
    with pytest.raises(OSError):
        cf.write_atomic(path, {"server": {"max_pages": 9}})
    assert path.read_text() == before and [p.name for p in path.parent.iterdir()] == ["config.json"]


def test_no_module_other_than_config_reads_the_environment_for_a_setting():
    """The server reads os.environ in config.py, the start-up entry points (auth/startup.py, healthcheck.py: bootstrap values only) and the host-command helpers (db_admin, cli) only."""
    import pathlib

    root = pathlib.Path(cfg.__file__).parent
    allowed = {"config.py", "db_admin.py", "cli/__init__.py", "healthcheck.py", "auth/startup.py"}
    bad = []
    for path in root.rglob("*.py"):
        rel = path.relative_to(root).as_posix()
        if rel in allowed:
            continue
        text = path.read_text()
        if "os.environ" in text or "getenv(" in text:
            bad.append(rel)
    assert bad == []


# ---- the trust rule of the file: the same as the hooks' (bin/a2a-lib.sh) -----------------------------


@pytest.mark.parametrize(
    ("mode", "uid", "euid", "refused"),
    [
        (0o600, 1000, 1000, False),  # rootful container run as the host user (A2A_UID=$(id -u))
        (0o640, 1000, 1000, False),  # readable by the group, not writable
        (0o644, 1000, 1000, False),  # the repository's config/config.json
        (0o600, 0, 0, False),  # rootless Docker: the host user is container root (A2A_UID=0), file owner maps to 0
        (0o600, 0, 1000, False),  # a file owned by root is trusted: root can change anything anyway
        (0o664, 1000, 1000, True),  # group writable
        (0o666, 1000, 1000, True),  # world writable
        (0o620, 1000, 1000, True),  # group write only
        (0o602, 1000, 1000, True),  # other write only
        (0o600, 1001, 1000, True),  # owned by another account
        (0o600, 1000, 0, True),  # a root container reading a file of an ordinary user: run it as the owner
    ],
)
def test_trust_problem_table(mode, uid, euid, refused):
    problem = cf.trust_problem(mode, uid, euid)
    assert (problem is not None) == refused, problem


def test_a_group_or_other_writable_file_is_refused_by_the_loader_naming_the_file_and_the_fix(tmp_path):
    path = tmp_path / "config.json"
    path.write_text("{}")
    path.chmod(0o664)
    with pytest.raises(ConfigError, match=r"config file .*config\.json is writable by group or others \(mode 664\); fix: chmod 600"):
        Config.load({"A2A_CONFIG_FILE": str(path)})
    with pytest.raises(cf.ConfigFileError, match="writable by group or others"):
        cf.load_file(path)
    path.chmod(0o600)
    assert Config.load({"A2A_CONFIG_FILE": str(path)}).env == "dev"


def test_a_symlink_to_a_group_writable_file_is_refused_too(tmp_path):
    real = tmp_path / "real.json"
    real.write_text("{}")
    real.chmod(0o666)
    link = tmp_path / "config.json"
    link.symlink_to(real)
    with pytest.raises(cf.ConfigFileError, match="writable by group or others"):
        cf.load_file(link)


def test_a_file_owned_by_another_account_is_refused(tmp_path, monkeypatch):
    path = tmp_path / "config.json"
    path.write_text("{}")
    path.chmod(0o600)
    monkeypatch.setattr(cf.os, "geteuid", lambda: os.stat(path).st_uid + 1)
    # unless the test runs as root (euid 0 would not be this value), the owner is neither euid nor root
    if os.stat(path).st_uid != 0:
        with pytest.raises(cf.ConfigFileError, match=r"is owned by uid \d+, not by the account that runs the reader"):
            cf.load_file(path)


def test_an_int_key_given_a_whole_number_float_is_an_int_in_the_config_and_16_5_is_refused():
    config = Config.from_data({"server": {"max_pages": 16.0, "max_history": 200.0}})
    assert type(config.max_pages) is int and config.max_pages == 16
    assert type(config.max_history) is int and config.max_history == 200
    with pytest.raises(ConfigError, match="server.max_pages: expected a whole number"):
        Config.from_data({"server": {"max_pages": 16.5}})
