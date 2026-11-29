"""S1-PG / S1-BKP exit tests that `test_backup_pg.py` does not make, on a real Postgres 17.

What this adds on top of that file (which covers a fresh role, one re-run, rotation, and a secret
scan of the runner's argv, the CLI output and the container log on the happy path):

- `init-dump-role` repeated on a FRESH role and on an EXISTING role that has drifted (superuser,
  no `pg_read_all_data`, another password): every run ends in the same state, the password set by
  an unchanged secret file keeps working, and a rotation rejects the old one (items 1 and 2);
- the dump secret stays out of the Postgres log when the statement that carries it FAILS (item 3):
  Postgres logs the failing statement by default, the SQL payload's `SET log_min_error_statement`
  is what stops that;
- the dump secret stays out of every process argument and environment of what the code really
  spawns: the real `subprocess_runner` (not a fake), and `backup.sh once`, watched by sampling the
  host process table and the Postgres container's process table while they run (item 3).
"""

from __future__ import annotations

import os
import shutil
import subprocess
import threading
import time
from pathlib import Path
from typing import Self

import pytest
from conftest import PG_USER
from test_backup_pg import (
    SCRIPT,
    _canary,
    _container_runner,
    _drop_dump_role,
    _install_container_pg_shims,
    _make_stack,
    _pg_logs,
    _psql_as_role,
)

from coordination.db_admin import (
    DUMP_ROLE,
    InitDumpRoleError,
    RunResult,
    init_dump_role,
    sql_literal,
)

HAS_PROC = Path("/proc/self/cmdline").is_file()

ROLE_STATE_SQL = (
    "SELECT rolcanlogin, rolsuper, rolcreatedb, rolcreaterole, rolreplication, "
    "pg_has_role('dump_ro', 'pg_read_all_data', 'USAGE'), "
    "(SELECT count(*) FROM pg_auth_members m JOIN pg_roles g ON g.oid = m.roleid "
    " WHERE g.rolname = 'pg_read_all_data' AND m.member = r.oid) "
    "FROM pg_roles r WHERE rolname = 'dump_ro'"
)
EXPECTED_ROLE_STATE = "t|f|f|f|f|t|1"  # login, no privileges of its own, read-all-data granted once


class ArgvWatch:
    """Samples process arguments while it runs and records any that contain a needle.

    Two views: the host process table (`/proc/*/cmdline`, where the `docker` client processes and
    the scripts live; Linux only) and the process table inside the Postgres container, read with
    repeated `docker exec`. A hit is recorded as a place and a pid, never as the argument itself.
    """

    def __init__(self, needles: list[str], container: str) -> None:
        self._needles = needles
        self._container = container
        self._stop = threading.Event()
        self._threads: list[threading.Thread] = []
        self.hits: list[str] = []
        self.host_samples = 0
        self.container_samples = 0

    def _hit(self, place: str) -> None:
        if place not in self.hits:
            self.hits.append(place)

    def _scan_host(self) -> None:
        wanted = [n.encode() for n in self._needles]
        while not self._stop.is_set():
            for entry in os.scandir("/proc"):
                if not entry.name.isdigit():
                    continue
                try:
                    data = Path(entry.path, "cmdline").read_bytes()
                except OSError:
                    continue
                if any(w in data for w in wanted):
                    self._hit(f"host pid {entry.name}")
            self.host_samples += 1
            time.sleep(0.002)

    def _scan_container(self) -> None:
        script = "cat /proc/[0-9]*/cmdline 2>/dev/null | tr '\\000' ' '"
        while not self._stop.is_set():
            proc = subprocess.run(
                ["docker", "exec", self._container, "sh", "-c", script],
                capture_output=True, text=True, check=False, timeout=30,
            )  # fmt: skip
            if any(n in proc.stdout for n in self._needles):
                self._hit("container")
            self.container_samples += 1

    def __enter__(self) -> Self:
        targets = [self._scan_container] + ([self._scan_host] if HAS_PROC else [])
        self._threads = [threading.Thread(target=t, daemon=True) for t in targets]
        for t in self._threads:
            t.start()
        return self

    def __exit__(self, *exc: object) -> None:
        self._stop.set()
        for t in self._threads:
            t.join(timeout=30)


@pytest.fixture
def scratch_db(pg_server):
    name = pg_server.create_database()
    _drop_dump_role(pg_server)
    try:
        yield name
    finally:
        _drop_dump_role(pg_server)
        pg_server.drop_database(name)


def role_state(pg_server, database: str) -> str:
    return pg_server.psql(database, ROLE_STATE_SQL)


def seen_in_logs(pg_server, secret: str) -> bool:
    """True if the Postgres log holds the secret in any form it could be logged in: as is, as the
    body of a SQL literal (a single quote doubled, which is how a failing `ALTER ROLE` statement
    is logged), or its random tail alone."""
    logs = _pg_logs(pg_server)
    return any(form in logs for form in (secret, sql_literal(secret)[1:-1], secret.rsplit("-", 1)[1]))


# --- items 1 and 2: idempotent on a fresh role and on an existing one; rotation ------------------


@pytest.mark.parametrize("start", ["fresh", "existing_and_drifted"])
def test_init_dump_role_ends_in_one_state_on_every_run_and_rotation_rejects_the_old_password(
    pg_server, scratch_db, tmp_path, start
):
    db = scratch_db
    first_pw, rotated_pw = _canary("first"), _canary("rotated")
    secrets_dir, pw_file, compose = _make_stack(tmp_path, first_pw)
    if start == "existing_and_drifted":
        # Left over from an older install: privileged, nothing granted, a password nobody has.
        pg_server.psql(
            db,
            "CREATE ROLE dump_ro LOGIN SUPERUSER CREATEDB CREATEROLE REPLICATION PASSWORD 'drifted-old-password'",
        )
        assert role_state(pg_server, db) == "t|t|t|t|t|t|0"  # superuser passes the role check; no membership row
    else:
        assert role_state(pg_server, db) == ""  # no such role yet

    def run_once() -> str:
        return init_dump_role(
            compose_file=compose, project="p", secrets_dir=secrets_dir, environ={},
            runner=_container_runner(pg_server, db),
        )  # fmt: skip

    lines = []
    for _ in range(3):  # the same secret file three times: same outcome, no error, same password
        lines.append(run_once())
        assert role_state(pg_server, db) == EXPECTED_ROLE_STATE
        ok = _psql_as_role(pg_server, db, DUMP_ROLE, first_pw, "SELECT 1")
        assert ok.returncode == 0, ok.stderr
    assert lines[0] == lines[1] == lines[2]
    if start == "existing_and_drifted":
        assert _psql_as_role(pg_server, db, DUMP_ROLE, "drifted-old-password", "SELECT 1").returncode != 0

    # Rotation is the only thing that changes the password.
    pw_file.write_text(rotated_pw + "\n")
    run_once()
    assert _psql_as_role(pg_server, db, DUMP_ROLE, first_pw, "SELECT 1").returncode != 0
    assert _psql_as_role(pg_server, db, DUMP_ROLE, rotated_pw, "SELECT 1").returncode == 0
    run_once()  # and the rotated state is just as repeatable
    assert role_state(pg_server, db) == EXPECTED_ROLE_STATE
    assert _psql_as_role(pg_server, db, DUMP_ROLE, rotated_pw, "SELECT 1").returncode == 0
    # read-only stays read-only after all of that
    denied = _psql_as_role(pg_server, db, DUMP_ROLE, rotated_pw, "CREATE TABLE nope (x int)")
    assert denied.returncode != 0 and "permission denied" in denied.stderr


# --- item 3: the secret is not in the log when the statement that carries it fails ----------------


def test_the_secret_is_not_in_the_postgres_log_when_the_password_statement_fails(pg_server, scratch_db, tmp_path):
    """A read-only transaction makes `ALTER ROLE ... PASSWORD '<secret>'` fail. Postgres logs a
    failing statement at the default `log_min_error_statement = error`; only the SET in the SQL
    payload keeps the literal out of the log."""
    db = scratch_db
    secret = _canary("failing")
    secrets_dir, _, compose = _make_stack(tmp_path, secret)
    pg_server.psql(db, "CREATE ROLE dump_ro LOGIN")  # exists, so the DO block skips CREATE and ALTER is next

    def read_only_runner(argv, stdin, env):
        # PGOPTIONS reaches the new connection: every transaction of the run is read-only.
        proc = subprocess.run(
            ["docker", "exec", "-i", "-e", "PGPASSWORD", "-e", "PGOPTIONS", pg_server.name, "psql", "-h", "127.0.0.1",
             "-U", PG_USER, "-d", db, "-X", "-q", "-v", "ON_ERROR_STOP=1"],
            input=stdin, capture_output=True, text=True, check=False, timeout=30,
            env={**os.environ, "PGPASSWORD": pg_server.password, "PGOPTIONS": "-c default_transaction_read_only=on"},
        )  # fmt: skip

        return RunResult(proc.returncode, proc.stdout, proc.stderr)

    with pytest.raises(InitDumpRoleError) as failed:
        init_dump_role(compose_file=compose, project="p", secrets_dir=secrets_dir, environ={}, runner=read_only_runner)
    message = str(failed.value)
    logs = _pg_logs(pg_server)
    assert "read-only transaction" in message  # it failed where intended, at the ALTER ROLE
    assert "read-only transaction" in logs  # and the server logged the failure (the scan has something to scan)
    assert secret not in message
    assert not seen_in_logs(pg_server, secret)
    assert "STATEMENT:  ALTER ROLE dump_ro" not in logs  # not even the statement without its literal


# --- item 3: process arguments and environments of what the code really spawns --------------------


def test_the_watch_sees_a_secret_that_is_in_a_process_argument(pg_server):
    """Positive control: the same watch finds a canary that IS in an argv, on the host and in the container."""
    canary = _canary("visible")
    with ArgvWatch([canary], pg_server.name) as watch:
        host = subprocess.Popen(["sh", "-c", "sleep 2; :", "_", canary]) if HAS_PROC else None
        inside = subprocess.Popen(["docker", "exec", pg_server.name, "sh", "-c", "sleep 2; :", "_", canary])
        try:
            deadline = time.monotonic() + 10
            while time.monotonic() < deadline and not (
                any(h.startswith("container") for h in watch.hits)
                and (not HAS_PROC or any(h.startswith("host") for h in watch.hits))
            ):
                time.sleep(0.05)
        finally:
            for p in (host, inside):
                if p is not None:
                    p.kill()
                    p.wait()
    assert any(h.startswith("container") for h in watch.hits)
    if HAS_PROC:
        assert any(h.startswith("host") for h in watch.hits)


def _docker_shim(fakebin: Path, log_dir: Path, container: str, database: str) -> None:
    """A `docker` that records its argv and environment, then runs the SQL on stdin with psql in the
    test container (instead of `docker compose exec`, which needs the compose project)."""
    real = shutil.which("docker")
    assert real is not None
    fakebin.mkdir(parents=True, exist_ok=True)
    log_dir.mkdir(parents=True, exist_ok=True)
    shim = fakebin / "docker"
    shim.write_text(
        "#!/bin/sh\n"
        f'printf "%s\\n" "$@" >> "{log_dir}/docker.argv"\n'
        f'env | grep -v "^PGPASSWORD=" >> "{log_dir}/docker.env"\n'
        f'exec "{real}" exec -i -e PGPASSWORD "{container}" psql -h 127.0.0.1 -U {PG_USER} '
        f'-d "${{TEST_DB:-{database}}}" -X -q -v ON_ERROR_STOP=1\n'
    )
    shim.chmod(0o755)


def test_the_real_subprocess_runner_puts_the_secret_in_no_argv_no_environment_no_message(
    pg_server, scratch_db, tmp_path, capsys
):
    db = scratch_db
    secret = _canary("spawned")
    secrets_dir, _, compose = _make_stack(tmp_path, secret)
    fakebin, logs = tmp_path / "fakebin", tmp_path / "shimlog"
    _docker_shim(fakebin, logs, pg_server.name, db)
    environ = {**os.environ, "PATH": f"{fakebin}:{os.environ['PATH']}", "PGPASSWORD": pg_server.password}

    with ArgvWatch([secret], pg_server.name) as watch:
        line = init_dump_role(compose_file=compose, project="p", secrets_dir=secrets_dir, environ=environ)
        # and a failing run through the same real runner: the database does not exist
        with pytest.raises(InitDumpRoleError) as failed:
            init_dump_role(
                compose_file=compose, project="p", secrets_dir=secrets_dir, environ={**environ, "TEST_DB": "no_such_db"}
            )

    argv = (logs / "docker.argv").read_text()
    env = (logs / "docker.env").read_text()
    assert "compose" in argv and "exec" in argv and "-T" in argv  # the shim really was what ran
    assert "A2A_SECRETS_DIR" in env
    assert _psql_as_role(pg_server, db, DUMP_ROLE, secret, "SELECT 1").returncode == 0  # and the SQL arrived on stdin
    assert secret not in argv and secret not in env
    assert secret not in line and secret not in str(failed.value)
    out = capsys.readouterr()
    assert secret not in out.out + out.err
    assert "does not exist" in str(failed.value)
    assert watch.hits == [], f"the secret was seen in a process argument: {watch.hits}"
    assert watch.container_samples > 0 and (watch.host_samples > 0 or not HAS_PROC)
    assert not seen_in_logs(pg_server, secret)


def test_backup_script_run_shows_the_secret_in_no_process_argument_and_no_container_inspect(
    pg_server, scratch_db, tmp_path
):
    if not SCRIPT.is_file():
        pytest.skip(f"missing {SCRIPT}")
    db = scratch_db
    secret = _canary("sidecar")
    secrets_dir, pw_file, compose = _make_stack(tmp_path, secret)
    dirs = {k: tmp_path / k for k in ("dumps", "state", "tmp", "fakebin", "log")}
    for p in dirs.values():
        p.mkdir()
    _install_container_pg_shims(dirs["fakebin"], pg_server.name, dirs["log"])
    init_dump_role(
        compose_file=compose, project="p", secrets_dir=secrets_dir, environ={}, runner=_container_runner(pg_server, db)
    )
    env = {
        "PATH": f"{dirs['fakebin']}:{os.environ['PATH']}",
        "BACKUP_DIR": str(dirs["dumps"]),
        "BACKUP_STATE_DIR": str(dirs["state"]),
        "BACKUP_TMP": str(dirs["tmp"]),
        "PG_DUMP_PASSWORD_FILE": str(pw_file),
        "PGHOST": "127.0.0.1",
        "PGPORT": "5432",
        "PGDATABASE": db,
        "PGUSER": DUMP_ROLE,
    }
    with ArgvWatch([secret], pg_server.name) as watch:
        proc = subprocess.run(["sh", str(SCRIPT), "once"], env=env, capture_output=True, text=True, timeout=120, check=False)
    assert proc.returncode == 0, proc.stderr
    assert len(list(dirs["dumps"].iterdir())) == 1  # a real dump was made, so the whole script ran
    assert watch.hits == [], f"the secret was seen in a process argument: {watch.hits}"
    assert watch.container_samples > 0 and (watch.host_samples > 0 or not HAS_PROC)

    inspect = subprocess.run(["docker", "inspect", pg_server.name], capture_output=True, text=True, check=True, timeout=30)
    assert secret not in inspect.stdout  # the dump secret is not in the Postgres container's configuration
    assert secret not in proc.stdout + proc.stderr
    assert not seen_in_logs(pg_server, secret)
