"""Checks over docker-compose.yml (S1-PG). The file lives in the plugin root, outside the Docker
build context, so these tests skip inside the image build and run on the dev box.

`test_running_image_matches` also needs a running stack: set A2A_INSPECT_PROJECT to the compose
project name (the acceptance run does) and it compares `docker inspect` with the pin.
"""

import json
import os
import re
import shutil
import subprocess
from pathlib import Path

import pytest
import yaml

_ROOT = Path(__file__).resolve().parents  # tests, servers/coordination, servers, plugin root
COMPOSE = (_ROOT[3] if len(_ROOT) > 3 else Path("/nonexistent")) / "docker-compose.yml"
PINNED = "postgres:17.11-alpine@sha256:3540c0362c809df084ffac0ae69fe794515f9de92692f02178bcdce0ef0302ac"

pytestmark = pytest.mark.skipif(not COMPOSE.is_file(), reason="compose file is outside the build context")


@pytest.fixture(scope="module")
def compose():
    return yaml.safe_load(COMPOSE.read_text())


def test_postgres_image_is_the_recorded_exact_tag_and_digest(compose):
    image = compose["services"]["postgres"]["image"]
    assert image == PINNED
    assert re.fullmatch(r"postgres:\d+\.\d+(\.\d+)?-alpine@sha256:[0-9a-f]{64}", image)
    assert ":latest" not in image and not re.search(r"postgres:\d+(-alpine)?(@|$)", image)


def test_no_published_port_for_postgres(compose):
    pg = compose["services"]["postgres"]
    assert "ports" not in pg and "network_mode" not in pg
    # the only published port in the file is the server's, on host loopback
    published = [p for s in compose["services"].values() for p in s.get("ports", [])]
    assert all(p.startswith("127.0.0.1:") for p in published)


def test_password_comes_from_secret_files_outside_the_repo(compose):
    for name, secret in compose["secrets"].items():
        assert set(secret) == {"file"}, name
        path = secret["file"]
        if name == "a2a_key_pepper":  # optional (S-d): a host path the user names, else an empty /dev/null
            assert path == "${A2A_KEY_PEPPER_SECRET_FILE:-/dev/null}"
            continue
        assert path.startswith("${A2A_SECRETS_DIR:-${HOME}/.config/a2a-coord/secrets}/")
        assert not path.startswith((".", "./", "secrets/"))
    assert set(compose["secrets"]) == {"a2a_db_password", "a2a_key_pepper", "pg_dump_password"}
    assert compose["services"]["postgres"]["secrets"] == ["a2a_db_password"]  # Postgres never sees the pepper
    assert compose["services"]["coordination"]["secrets"] == ["a2a_db_password", "a2a_key_pepper"]
    assert "a2a_key_pepper" not in compose["services"]["dump"]["secrets"]
    assert compose["services"]["dump"]["secrets"] == ["pg_dump_password"]  # the sidecar holds only its own


def test_no_password_in_environment_and_no_trust(compose):
    pg_env = compose["services"]["postgres"]["environment"]
    srv_env = compose["services"]["coordination"]["environment"]
    assert pg_env["POSTGRES_PASSWORD_FILE"] == "/run/secrets/a2a_db_password"
    assert srv_env["A2A_DB_PASSWORD_FILE"] == "/run/secrets/a2a_db_password"
    for env in (pg_env, srv_env):
        for key in env:
            assert not (re.search(r"PASSWORD|SECRET|PASS$", key) and not key.endswith("_FILE")), key
    assert "POSTGRES_HOST_AUTH_METHOD" not in pg_env
    args = pg_env["POSTGRES_INITDB_ARGS"]
    assert "--auth-local=scram-sha-256" in args and "--auth-host=scram-sha-256" in args
    assert "trust" not in json.dumps(pg_env)
    assert not re.search(r"://[^@/\s]*:[^@/\s]*@", srv_env["A2A_DB_URL"]), "A2A_DB_URL must carry no password"


def test_server_waits_for_a_healthy_database(compose):
    assert compose["services"]["coordination"]["depends_on"]["postgres"] == {"condition": "service_healthy"}
    hc = compose["services"]["postgres"]["healthcheck"]
    assert "pg_isready" in hc["test"][1] and "-U coordination" in hc["test"][1] and "-d coordination" in hc["test"][1]


def test_data_is_on_a_named_volume(compose):
    assert compose["services"]["postgres"]["volumes"] == ["a2a-pgdata:/var/lib/postgresql/data"]
    assert "a2a-pgdata" in compose["volumes"]


def test_dump_secret_is_not_wired_into_postgres_or_the_server(compose):
    for svc in ("postgres", "coordination"):
        body = json.dumps(compose["services"][svc])
        assert "pg_dump_password" not in body and "dump_ro" not in body
    assert "pg_dump_password" in json.dumps(compose["services"]["dump"])


def test_server_wiring(compose):
    srv = compose["services"]["coordination"]
    assert srv["environment"]["A2A_DB_URL"].startswith("${A2A_DB_URL:-postgresql+asyncpg://coordination@postgres:5432/")
    assert srv["read_only"] is True and srv["cap_drop"] == ["ALL"]


def test_dump_sidecar_is_in_the_backup_profile_only(compose):
    dump = compose["services"]["dump"]
    assert dump["profiles"] == ["backup"]
    for name, svc in compose["services"].items():
        if name != "dump":
            assert "profiles" not in svc, f"{name} must start by default"


def test_dump_sidecar_wiring(compose):
    dump = compose["services"]["dump"]
    assert "ports" not in dump and "network_mode" not in dump  # no published port
    assert dump["read_only"] is True and dump["cap_drop"] == ["ALL"]
    assert dump["security_opt"] == ["no-new-privileges:true"]
    assert dump["tmpfs"] == ["/tmp"]
    assert dump["user"] == "${A2A_UID:-10001}:${A2A_GID:-10001}"
    assert dump["command"] == ["loop"]
    assert dump["depends_on"]["postgres"] == {"condition": "service_healthy"}
    env = dump["environment"]
    assert (env["PGHOST"], env["PGDATABASE"], env["PGUSER"]) == ("postgres", "coordination", "dump_ro")
    assert env["PG_DUMP_PASSWORD_FILE"] == "/run/secrets/pg_dump_password"
    for key in env:  # no secret value in the environment, only the path of the file
        assert not (re.search(r"PASSWORD|SECRET|PASS$", key) and not key.endswith("_FILE")), key
    assert "PGPASSWORD" not in env and "PGPASSFILE" not in env
    assert dump["volumes"] == [
        "${A2A_DUMP_DIR:-${HOME}/.local/share/a2a-coord/dumps}:/dumps",
        "a2a-backup-state:/state",
    ]  # fmt: skip
    assert re.fullmatch(r"coordination-backup:local", dump["image"])
    assert dump["build"] == "./servers/backup"


def test_dump_secret_file_is_outside_the_repo(compose):
    path = compose["secrets"]["pg_dump_password"]["file"]
    assert path == "${A2A_SECRETS_DIR:-${HOME}/.config/a2a-coord/secrets}/pg_dump_password"


def test_server_mounts_last_ok_read_only(compose):
    srv = compose["services"]["coordination"]
    assert "a2a-backup-state:/var/lib/a2a-backup:ro" in srv["volumes"]
    assert srv["environment"]["A2A_DUMP_LAST_OK_FILE"] == "/var/lib/a2a-backup/last_ok"
    assert "a2a-backup-state" in compose["volumes"]
    # the dump directory itself is not mounted into the server
    assert not any("/dumps" in v for v in srv["volumes"])


def test_sidecar_image_base_is_pinned_by_tag_and_digest():
    dockerfile = (COMPOSE.parent / "servers" / "backup" / "Dockerfile").read_text()
    froms = re.findall(r"^FROM\s+(\S+)", dockerfile, flags=re.M)
    assert len(froms) == 1
    assert re.fullmatch(r"alpine:\d+\.\d+\.\d+@sha256:[0-9a-f]{64}", froms[0]), froms[0]
    assert "postgresql17-client" in dockerfile  # the major matches the server (17)


@pytest.mark.skipif(not shutil.which("docker"), reason="needs docker")
def test_default_up_does_not_include_or_need_the_sidecar(tmp_path):
    """`docker compose config` with an empty secrets directory (no pg_dump_password file) succeeds,
    and lists the sidecar only with the backup profile."""
    env = {**os.environ, "A2A_SECRETS_DIR": str(tmp_path), "COMPOSE_PROFILES": ""}
    base = ["docker", "compose", "-f", str(COMPOSE)]
    plain = subprocess.run([*base, "config", "--services"], capture_output=True, text=True, env=env)
    assert plain.returncode == 0, plain.stderr
    assert sorted(plain.stdout.split()) == ["coordination", "postgres"]
    with_profile = subprocess.run([*base, "--profile", "backup", "config", "--services"], capture_output=True, text=True, env=env)
    assert sorted(with_profile.stdout.split()) == ["coordination", "dump", "postgres"]


def test_compose_declares_port_config_file_and_optional_pepper(compose):
    srv_env = compose["services"]["coordination"]["environment"]
    assert srv_env["A2A_PORT"] == "${A2A_PORT:-8120}"
    assert srv_env["A2A_CONFIG_FILE"] == "/config/config.json"
    assert srv_env["A2A_KEY_PEPPER"] == "${A2A_KEY_PEPPER:-}"  # deprecated for one release (S-d)
    assert srv_env["A2A_KEY_PEPPER_FILE"] == "/run/secrets/a2a_key_pepper"


def test_compose_passes_only_bootstrap_environment_to_the_server(compose):
    """The server takes its settings from config.json, so the service environment holds bootstrap variables only
    (docs/specs/config.md section 8.2): no tunable, no `A2A_ENV`, `A2A_EXPOSURE_STAGE`, `A2A_ALLOWED_HOSTS`, ..."""
    from coordination import configfile

    bootstrap = {b["env"] for b in configfile.schema().raw["bootstrap_env"]}
    srv_env = compose["services"]["coordination"]["environment"]
    assert set(srv_env) <= bootstrap, sorted(set(srv_env) - bootstrap)
    for gone in ("A2A_ENV", "A2A_EXPOSURE_STAGE", "A2A_ALLOW_WRITES", "A2A_ALLOWED_HOSTS", "A2A_PUBLIC_URL", "A2A_DEPLOY_HOST"):
        assert gone not in srv_env


def test_compose_mounts_the_config_directory_read_only_and_never_its_parent(compose):
    volumes = compose["services"]["coordination"]["volumes"]
    assert "${A2A_CONFIG_DIR:-./config}:/config:ro" in volumes
    mounts = [v.split(":")[0] for v in volumes]
    # the parent of the config directory holds keys/ and secrets/: it is never mounted into the server
    assert not any(m.rstrip("/").endswith(("a2a-coord", "a2a-coord/")) or m in ("${HOME}/.config", "${HOME}/.config/a2a-coord") for m in mounts)


@pytest.mark.skipif(not shutil.which("docker"), reason="needs docker")
def test_compose_resolves_custom_port_config_dir_and_optional_pepper(tmp_path):
    base_env = {k: v for k, v in os.environ.items() if not k.startswith("A2A_")}
    base_env["A2A_SECRETS_DIR"] = str(tmp_path)
    base_env["COMPOSE_PROFILES"] = ""
    cmd = ["docker", "compose", "-f", str(COMPOSE), "config", "--format", "json"]

    custom = subprocess.run(cmd, capture_output=True, text=True, env={**base_env, "A2A_PORT": "8129"}, check=False)
    assert custom.returncode == 0, custom.stderr
    service = json.loads(custom.stdout)["services"]["coordination"]
    custom_env = service["environment"]
    assert custom_env["A2A_PORT"] == "8129"
    assert custom_env["A2A_CONFIG_FILE"] == "/config/config.json"
    assert custom_env["A2A_KEY_PEPPER"] == ""
    # what used to be derived from the port is derived by the server now (Config.from_data), not by compose
    assert "A2A_ALLOWED_HOSTS" not in custom_env and "A2A_PUBLIC_URL" not in custom_env
    config_mount = next(v for v in service["volumes"] if v["target"] == "/config")
    assert config_mount["read_only"] is True and config_mount["source"].endswith("/config")  # the default ./config

    config_dir = tmp_path / "cfgdir"
    config_dir.mkdir()
    peppered = subprocess.run(
        cmd,
        capture_output=True,
        text=True,
        env={
            **base_env, "A2A_PORT": "8129", "A2A_CONFIG_DIR": str(config_dir),
            "A2A_ALLOWED_HOSTS": "box.ts.net", "A2A_KEY_PEPPER": "pepper-canary-1234",
        },
        check=False,
    )  # fmt: skip
    assert peppered.returncode == 0, peppered.stderr
    pep = json.loads(peppered.stdout)["services"]["coordination"]
    assert pep["environment"]["A2A_KEY_PEPPER"] == "pepper-canary-1234"
    assert "A2A_ALLOWED_HOSTS" not in pep["environment"]  # a tunable in the shell never reaches the server
    mount = next(v for v in pep["volumes"] if v["target"] == "/config")
    assert mount["source"] == str(config_dir) and mount["read_only"] is True


@pytest.mark.skipif(not os.environ.get("A2A_INSPECT_PROJECT"), reason="needs a running stack")
def test_running_image_matches():
    project = os.environ["A2A_INSPECT_PROJECT"]
    ids = subprocess.run(
        ["docker", "ps", "-q", "--filter", f"label=com.docker.compose.project={project}",
         "--filter", "label=com.docker.compose.service=postgres"],
        capture_output=True, text=True, check=True,
    ).stdout.split()  # fmt: skip
    assert len(ids) == 1
    info = json.loads(subprocess.run(["docker", "inspect", ids[0]], capture_output=True, text=True, check=True).stdout)[0]
    assert info["Config"]["Image"] == PINNED
    image = json.loads(subprocess.run(["docker", "image", "inspect", info["Image"]], capture_output=True, text=True, check=True).stdout)[0]
    assert PINNED.split("@")[1] in image["RepoDigests"][0] or PINNED.split("@")[1] in json.dumps(image["RepoDigests"])
    assert "latest" not in info["Config"]["Image"]
    assert not info["NetworkSettings"]["Ports"] or all(v is None for v in info["NetworkSettings"]["Ports"].values())
