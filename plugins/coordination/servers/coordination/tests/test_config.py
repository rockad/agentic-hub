"""`Config`: the `server` section of config.json plus the bootstrap environment (docs/specs/config.md).

`Config.from_data(data, environ)` is the whole contract: `data` is the parsed config.json document, `environ`
is looked at only for the bootstrap variables and the schema's `env-override` keys (`server.log_level`).
"""

import pytest

from coordination import configfile
from coordination.config import _BOOTSTRAP, BOOTSTRAP_ENV, Config, ConfigError

SCHEMA = configfile.schema()
SERVER_KEYS = SCHEMA.server_keys()

# The bootstrap variables of docs/specs/config.md section 8.2 that Config reads (the others are compose
# plumbing, per-job or test variables that never reach Config).
SPEC_BOOTSTRAP = {
    "A2A_PORT", "A2A_PUBLIC_PORT", "A2A_LISTEN", "A2A_DB_URL", "A2A_DB_PASSWORD_FILE", "A2A_DUMP_LAST_OK_FILE",
    "A2A_KEY_PEPPER", "A2A_KEY_PEPPER_FILE", "A2A_PUSH_ENC_KEY", "A2A_ADMIN_SOCKET",
}


def test_reads_exactly_the_bootstrap_variables():
    assert set(BOOTSTRAP_ENV) == SPEC_BOOTSTRAP
    assert len(BOOTSTRAP_ENV) == len(SPEC_BOOTSTRAP)
    declared = {b["env"] for b in SCHEMA.raw["bootstrap_env"]}
    assert SPEC_BOOTSTRAP <= declared  # every variable Config reads is listed as bootstrap in the schema


def test_defaults_with_empty_data_and_environment():
    c = Config.from_data({})
    assert c.port == 8120 and c.public_port == 8121
    assert c.listen == "0.0.0.0:8120"
    assert c.public_listen is None and c.public_listener_enabled is False  # null follows the stage: off at s1
    assert c.db_url == "postgresql+asyncpg://coordination@postgres:5432/coordination"
    assert c.db_password_file == "/run/secrets/a2a_db_password"
    assert c.dump_last_ok_file == "/dumps/last_ok"
    assert c.public_url == "http://127.0.0.1:8120"
    assert c.env == "dev" and c.exposure_stage == "s1"
    assert c.allow_writes is False
    assert c.allowed_hosts == ("127.0.0.1:8120", "localhost:8120")
    assert c.allowed_origins == () and c.trusted_proxy_ips == ()
    assert c.cards_file == "/config/cards.yaml"
    assert c.key_pepper is None and c.push_enc_key is None
    assert (c.wake_round_s, c.wake_budget_per_h) == (900, 20)
    assert (c.reoffer_after_s, c.reoffer_max) == (600, 5)
    assert (c.submitted_ttl_h, c.quarantine_ttl_h, c.working_ttl_h) == (168, 72, 24)
    assert c.session_idle_ttl_h == 12
    assert c.retain_days == 30
    assert c.max_body_bytes == 65536
    assert (c.max_wait_s, c.send_block_max_s) == (50, 60)
    assert c.push_enabled is False and c.push_allow_hosts == ()
    assert c.status_enabled is False
    assert c.enforce_tailnet_identity is False
    assert c.admin_socket == "/run/a2a/admin.sock"
    assert c.log_level == "info"
    assert c.listen_host_port == ("0.0.0.0", 8120)


def test_config_defaults_are_the_schema_defaults():
    """Every server key of a default Config is the schema default (nullable keys resolve from the stage)."""
    c = Config.from_data({})
    for key in SERVER_KEYS:
        got = getattr(c, key.name)
        want = key.default
        if key.name == "enforce_tailnet_identity":
            want = False  # null at s1
        if isinstance(want, list):
            want = tuple(want)
        assert got == want, key.key


def _alternate(key: configfile.Key):
    """A valid value that differs from the key's default."""
    if key.type == "bool":
        return not key.default
    if key.type == "enum":
        return next(v for v in key.enum if v != key.default)
    if key.type in ("int", "number"):
        value = key.default + 1
        return value if value <= key.max else key.default - 1
    if key.type == "list":
        return ["10.0.0.1"] if key.fmt == "cidr" else ["a.example:1"]
    if key.name == "public_url":
        return "https://a.example"
    if key.name == "public_listen":
        return "0.0.0.0:9001"
    return "/some/other/path"


@pytest.mark.parametrize("key", SERVER_KEYS, ids=lambda k: k.key)
def test_every_server_key_is_applied(key):
    """Setting one key of the `server` section reaches the matching `Config` field, as that type."""
    value = _alternate(key)
    c = Config.from_data({"server": {key.name: value}})
    got = getattr(c, key.name)
    assert got == (tuple(value) if isinstance(value, list) else value)


def test_several_keys_are_applied_together():
    c = Config.from_data(
        {
            "server": {
                "env": "live", "exposure_stage": "s2", "allow_writes": True,
                "allowed_hosts": ["a.ts.net:1", "b.ts.net:2"], "allowed_origins": ["https://o"],
                "trusted_proxy_ips": ["10.0.0.1", "10.0.0.2"], "public_url": "https://a.example",
                "public_listen": "127.0.0.1:9001", "deploy_host": "box", "cards_file": "/c.yaml",
                "push_enabled": True, "push_allow_hosts": ["x.example", "y.example"], "status_enabled": True,
                "enforce_tailnet_identity": False, "wake_round_s": 1, "wake_budget_per_h": 2,
                "reoffer_after_s": 3, "reoffer_max": 4, "submitted_ttl_h": 5, "quarantine_ttl_h": 6,
                "working_ttl_h": 7, "session_idle_ttl_h": 8, "retain_days": 12, "max_body_bytes": 2048,
                "max_wait_s": 10, "wait_default_s": 10, "send_block_max_s": 11,
            }
        },
        {
            "A2A_PORT": "9120", "A2A_PUBLIC_PORT": "9121", "A2A_LISTEN": "127.0.0.1:9000",
            "A2A_DB_URL": "postgresql+asyncpg://u@h:1/d", "A2A_DB_PASSWORD_FILE": "/p",
            "A2A_DUMP_LAST_OK_FILE": "/l", "A2A_PUSH_ENC_KEY": "fernet", "A2A_ADMIN_SOCKET": "/s.sock",
            "A2A_KEY_PEPPER": "pepper", "A2A_LOG_LEVEL": "debug",
        },
    )
    assert (c.port, c.public_port) == (9120, 9121)
    assert c.listen_host_port == ("127.0.0.1", 9000) and c.public_listen == "127.0.0.1:9001"
    assert c.public_listener_enabled is True
    assert c.db_url == "postgresql+asyncpg://u@h:1/d" and c.db_password_file == "/p"
    assert c.dump_last_ok_file == "/l" and c.public_url == "https://a.example"
    assert c.deploy_host == "box" and c.env == "live" and c.exposure_stage == "s2"
    assert c.allow_writes is True and c.allowed_hosts == ("a.ts.net:1", "b.ts.net:2")
    assert c.allowed_origins == ("https://o",) and c.trusted_proxy_ips == ("10.0.0.1", "10.0.0.2")
    assert c.cards_file == "/c.yaml" and c.key_pepper == "pepper"
    assert (c.wake_round_s, c.wake_budget_per_h, c.reoffer_after_s, c.reoffer_max) == (1, 2, 3, 4)
    assert (c.submitted_ttl_h, c.quarantine_ttl_h, c.working_ttl_h, c.session_idle_ttl_h) == (5, 6, 7, 8)
    assert c.retain_days == 12
    assert (c.max_body_bytes, c.max_wait_s, c.send_block_max_s) == (2048, 10, 11)
    assert c.push_enabled is True and c.push_allow_hosts == ("x.example", "y.example")
    assert c.push_enc_key == "fernet" and c.status_enabled is True
    assert c.enforce_tailnet_identity is False  # explicit false wins over the stage default
    assert c.admin_socket == "/s.sock" and c.log_level == "debug"


def test_tailnet_identity_default_follows_stage():
    assert Config.from_data({"server": {"exposure_stage": "s1"}}).enforce_tailnet_identity is False
    assert Config.from_data({"server": {"exposure_stage": "s2"}}).enforce_tailnet_identity is True
    assert Config.from_data({"server": {"exposure_stage": "s3"}}).enforce_tailnet_identity is True


def test_other_variables_are_ignored():
    c = Config.from_data({}, {"A2A_UNKNOWN": "x", "COMPOSE_PROFILES": "backup", "A2A_RETAIN": "1"})
    assert c == Config.from_data({})


@pytest.mark.parametrize(
    "name,value",
    [
        ("A2A_SESSION_IDLE_TTL_H", "99"),  # the old tunables are not sources any more
        ("A2A_RETAIN_DAYS", "1"),
        ("A2A_ENV", "live"),
        ("A2A_EXPOSURE_STAGE", "s3"),
        ("A2A_ALLOW_WRITES", "1"),
        ("A2A_WAKE_ROUND_S", "5"),
        ("A2A_MAX_BODY_BYTES", "2048"),
        ("A2A_PUBLIC_URL", "https://elsewhere.example"),
        ("A2A_ALLOWED_HOSTS", "elsewhere:1"),
        ("A2A_TRUSTED_PROXY_IPS", "10.0.0.1"),
        ("A2A_PUBLIC_LISTEN", "0.0.0.0:9"),
        ("A2A_CARDS_FILE", "/elsewhere.yaml"),
        ("A2A_PUSH_ENABLED", "1"),
        ("A2A_STATUS_ENABLED", "1"),
    ],
)
def test_an_unmarked_tunable_in_the_environment_does_not_change_config(name, value):
    """Only a bootstrap variable and an `env-override` key look at the environment; a tunable in it is ignored,
    whatever it holds (spec section 3), and is not an error either."""
    assert Config.from_data({}, {name: value}) == Config.from_data({})


def test_the_file_value_beats_an_ignored_variable():
    c = Config.from_data({"server": {"session_idle_ttl_h": 5}}, {"A2A_SESSION_IDLE_TTL_H": "99"})
    assert c.session_idle_ttl_h == 5


def test_config_file_is_not_an_environment_key_of_from_data():
    """`A2A_CONFIG_FILE` names the file `Config.load` reads; `from_data` is given the document already."""
    assert Config.from_data({}, {"A2A_CONFIG_FILE": "/nope/config.json"}) == Config.from_data({})


# -- bad values name the key or the variable ------------------------------------------------------------


@pytest.mark.parametrize(
    "key,value",
    [
        ("retain_days", "thirty"),
        ("allow_writes", "yes"),
        ("env", "prod"),
        ("exposure_stage", "s4"),
        ("log_level", "loud"),
        ("allowed_hosts", "127.0.0.1:8120"),  # a string where a list belongs
        ("max_pages", 16.5),
    ],
)
def test_bad_values_name_the_key(key, value):
    with pytest.raises(ConfigError, match=f"server.{key}"):
        Config.from_data({"server": {key: value}})


@pytest.mark.parametrize("raw", ["*", "not-an-ip", "10.0.0.999", "10.0.0.0/33", "localhost"])
def test_trusted_proxy_ips_rejects_non_ip_or_wildcard(raw):
    with pytest.raises(ConfigError, match=r"server\.trusted_proxy_ips"):
        Config.from_data({"server": {"trusted_proxy_ips": ["10.0.0.1", raw]}})


def test_trusted_proxy_ips_accepts_ip_and_cidr():
    c = Config.from_data({"server": {"trusted_proxy_ips": ["10.0.0.1", "10.0.0.0/24", "::1", "fd00::/8"]}})
    assert c.trusted_proxy_ips == ("10.0.0.1", "10.0.0.0/24", "::1", "fd00::/8")


def test_unknown_key_and_unknown_section_are_refused():
    with pytest.raises(ConfigError, match=r"server\.bogus"):
        Config.from_data({"server": {"bogus": 1}})
    with pytest.raises(ConfigError, match="bogus"):
        Config.from_data({"bogus": {}})


@pytest.mark.parametrize(
    "bad",
    [
        {"A2A_PORT": "eighty"},
        {"A2A_PORT": "0"},
        {"A2A_PORT": "-1"},
        {"A2A_PORT": "65536"},
        {"A2A_PUBLIC_PORT": "many"},
    ],
)
def test_bad_bootstrap_values_name_the_variable(bad):
    (name,) = bad
    with pytest.raises(ConfigError, match=name):
        Config.from_data({}, bad)


def test_port_range_boundaries():
    assert Config.from_data({}, {"A2A_PORT": "1"}).port == 1
    assert Config.from_data({}, {"A2A_PORT": "65535"}).port == 65535
    with pytest.raises(ValueError, match="A2A_PORT"):
        Config.from_data({}, {"A2A_PORT": "0"})
    with pytest.raises(ValueError, match="A2A_PORT"):
        Config.from_data({}, {"A2A_PORT": "65536"})


def test_bad_listen_address():
    with pytest.raises(ConfigError, match="A2A_LISTEN"):
        _ = Config.from_data({}, {"A2A_LISTEN": "8120"}).listen_host_port


def test_secrets_not_in_repr():
    c = Config.from_data({}, {"A2A_KEY_PEPPER": "s3cret-a", "A2A_PUSH_ENC_KEY": "s3cret-b"})
    assert "s3cret" not in repr(c)


def test_custom_port_derives_allowed_hosts_and_public_url_when_unset():
    c = Config.from_data({}, {"A2A_PORT": "8129"})
    assert c.port == 8129
    assert c.allowed_hosts == ("127.0.0.1:8129", "localhost:8129")
    assert c.public_url == "http://127.0.0.1:8129"
    overridden = Config.from_data(
        {"server": {"allowed_hosts": ["custom:8129"], "public_url": "http://custom:8129"}}, {"A2A_PORT": "8129"}
    )
    assert overridden.allowed_hosts == ("custom:8129",)
    assert overridden.public_url == "http://custom:8129"


def test_empty_key_pepper_is_treated_as_unset():
    assert Config.from_data({}, {"A2A_KEY_PEPPER": ""}).key_pepper is None


# -- public listener: null follows the stage, "" is off, a value is on -----------------------------------


@pytest.mark.parametrize(
    "stage,public_listen,expected",
    [
        ("s1", None, False),
        ("s2", None, True),
        ("s3", None, True),
        ("s1", "0.0.0.0:8121", True),
        ("s2", "", False),
        ("s2", "  ", False),
    ],
)
def test_public_listener_follows_the_stage_unless_the_key_is_set(stage, public_listen, expected):
    server = {"exposure_stage": stage}
    if public_listen is not None:
        server["public_listen"] = public_listen
    assert Config.from_data({"server": server}).public_listener_enabled is expected


# -- bounds: the value one below the minimum and one above the maximum are refused, never clamped --------

NUMERIC_KEYS = [k for k in SERVER_KEYS if k.type in ("int", "number")]


@pytest.mark.parametrize(
    "name",
    ["max_pages", "session_idle_ttl_h", "wake_round_s", "max_body_bytes", "max_history", "db_pool_size", "sweep_interval_s"],
)
def test_numeric_server_key_bounds_are_enforced_not_clamped(name):
    key = SCHEMA.get(f"server.{name}")
    assert key is not None and key.min is not None and key.max is not None
    for ok in (key.min, key.max):
        assert getattr(Config.from_data({"server": {name: ok}}), name) == ok
    for bad in (key.min - 1, key.max + 1):
        with pytest.raises(ConfigError, match=rf"server\.{name}: .*outside"):
            Config.from_data({"server": {name: bad}})


@pytest.mark.parametrize("key", NUMERIC_KEYS, ids=lambda k: k.key)
def test_every_numeric_server_key_refuses_one_outside_each_bound(key):
    """One step below the minimum and one above the maximum is refused with the key named."""
    for bad in (key.min - 1, key.max + 1):
        with pytest.raises(ConfigError, match=rf"{key.key}: .*outside"):
            Config.from_data({"server": {key.name: bad}})


# -- cross-key constraints -------------------------------------------------------------------------------

# The `harness.*` constraint (listen_max_s against listen_safety_cap_s) is a client-side rule, covered by the
# config file tests (test_configfile.py); `Config` is built from the `server` section only.
SERVER_CONSTRAINTS = [c for c in SCHEMA.constraints if c["a"].startswith("server.") and c["b"].startswith("server.")]


def test_the_schema_has_constraints_this_file_covers():
    pairs = {(c["a"], c["b"]) for c in SERVER_CONSTRAINTS}
    assert pairs == {
        ("server.wait_default_s", "server.max_wait_s"),
        ("server.max_data_bytes", "server.max_part_bytes"),
        ("server.max_part_bytes", "server.max_result_bytes"),
        ("server.max_mcp_sessions_per_key", "server.max_mcp_sessions"),
    }


# (a, b) -> the value both keys take when they are equal (allowed); a one above b is refused. Each value
# stays inside both keys' own bounds and inside the other constraints of the chain.
EQUAL_AT = {
    ("server.wait_default_s", "server.max_wait_s"): 10,
    ("server.max_data_bytes", "server.max_part_bytes"): 2048,
    ("server.max_part_bytes", "server.max_result_bytes"): 40000,
    ("server.max_mcp_sessions_per_key", "server.max_mcp_sessions"): 16,
}


@pytest.mark.parametrize("constraint", SERVER_CONSTRAINTS, ids=lambda c: f"{c['a']}<={c['b']}")
def test_cross_key_constraint_is_refused_and_equality_is_allowed(constraint):
    a, b = constraint["a"], constraint["b"]
    name_a, name_b = a.split(".", 1)[1], b.split(".", 1)[1]
    equal = EQUAL_AT[(a, b)]
    ok = Config.from_data({"server": {name_a: equal, name_b: equal}})
    assert getattr(ok, name_a) == getattr(ok, name_b) == equal
    # a above b: refused with the constraint's own message, naming both keys
    with pytest.raises(ConfigError, match=rf"{a} must not exceed {b}"):
        Config.from_data({"server": {name_a: equal + 1, name_b: equal}})


def test_constraint_against_a_default_that_is_set_in_the_file_only_for_one_side():
    """`server.wait_default_s` above the DEFAULT `server.max_wait_s` (50) is refused too, not only when both
    are written."""
    with pytest.raises(ConfigError, match="server.wait_default_s must not exceed server.max_wait_s"):
        Config.from_data({"server": {"wait_default_s": 51}})
    with pytest.raises(ConfigError, match="server.max_mcp_sessions_per_key must not exceed server.max_mcp_sessions"):
        Config.from_data({"server": {"max_mcp_sessions": 16}})  # the default per-key cap (256) is above it


# -- the one server environment override ----------------------------------------------------------------


def test_log_level_environment_override_beats_the_file():
    assert Config.from_data({}).log_level == "info"
    assert Config.from_data({"server": {"log_level": "debug"}}).log_level == "debug"
    assert Config.from_data({"server": {"log_level": "debug"}}, {"A2A_LOG_LEVEL": "WARNING"}).log_level == "warning"


def test_bootstrap_table_matches_config_fields():
    from dataclasses import fields

    names = {f.name for f in fields(Config)}
    assert set(_BOOTSTRAP) <= names
