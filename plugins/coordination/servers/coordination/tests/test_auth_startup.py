"""S1-AUTH: the start-up checks of spec 1.6, as one function with a one-line non-zero exit.

The server reads `config.json` (`A2A_CONFIG_FILE`) and the bootstrap environment. A missing or invalid file
ends the start with one line that names the file and the fix; every condition below is a key of the file.
"""

import json
import subprocess
import sys

import pytest
from conftest import PLUGIN_DIR

from coordination import tunables
from coordination.auth.startup import cards_file_problem, public_hostname, startup_check
from coordination.config import Config
from coordination.store.connect import check_database

TAILNET_NAME = "box.tail1234.ts.net"
PUBLIC_NAME = "a2a.example.org"


@pytest.fixture
def cards(tmp_path):
    path = tmp_path / "cards.yaml"
    path.write_text("cards: []\n")
    return path


def write_config(directory, document, name="config.json"):
    """Write `document` as the config file (mode 0600) and return its path as text."""
    path = directory / name
    path.write_text(json.dumps(document))
    path.chmod(0o600)
    return str(path)


@pytest.fixture
def env_for(tmp_path):
    """`env_for(cards, stage, environ=None, **server)`: a start-up environment for a valid configuration at `stage`,
    with the `server` keys in `server` laid over it (None removes a key) and `environ` laid over the bootstrap
    variables (None removes one). The config file is written under `tmp_path`."""

    def make(cards, stage="s1", *, environ=None, **server):
        body = {"cards_file": str(cards), "exposure_stage": stage}
        if stage in ("s2", "s3"):
            public = TAILNET_NAME if stage == "s2" else PUBLIC_NAME
            body.update(
                {
                    "public_url": f"https://{public}",
                    "trusted_proxy_ips": ["172.18.0.1"],
                    "allowed_hosts": ["127.0.0.1:8120", "127.0.0.1:8121", public],
                }
            )
        body.update(server)
        body = {k: v for k, v in body.items() if v is not None}
        out = {"A2A_CONFIG_FILE": write_config(tmp_path, {"server": body})}
        out.update(environ or {})
        return {k: v for k, v in out.items() if v is not None}

    return make


def never_db(config):
    raise AssertionError("the database was checked although a configuration condition failed")


class Recorder:
    def __init__(self):
        self.configs = []

    def __call__(self, config):
        self.configs.append(config)


def refused(env, **kwargs):
    """Run the check against `env`; return the exit message. The database must not be reached."""
    with pytest.raises(SystemExit) as exc:
        startup_check(env, check_db=never_db, **kwargs)
    message = exc.value.code
    assert isinstance(message, str) and message  # a string code: Python exits with status 1
    assert message.startswith("coordination: ")
    assert "\n" not in message and "\r" not in message  # one line
    return message


# the config file itself ---------------------------------------------------------------------------


def test_a_missing_config_file_ends_the_start_naming_the_file_and_the_fix(tmp_path):
    path = tmp_path / "nope" / "config.json"
    message = refused({"A2A_CONFIG_FILE": str(path)})
    assert str(path) in message and "is missing" in message
    assert "a2a-coord config init" in message


def test_the_default_path_is_used_when_the_file_is_not_named(tmp_path):
    """No `A2A_CONFIG_FILE`: `$XDG_CONFIG_HOME/a2a-coord/config/config.json`; absent, so the start is refused
    and the message names that path (there is no built-in default for a missing file)."""
    message = refused({"XDG_CONFIG_HOME": str(tmp_path)})
    assert str(tmp_path / "a2a-coord" / "config" / "config.json") in message and "is missing" in message


@pytest.mark.parametrize(
    "text, fragment",
    [
        ("{not json", "not valid JSON"),
        ("[]", "invalid"),
        ('{"server": {"bogus": 1}}', "server.bogus"),
        ('{"server": {"max_pages": 0}}', "server.max_pages"),
        ('{"server": {"max_pages": 65}}', "server.max_pages"),
        ('{"server": {"allow_writes": "yes"}}', "server.allow_writes"),
        ('{"server": {"wait_default_s": 51}}', "server.wait_default_s"),
        ('{"nonsense": {}}', "nonsense"),
    ],
)
def test_an_invalid_config_file_ends_the_start_naming_the_file_and_the_fix(tmp_path, text, fragment):
    path = tmp_path / "config.json"
    path.write_text(text)
    message = refused({"A2A_CONFIG_FILE": str(path)})
    assert str(path) in message and fragment in message
    assert "a2a-coord config validate" in message


def test_a_config_directory_instead_of_a_file_is_refused(tmp_path):
    message = refused({"A2A_CONFIG_FILE": str(tmp_path)})
    assert str(tmp_path) in message and "directory" in message


def test_the_database_is_not_checked_when_the_config_file_is_missing(tmp_path):
    refused({"A2A_CONFIG_FILE": str(tmp_path / "gone.json")})  # `never_db` fails the test when it is called


def test_startup_installs_the_loaded_config_as_the_process_tunables(cards, env_for):
    assert tunables.get().max_pages == 16
    config = startup_check(env_for(cards, "s1", max_pages=3, session_idle_ttl_h=7), check_db=Recorder())
    assert tunables.get() is config
    assert tunables.get().max_pages == 3 and tunables.get().session_idle_ttl_h == 7


def test_a_tunable_in_the_environment_is_ignored_at_startup(cards, env_for):
    config = startup_check(env_for(cards, "s1", environ={"A2A_SESSION_IDLE_TTL_H": "99", "A2A_MAX_PAGES": "3"}), check_db=Recorder())
    assert config.session_idle_ttl_h == 12 and config.max_pages == 16


# the ten conditions of spec 1.6 -------------------------------------------------------------------


@pytest.mark.parametrize("stage", ["s2", "s3"])
def test_condition_public_url_must_be_https_at_s2_and_s3(cards, env_for, stage):
    message = refused(env_for(cards, stage, public_url="http://box.example:8120"))
    assert "https://" in message and "server.public_url" in message


@pytest.mark.parametrize("stage", ["s2", "s3"])
def test_condition_trusted_proxies_must_not_be_empty_at_s2_and_s3(cards, env_for, stage):
    assert "server.trusted_proxy_ips" in refused(env_for(cards, stage, trusted_proxy_ips=None))
    assert "server.trusted_proxy_ips" in refused(env_for(cards, stage, trusted_proxy_ips=[]))


@pytest.mark.parametrize("bad_entry", ["*", "not-an-ip", "10.0.0.0/33"])
def test_condition_trusted_proxies_must_be_valid_ip_or_cidr(cards, env_for, bad_entry):
    import dataclasses

    from coordination.auth.startup import problems

    # the file check refuses it at load, naming the key and the file
    message = refused(env_for(cards, "s2", trusted_proxy_ips=[bad_entry]))
    assert "server.trusted_proxy_ips" in message and "config.json" in message
    # and the start-up condition itself still holds for a Config built any other way
    valid = Config.load(env_for(cards, "s2"))
    cfg = dataclasses.replace(valid, trusted_proxy_ips=(bad_entry,))
    assert any("server.trusted_proxy_ips" in p for p in problems(cfg))


@pytest.mark.parametrize("stage", ["s2", "s3"])
def test_condition_public_listener_must_be_enabled_at_s2_and_s3(cards, env_for, stage):
    assert "server.public_listen" in refused(env_for(cards, stage, public_listen=""))


def test_condition_public_listener_must_not_be_enabled_at_s1(cards, env_for):
    assert "server.public_listen" in refused(env_for(cards, "s1", public_listen="127.0.0.1:8121"))


def test_condition_public_hostname_is_refused_in_allowed_hosts_before_s3(cards, env_for):
    hosts = ["127.0.0.1:8120", "127.0.0.1:8121", PUBLIC_NAME]
    assert "not allowed at" in refused(env_for(cards, "s2", public_url=f"https://{PUBLIC_NAME}", allowed_hosts=hosts))
    # with a port on the entry as well
    assert "not allowed at" in refused(
        env_for(cards, "s2", public_url=f"https://{PUBLIC_NAME}", allowed_hosts=["127.0.0.1:8120", f"{PUBLIC_NAME}:443"])
    )
    # bare ".ts.net" suffix without a node label is also refused at s2
    assert "not allowed at s2" in refused(env_for(cards, "s2", allowed_hosts=["127.0.0.1:8120", ".ts.net"]))


@pytest.mark.parametrize("value", ["prod", "Dev", "", "development"])
def test_condition_env_must_be_dev_or_live(cards, env_for, value):
    message = refused(env_for(cards, "s1", env=value))
    assert "server.env" in message


@pytest.mark.parametrize("stage", ["s2", "s3"])
def test_condition_tailnet_enforcement_must_be_on_at_s2_and_s3(cards, env_for, stage):
    assert "server.enforce_tailnet_identity" in refused(env_for(cards, stage, enforce_tailnet_identity=False))


def test_condition_push_needs_its_encryption_key(cards, env_for):
    assert "A2A_PUSH_ENC_KEY" in refused(env_for(cards, "s1", push_enabled=True))
    assert "A2A_PUSH_ENC_KEY" in refused(env_for(cards, "s1", push_enabled=True, environ={"A2A_PUSH_ENC_KEY": ""}))


def test_condition_cards_file_missing(cards, env_for, tmp_path):
    assert "cannot be read" in refused(env_for(tmp_path / "nope.yaml", "s1"))


@pytest.mark.parametrize(
    "text, fragment",
    [
        ("cards: [\n", "not valid YAML"),
        ("- just\n- a list\n", "mapping with a `cards` list"),
        ("cards: not-a-list\n", "mapping with a `cards` list"),
        ("other: []\n", "mapping with a `cards` list"),
        ("cards:\n  - just-a-string\n", "not a mapping"),
        ("cards:\n  - description: no id\n", "no valid card id"),
        ("cards:\n  - name: NoAtSign\n", "no valid card id"),
        ("cards:\n  - name: Claude@box\n", "no valid card id"),
        ("cards:\n  - name: claude-code@\n", "no valid card id"),
        ("cards:\n  - name: " + "a" * 33 + "@box\n", "no valid card id"),
        ("cards:\n  - name: -x@box\n", "no valid card id"),
        ("cards:\n  - name: 12\n", "no valid card id"),
    ],
)
def test_condition_cards_file_invalid(tmp_path, env_for, text, fragment):
    path = tmp_path / "cards.yaml"
    path.write_text(text)
    message = refused(env_for(path, "s1"))
    assert fragment in message and str(path) in message
    assert cards_file_problem(str(path)) is not None


def test_cards_file_that_is_not_utf8_is_refused(tmp_path, env_for):
    path = tmp_path / "cards.yaml"
    path.write_bytes(b"cards: [\xff\xfe]\n")
    assert "UTF-8" in refused(env_for(path, "s1"))


def test_condition_more_than_one_worker(cards, env_for):
    assert "2 workers" in refused(env_for(cards, "s1"), workers=2)


def test_the_tenth_condition_a_schema_newer_than_the_code_is_in_the_database_check(pg_db, pg_server, cards, env_for):
    """Not duplicated here: `check_database` owns it, and `startup_check` calls it."""
    config = pg_db()
    check_database(config)  # migrates to head
    db = config.db_url.rsplit("/", 1)[1]
    pg_server.psql(db, "UPDATE coord_schema_version SET version = 999")
    env = env_for(cards, "s1", environ={"A2A_DB_URL": config.db_url, "A2A_DB_PASSWORD_FILE": config.db_password_file})
    with pytest.raises(SystemExit) as exc:
        startup_check(env)
    message = exc.value.code
    assert message.startswith("coordination: ") and "newer" in message and "\n" not in message


def test_the_database_error_is_one_line_too(cards, env_for, tmp_path):
    env = env_for(cards, "s1", environ={"A2A_DB_PASSWORD_FILE": str(tmp_path / "missing")})
    with pytest.raises(SystemExit) as exc:
        startup_check(env)
    assert exc.value.code.startswith("coordination: ") and "\n" not in exc.value.code


# the control: a valid configuration passes, and then the database is checked ---------------------------


@pytest.mark.parametrize("stage", ["s1", "s2", "s3"])
def test_a_valid_configuration_passes_and_reaches_the_database_check(cards, env_for, stage):
    recorder = Recorder()
    config = startup_check(env_for(cards, stage), check_db=recorder)
    assert isinstance(config, Config) and config.exposure_stage == stage
    assert recorder.configs == [config]


def test_the_public_hostname_is_allowed_in_allowed_hosts_at_s3(cards, env_for):
    startup_check(env_for(cards, "s3"), check_db=Recorder())  # PUBLIC_NAME is in server.allowed_hosts


def test_the_tailnet_name_is_not_the_public_hostname_at_s2(cards, env_for):
    startup_check(env_for(cards, "s2"), check_db=Recorder())  # TAILNET_NAME is in server.allowed_hosts


def test_custom_port_passes_s1_startup_and_keeps_pre_s3_public_hostname_check(cards, env_for):
    config = startup_check(env_for(cards, "s1", environ={"A2A_PORT": "8129"}), check_db=Recorder())
    assert config.allowed_hosts == ("127.0.0.1:8129", "localhost:8129")
    assert config.public_url == "http://127.0.0.1:8129"
    # Pre-s3 public hostname refusal still holds when a non-loopback public host is listed alongside a custom port
    bad = env_for(
        cards, "s2", environ={"A2A_PORT": "8129"}, public_url=f"https://{PUBLIC_NAME}", allowed_hosts=["127.0.0.1:8129", PUBLIC_NAME]
    )
    msg = refused(bad)
    assert "not allowed at" in msg or "public hostname" in msg


def test_a_card_with_a_valid_id_passes(tmp_path, env_for):
    path = tmp_path / "cards.yaml"
    path.write_text("cards:\n  - name: claude-code@box\n    description: x\n  - name: antigravity@mac\n")
    startup_check(env_for(path, "s1"), check_db=Recorder())


@pytest.mark.skipif(not (PLUGIN_DIR / "config/cards.yaml").is_file(), reason="the config is outside the build context")
def test_the_shipped_cards_file_passes():
    shipped = PLUGIN_DIR / "config" / "cards.yaml"
    assert cards_file_problem(str(shipped)) is None


@pytest.mark.skipif(not (PLUGIN_DIR / "config/config.json").is_file(), reason="the config is outside the build context")
def test_the_shipped_config_file_loads():
    """The repository's `config/config.json` (what a plain checkout mounts) is a valid defaults file."""
    config = Config.load({"A2A_CONFIG_FILE": str(PLUGIN_DIR / "config" / "config.json")})
    assert config.exposure_stage == "s1" and config.env == "dev"


def test_public_hostname_helper():
    assert public_hostname("https://a2a.example.org") == "a2a.example.org"
    assert public_hostname("https://a2a.example.org:8443/x") == "a2a.example.org"
    assert public_hostname(f"https://{TAILNET_NAME}") is None
    assert public_hostname("http://127.0.0.1:8120") is None
    assert public_hostname("http://localhost:8120") is None
    assert public_hostname("http://[::1]:8120") is None
    assert public_hostname("") is None


# the real process ------------------------------------------------------------------------------------


def run_server(env):
    return subprocess.run([sys.executable, "-m", "coordination"], env={"PATH": "/usr/bin:/bin", **env}, capture_output=True, text=True, timeout=60, check=False)


def test_the_process_exits_1_with_one_line_on_stderr(cards, tmp_path):
    path = write_config(tmp_path, {"server": {"cards_file": str(cards), "env": "prod"}})
    proc = run_server({"A2A_CONFIG_FILE": path})
    assert proc.returncode == 1
    lines = proc.stderr.strip().splitlines()
    assert len(lines) == 1 and lines[0].startswith("coordination: ") and "server.env" in lines[0]
    assert path in lines[0] and "a2a-coord config validate" in lines[0]
    assert proc.stdout == ""


def test_the_process_refuses_to_start_without_a_config_file(tmp_path):
    path = tmp_path / "absent.json"
    proc = run_server({"A2A_CONFIG_FILE": str(path)})
    assert proc.returncode == 1
    lines = proc.stderr.strip().splitlines()
    assert len(lines) == 1 and lines[0].startswith("coordination: ")
    assert str(path) in lines[0] and "is missing" in lines[0] and "a2a-coord config init" in lines[0]
    assert proc.stdout == ""


def test_the_process_refuses_to_start_with_an_invalid_config_file(tmp_path):
    path = tmp_path / "config.json"
    path.write_text("{ not json")
    proc = run_server({"A2A_CONFIG_FILE": str(path)})
    assert proc.returncode == 1
    lines = proc.stderr.strip().splitlines()
    assert len(lines) == 1 and lines[0].startswith("coordination: ")
    assert str(path) in lines[0] and "a2a-coord config validate" in lines[0]
    assert proc.stdout == ""
