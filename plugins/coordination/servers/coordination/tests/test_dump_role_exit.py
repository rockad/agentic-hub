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

Scope note: the tasklist item says "a fresh and an existing volume". These tests exercise a fresh
and an existing ROLE on one Postgres server (the command acts on roles, in a database that is
there); none of them initialises a new data volume.
"""

from __future__ import annotations

import os
import shlex
import shutil
import subprocess
import threading
import time
import urllib.parse
from pathlib import Path
from typing import Self

import pytest
from conftest import PG_USER, _unavailable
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


def exact_forms(secret: str) -> dict[str, str]:
    """The exact encodings of a secret, by name (no random tail)."""
    return {
        "raw": secret,
        "sql_literal": sql_literal(secret)[1:-1],
        "url_encoded": urllib.parse.quote(secret, safe=""),
        "pgpass_escaped": secret.replace("\\", "\\\\").replace(":", "\\:"),
        "shell_quoted": shlex.quote(secret),
    }


def secret_forms(secret: str) -> list[str]:
    r"""Every form a secret could reach a log, an argv or an environment in.

    A scan for the raw value alone misses an encoded one: the canary holds `'`, `\`, `:` and `$`,
    so a URI (`postgresql://dump_ro:<url-encoded>@host/db`), a pgpass line (`\:` and `\\`), a SQL
    literal (`''`) and a shell word (`'"'"'`) are each a different string. The random hex tail has
    none of those characters, so it matches every one of them: production scans use all the exact
    forms and the tail. The positive controls pass ONE exact form as the needle, tail disabled, so
    each encoding is shown detectable on its own.
    """
    return [*exact_forms(secret).values(), secret.rsplit("-", 1)[1]]


def contains_secret(text: str, secret: str, forms: list[str] | None = None) -> bool:
    return any(form in text for form in (secret_forms(secret) if forms is None else forms))


class ArgvWatch:
    """Samples process arguments while it runs and records any that contain a form of a secret.

    Two views: the host process table (`/proc/*/cmdline`, where the `docker` client processes and
    the scripts live; Linux only) and the process table inside the Postgres container, read with
    repeated `docker exec`. A hit is recorded as a place and a pid, never as the argument itself.

    Reach, measured: the host scan samples about every 2 ms and caught a 10 ms and a 50 ms process
    every time, but missed a 1 ms process every time, so a process that lives under about 10 ms is
    out of its reach. The container scan takes a `docker exec` per sample (100 ms or more) and only
    sees what lives that long. A sampler that errors (a `docker exec` that times out or fails, a
    thread that dies) is recorded in `errors`, and `assert_clean` fails on it.
    """

    def __init__(self, secrets: list[str], container: str, *, needles: list[str] | None = None) -> None:
        """`needles` replaces the forms derived from `secrets` (a positive control passes one)."""
        self._needles = needles if needles is not None else [f for s in secrets for f in secret_forms(s)]
        self._container = container
        self._stop = threading.Event()
        self._threads: list[threading.Thread] = []
        self.hits: list[str] = []
        self.errors: list[str] = []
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
            if proc.returncode != 0:
                self.errors.append(f"container sample exited {proc.returncode}")
                return
            if any(n in proc.stdout for n in self._needles):
                self._hit("container")
            self.container_samples += 1

    def _guarded(self, scan: object) -> None:
        try:
            scan()  # type: ignore[operator]
        except Exception as exc:  # noqa: BLE001 - a dead sampler must fail the test, not vanish
            self.errors.append(f"{getattr(scan, '__name__', 'scan')}: {type(exc).__name__}")

    def __enter__(self) -> Self:
        targets = [self._scan_container] + ([self._scan_host] if HAS_PROC else [])
        self._threads = [threading.Thread(target=self._guarded, args=(t,), daemon=True) for t in targets]
        for t in self._threads:
            t.start()
        return self

    def __exit__(self, *exc: object) -> None:
        self._stop.set()
        for t in self._threads:
            t.join(timeout=60)
            if t.is_alive():
                self.errors.append("a sampler thread did not stop")

    def assert_clean(self) -> None:
        """No hit, no sampler error, and both views really sampled."""
        assert self.errors == [], f"the argv sampler failed: {self.errors}"
        assert self.hits == [], f"the secret was seen in a process argument: {self.hits}"
        assert self.container_samples > 0
        assert self.host_samples > 0 or not HAS_PROC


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
    """True if the Postgres log holds the secret in any of its forms (`secret_forms`); the SQL
    literal form (a quote doubled) is how a failing `ALTER ROLE` statement is logged."""
    return contains_secret(_pg_logs(pg_server), secret)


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
    # It failed where intended: at the ALTER ROLE, not at an earlier statement (an unconditional
    # CREATE ROLE would fail first with "cannot execute CREATE ROLE in a read-only transaction").
    assert "cannot execute ALTER ROLE in a read-only transaction" in message
    assert "read-only transaction" in logs  # and the server logged the failure (the scan has something to scan)
    assert not contains_secret(message, secret)
    assert not seen_in_logs(pg_server, secret)
    assert "STATEMENT:  ALTER ROLE dump_ro" not in logs  # not even the statement without its literal


@pytest.mark.parametrize(
    "setting",
    ["log_statement = 'all'", "log_min_duration_statement = 0"],
    ids=["log_statement_all", "log_min_duration_0"],
)
def test_the_secret_is_not_in_the_postgres_log_of_a_successful_run_on_a_server_that_logs_statements(
    pg_server, scratch_db, tmp_path, setting
):
    """The SQL payload starts with `SET log_statement = 'none'` and `SET log_min_duration_statement
    = -1`. They only matter on a server that is configured to log statements, which the test
    server is not, so the database is configured to log every statement (or every duration with
    its statement) first. A control statement shows the setting took effect."""
    db = scratch_db
    pg_server.psql("postgres", f'ALTER DATABASE "{db}" SET {setting}')
    secret = _canary("logged")
    secrets_dir, _, compose = _make_stack(tmp_path, secret)
    already_logged = len(_pg_logs(pg_server))  # the container log is shared by the whole session
    control = "SELECT 'logged-control-" + os.urandom(6).hex() + "'"
    pg_server.psql(db, control)
    init_dump_role(
        compose_file=compose, project="p", secrets_dir=secrets_dir, environ={}, runner=_container_runner(pg_server, db)
    )
    logs = _pg_logs(pg_server)[already_logged:]
    assert control in logs  # the server really logs this database's statements
    assert "ALTER ROLE" not in logs  # and the payload's statements are not among them
    assert not contains_secret(logs, secret)
    assert _psql_as_role(pg_server, db, DUMP_ROLE, secret, "SELECT 1").returncode == 0  # the run did its job


# --- item 3: process arguments and environments of what the code really spawns --------------------


#: How each exact form of the secret shows up in an argv (the form is the needle, nothing else is).
ARGV_WRAPPERS = {
    "raw": lambda form: form,
    "sql_literal": lambda form: f"ALTER ROLE dump_ro PASSWORD '{form}'",
    "url_encoded": lambda form: f"postgresql://dump_ro:{form}@127.0.0.1/db",
    "pgpass_escaped": lambda form: f"127.0.0.1:5432:db:dump_ro:{form}",
    "shell_quoted": lambda form: form,
}


@pytest.mark.parametrize("encoding", list(ARGV_WRAPPERS))
def test_the_watch_sees_each_exact_form_of_a_secret_in_a_process_argument_on_its_own(pg_server, encoding):
    """Positive control, one form at a time: the watch's ONLY needle is that one exact form (the
    random tail is not a needle here), and it finds it in an argv on the host and in the container.
    A scan for the raw value alone missed the URL-encoded form (a short process whose argv held
    `postgresql://dump_ro:<url-encoded>@...` kept the test green)."""
    canary = _canary("visible")
    form = exact_forms(canary)[encoding]
    argument = ARGV_WRAPPERS[encoding](form)
    with ArgvWatch([canary], pg_server.name, needles=[form]) as watch:
        host = subprocess.Popen(["sh", "-c", "sleep 2; :", "_", argument]) if HAS_PROC else None
        inside = subprocess.Popen(["docker", "exec", pg_server.name, "sh", "-c", "sleep 2; :", "_", argument])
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
    assert watch.errors == []
    assert any(h.startswith("container") for h in watch.hits)
    if HAS_PROC:
        assert any(h.startswith("host") for h in watch.hits)


@pytest.mark.skipif(not HAS_PROC, reason="needs /proc")
def test_the_watch_sees_a_20_ms_process_but_not_a_1_ms_one_is_out_of_its_reach(pg_server):
    """Positive control for a short-lived process: spawn 20 ms processes until the host scan has
    caught one. The reach is stated, not hidden: a process under about 10 ms is missed (a 1 ms one
    was missed 8 of 8 times when measured), so the shim logs of the other tests stay the check for
    those."""
    canary = _canary("brief")
    url_form = exact_forms(canary)["url_encoded"]
    with ArgvWatch([canary], pg_server.name, needles=[url_form]) as watch:
        deadline = time.monotonic() + 20
        while time.monotonic() < deadline and not any(h.startswith("host") for h in watch.hits):
            subprocess.run(["sh", "-c", "sleep 0.02; :", "_", url_form], check=True)
    assert watch.errors == []
    assert any(h.startswith("host") for h in watch.hits)


def _sed_bre_escape(text: str) -> str:
    return "".join("\\" + ch if ch in r"\[]^$.*/" else ch for ch in text)


def _docker_shim(fakebin: Path, log_dir: Path, container: str, database: str, server_password: str) -> None:
    """A `docker` that records its argv and environment, then runs the SQL on stdin with psql in the
    test container (instead of `docker compose exec`, which needs the compose project)."""
    real = shutil.which("docker")
    assert real is not None
    fakebin.mkdir(parents=True, exist_ok=True)
    log_dir.mkdir(parents=True, exist_ok=True)
    shim = fakebin / "docker"
    expected_pw = _sed_bre_escape(server_password)
    shim.write_text(
        "#!/bin/sh\n"
        f'printf "%s\\n" "$@" >> "{log_dir}/docker.argv"\n'
        # Bake the test server's known password into the pattern at shim creation (never live
        # $PGPASSWORD): a leak of the dump secret under PGPASSWORD, or any other name, stays
        # unmasked in docker.env and is caught, while <marker> proves the environment was logged.
        f"env | sed 's/^PGPASSWORD={expected_pw}$/PGPASSWORD=<marker>/' >> \"{log_dir}/docker.env\"\n"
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
    _docker_shim(fakebin, logs, pg_server.name, db, pg_server.password)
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
    assert "A2A_SECRETS_DIR" in env and "PGPASSWORD=<marker>" in env  # the environment was logged, whole
    assert _psql_as_role(pg_server, db, DUMP_ROLE, secret, "SELECT 1").returncode == 0  # and the SQL arrived on stdin
    assert not contains_secret(argv, secret) and not contains_secret(env, secret)
    assert not contains_secret(line, secret) and not contains_secret(str(failed.value), secret)
    out = capsys.readouterr()
    assert not contains_secret(out.out + out.err, secret)
    assert "does not exist" in str(failed.value)
    watch.assert_clean()
    assert not seen_in_logs(pg_server, secret)

    # Positive control on the shim itself: a PGPASSWORD holding the dump secret is NOT masked.
    probe_logs = tmp_path / "probelog"
    probe_bin = tmp_path / "probebin"
    _docker_shim(probe_bin, probe_logs, pg_server.name, db, pg_server.password)
    subprocess.run(
        [str(probe_bin / "docker"), "compose", "version"],
        input="SELECT 1;\n", text=True, capture_output=True, check=False,
        env={**os.environ, "PGPASSWORD": secret},
    )
    assert contains_secret((probe_logs / "docker.env").read_text(), secret)


def test_backup_script_run_shows_the_secret_in_no_process_argument_and_no_container_inspect(
    pg_server, scratch_db, tmp_path
):
    if not SCRIPT.is_file():
        _unavailable(f"missing {SCRIPT}")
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
    watch.assert_clean()

    inspect = subprocess.run(["docker", "inspect", pg_server.name], capture_output=True, text=True, check=True, timeout=30)
    assert not contains_secret(inspect.stdout, secret)  # not in the Postgres container's configuration
    assert not contains_secret(proc.stdout + proc.stderr, secret)
    assert not seen_in_logs(pg_server, secret)
