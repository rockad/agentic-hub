"""S-d of the 2026-11-29 whole-surface review (S1 there): `A2A_KEY_PEPPER` as a plain compose environment
variable is visible in `docker inspect` and `/proc/1/environ`. `A2A_KEY_PEPPER_FILE` names a secret file
instead (a compose secret, like `a2a_db_password`), read when the configuration is built.

- the file's content is the pepper, minus one trailing newline; an empty file is "no pepper" (compose
  mounts `/dev/null` when no pepper secret is configured, so the optional secret needs no host file);
- a path that cannot be read, or a file that is not UTF-8, is a `ConfigError` that names the variable and
  never the content;
- the plain variable keeps working for one release (deprecated, `key_pepper_source == "env"`);
- both set with a non-empty value each is an error, not a silent winner;
- the value never appears in `repr(Config)`, in an error, or in the log line the server writes about it.
"""

from __future__ import annotations

import logging

import pytest

from coordination.config import BOOTSTRAP_ENV, Config, ConfigError

CANARY = "pepper-canary-0f3a9c71d2"


def write(tmp_path, content: bytes, name="pepper") -> str:
    path = tmp_path / name
    path.write_bytes(content)
    path.chmod(0o600)
    return str(path)


def test_the_file_variable_is_one_of_the_variables_the_server_reads():
    assert "A2A_KEY_PEPPER_FILE" in BOOTSTRAP_ENV and "A2A_KEY_PEPPER" in BOOTSTRAP_ENV


def test_the_pepper_is_read_from_the_file(tmp_path):
    cfg = Config.from_data({}, {"A2A_KEY_PEPPER_FILE": write(tmp_path, CANARY.encode() + b"\n")})
    assert cfg.key_pepper == CANARY and cfg.key_pepper_source == "file"


@pytest.mark.parametrize("raw", [CANARY.encode(), CANARY.encode() + b"\r\n", CANARY.encode() + b"\n"])
def test_only_one_trailing_newline_is_removed_and_the_rest_is_kept(tmp_path, raw):
    cfg = Config.from_data({}, {"A2A_KEY_PEPPER_FILE": write(tmp_path, raw)})
    assert cfg.key_pepper == CANARY


def test_inner_and_leading_whitespace_belongs_to_the_pepper(tmp_path):
    cfg = Config.from_data({}, {"A2A_KEY_PEPPER_FILE": write(tmp_path, b"  a b\n\n")})
    assert cfg.key_pepper == "  a b\n"


def test_an_empty_file_is_no_pepper(tmp_path):
    for content in (b"", b"\n", b"   \n", b"\t \r\n"):
        cfg = Config.from_data({}, {"A2A_KEY_PEPPER_FILE": write(tmp_path, content)})
        assert cfg.key_pepper is None and cfg.key_pepper_source == "none"
    assert Config.from_data({}, {"A2A_KEY_PEPPER": "   "}).key_pepper_source == "none"
    cfg = Config.from_data({}, {"A2A_KEY_PEPPER_FILE": write(tmp_path, b"  \n"), "A2A_KEY_PEPPER": CANARY})
    assert cfg.key_pepper == CANARY and cfg.key_pepper_source == "env"


def test_an_unset_or_empty_file_variable_is_the_old_behaviour():
    for env in ({}, {"A2A_KEY_PEPPER_FILE": ""}):
        cfg = Config.from_data({}, env)
        assert cfg.key_pepper is None and cfg.key_pepper_source == "none" and cfg.key_pepper_file is None


def test_the_plain_variable_still_works_and_is_reported_as_the_deprecated_source():
    cfg = Config.from_data({}, {"A2A_KEY_PEPPER": CANARY})
    assert cfg.key_pepper == CANARY and cfg.key_pepper_source == "env"
    assert Config.from_data({}, {"A2A_KEY_PEPPER": ""}).key_pepper_source == "none"


def test_an_empty_file_with_the_plain_variable_keeps_the_plain_variable(tmp_path):
    """Compose always sets the file variable; with no pepper secret it points at an empty `/dev/null`."""
    cfg = Config.from_data({}, {"A2A_KEY_PEPPER_FILE": write(tmp_path, b""), "A2A_KEY_PEPPER": CANARY})
    assert cfg.key_pepper == CANARY and cfg.key_pepper_source == "env"


def test_both_with_a_value_is_an_error_not_a_silent_winner(tmp_path):
    with pytest.raises(ConfigError) as err:
        Config.from_data({}, {"A2A_KEY_PEPPER_FILE": write(tmp_path, CANARY.encode()), "A2A_KEY_PEPPER": "other-value-123"})
    assert "A2A_KEY_PEPPER_FILE" in str(err.value) and "A2A_KEY_PEPPER" in str(err.value)
    assert CANARY not in str(err.value) and "other-value-123" not in str(err.value)


def test_a_missing_or_unreadable_path_is_an_error_that_names_the_variable_only(tmp_path):
    missing = str(tmp_path / "absent")
    with pytest.raises(ConfigError) as err:
        Config.from_data({}, {"A2A_KEY_PEPPER_FILE": missing})
    assert "A2A_KEY_PEPPER_FILE" in str(err.value) and CANARY not in str(err.value)
    with pytest.raises(ConfigError):
        Config.from_data({}, {"A2A_KEY_PEPPER_FILE": str(tmp_path)})  # a directory


def test_a_file_that_is_not_utf8_is_an_error_without_its_content(tmp_path):
    path = write(tmp_path, b"\xff\xfe" + CANARY.encode())
    with pytest.raises(ConfigError) as err:
        Config.from_data({}, {"A2A_KEY_PEPPER_FILE": path})
    assert CANARY not in str(err.value)


def test_an_oversized_file_is_refused_before_it_is_read_whole(tmp_path):
    with pytest.raises(ConfigError):
        Config.from_data({}, {"A2A_KEY_PEPPER_FILE": write(tmp_path, b"x" * 70000)})


def test_the_value_is_never_in_the_repr(tmp_path):
    cfg = Config.from_data({}, {"A2A_KEY_PEPPER_FILE": write(tmp_path, CANARY.encode())})
    assert CANARY not in repr(cfg) and CANARY not in str(cfg)


def test_the_server_logs_the_deprecation_for_the_plain_variable_without_the_value(caplog):
    from coordination.app import log_pepper_source

    with caplog.at_level(logging.INFO):
        log_pepper_source(Config.from_data({}, {"A2A_KEY_PEPPER": CANARY}))
        log_pepper_source(Config.from_data({}))
    text = caplog.text
    assert "A2A_KEY_PEPPER_FILE" in text and "deprecated" in text and CANARY not in text


def test_the_expose_check_says_where_the_pepper_came_from_and_never_what_it_is(tmp_path):
    from datetime import UTC, datetime

    from conftest import run

    from coordination.a2a.cards import CardRegistry
    from coordination.admin.keystore import InMemoryKeyAdminStore
    from coordination.admin.status import StatusAdmin

    class Clock:
        def now(self):
            return datetime(2026, 11, 30, tzinfo=UTC)

    class Conn:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return None

        async def execute(self, _):
            return None

    class Engine:
        def connect(self):
            return Conn()

    def item(env):
        admin = StatusAdmin(Config.from_data({}, env), Clock(), Engine(), InMemoryKeyAdminStore(), CardRegistry())  # type: ignore[arg-type]
        report = run(admin.expose_check())
        return {c["item"]: c for c in report["checks"]}["key_pepper"], report

    from_file, report = item({"A2A_KEY_PEPPER_FILE": write(tmp_path, CANARY.encode())})
    assert from_file["status"] == "pass" and "file" in from_file["detail"] and CANARY not in repr(report)
    from_env, report = item({"A2A_KEY_PEPPER": CANARY})
    assert from_env["status"] == "pass" and "deprecated" in from_env["detail"] and CANARY not in repr(report)
    assert item({})[0]["status"] == "info"
