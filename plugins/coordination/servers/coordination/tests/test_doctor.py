"""WS2 (decision Z21 item 7): `bin/a2a-doctor`, the command the user runs by hand to check the install.

It prints one line per check (`OK`, `WARN`, `FAIL`, `INFO`) in sections, ends with `a2a-doctor: N FAIL, M
WARN` and exits 0 (no FAIL), 1 (a FAIL) or 2 (usage). What these tests pin, each against the real script
under dash (and under `bash --posix`), a stub HTTP server and a throwaway HOME:

- every check, green and red: the plugin files and the modes of `bin/`, config.json (missing, invalid, mode, owner, symlink,
  no `jq`, the effective values) and its directory, the ignored `A2A_*` variables and a leftover settings file, the
  Claude key file, `A2A_API_KEY`, the agy file (entry, url, header, key, orphans, with and without `jq`), the server
  (`/healthz` 200, 500, refused, slow; the probe session 201, 401, 403, 410, a bad handle, a handle of
  another card; the probe is ended again), the URL guard, `--no-network`, the exit statuses;
- every run, through the `World.run` wrapper: the output is well formed and ASCII, the summary counts match
  the lines, no key (nor a piece of one) is printed, nothing under the temporary tree is created, changed or
  touched (HOME, TMPDIR and the working directory are compared before and after), and neither `agy` nor
  `claude` is ever started (fakes first on PATH leave a marker);
- the keys never reach a child's argument list or environment (the existing sampler, and a fake curl that
  records what it is given), and reach curl on stdin;
- the script itself: `#!/bin/sh`, executable, `dash -n`, `shellcheck -s sh -S style`, no bashism, every curl
  call bounded and with the key on stdin, nothing in it that writes.

No Docker, no agy, no claude. The script is outside `src/` and `tests/`, which the image build runs alone:
every test skips when it is absent, and nothing here raises at import.
"""


from __future__ import annotations

import hashlib
import json
import os
import re
import secrets
import shutil
import stat
import subprocess
import time
from dataclasses import dataclass
from pathlib import Path

import agy_hook_helpers as agy
import pytest

pytestmark = pytest.mark.hooks
from conftest import PLUGIN_DIR, free_port
from hook_config import (
    default_config_path,
    foreign_file,
    update_config,
    write_config,
    write_raw,
)
from hook_helpers import (
    DASH,
    Reply,
    StubServer,
    fake_tool,
    plugin_file,
    session_reply,
)

CLAUDE_CARD = "claude-code@box"
AGY_CARD = "antigravity@box"
CLAUDE_HANDLE = "claude-code@box/doctor-1~3f2a9c1d"
AGY_HANDLE = "antigravity@box/doctor-2~3f2a9c1e"
BASH = shutil.which("bash")
HAVE_JQ = shutil.which("jq") is not None
IS_ROOT = hasattr(os, "geteuid") and os.geteuid() == 0
LINE = re.compile(r"^(OK|WARN|FAIL|INFO) {1,4}(\S.*)$")
SUMMARY = re.compile(r"^a2a-doctor: (\d+) FAIL, (\d+) WARN$")
# The tools the doctor runs, for a PATH that has no jq in it.
TOOLS = ("curl", "stat", "tr", "sed", "grep", "head", "tail", "cut", "uname", "sort", "sha256sum", "find", "awk")

need_jq = pytest.mark.skipif(not HAVE_JQ, reason="jq is not installed")
need_non_root = pytest.mark.skipif(IS_ROOT, reason="root can read and own everything")


@pytest.fixture(autouse=True)
def _need_doctor():
    plugin_file("bin/a2a-doctor")
    if shutil.which("curl") is None:
        pytest.skip("curl is not installed")


def doctor_path() -> Path:
    return plugin_file("bin/a2a-doctor")


def throwaway_key() -> str:
    return agy.throwaway_key()


def key_parts(key: str) -> list[str]:
    """The key and its inner pieces: none of them may ever appear in an output or a child's argv."""
    return [key, *[p for p in key.split("_")[2:] if len(p) >= 8]]


def agy_config(url: str, key: str | None, *, servers_before: dict | None = None, servers_after: dict | None = None, auth: bool = True) -> dict:
    entry: dict = {"type": "http", "url": f"{url}/mcp"}
    if auth:
        entry["headers"] = {"Authorization": f"Bearer {key}"}
    servers: dict = dict(servers_before or {})
    servers["a2a-coord"] = entry
    servers.update(servers_after or {})
    return {"mcpServers": servers}


def snapshot(root: Path) -> dict[str, tuple]:
    """Mode, mtime, size and content hash of everything under `root` (and the root itself)."""
    out: dict[str, tuple] = {}
    for path in [root, *sorted(root.rglob("*"))]:
        st = path.lstat()
        digest = ""
        if path.is_file() and not path.is_symlink():
            try:
                digest = hashlib.sha256(path.read_bytes()).hexdigest()
            except OSError:
                digest = "unreadable"
        out[str(path)] = (stat.S_IMODE(st.st_mode), st.st_mtime_ns, st.st_size, digest)
    return out


def nojq_path(directory: Path) -> str:
    """A PATH holding only the tools the doctor runs, no jq."""
    directory.mkdir(parents=True, exist_ok=True)
    for tool in TOOLS:
        real = shutil.which(tool)
        assert real, tool
        link = directory / tool
        if not link.exists():
            link.symlink_to(real)
    return str(directory)


@dataclass
class Result:
    proc: subprocess.CompletedProcess[str]

    @property
    def out(self) -> str:
        return self.proc.stdout

    @property
    def code(self) -> int:
        return self.proc.returncode

    @property
    def lines(self) -> list[tuple[str, str]]:
        found = []
        for line in self.out.splitlines():
            m = LINE.match(line)
            if m:
                found.append((m.group(1), m.group(2)))
        return found

    def of(self, level: str) -> list[str]:
        return [msg for lvl, msg in self.lines if lvl == level]

    def has(self, level: str, *subs: str) -> bool:
        return any(all(s in msg for s in subs) for msg in self.of(level))

    def count(self, level: str) -> int:
        return len(self.of(level))

    def expect(self, level: str, *subs: str) -> None:
        assert self.has(level, *subs), f"no {level} line with {subs!r} in:\n{self.out}"

    def expect_none(self, level: str, *subs: str) -> None:
        assert not self.has(level, *subs), f"unexpected {level} line with {subs!r} in:\n{self.out}"


class World:
    """A throwaway HOME laid out like a real one: the config directory (mode 0700), keys/ (0700)
    with canonical claude-code.key and antigravity.key (0600), and the global agy file (0600) with
    a matching `a2a-coord` entry that points at `url`."""

    def __init__(self, tmp: Path) -> None:
        self.tmp = tmp
        self.home = tmp / "home"
        self.cfg = self.home / ".config" / "a2a-coord"
        self.keys_dir = self.cfg / "keys"
        self.key_file = self.keys_dir / "claude-code.key"
        self.agy_key_file = self.keys_dir / "antigravity.key"
        self.legacy_claude_file = self.cfg / "api-key"
        self.agy_dir = self.home / ".gemini" / "config"
        self.agy_file = self.agy_dir / "mcp_config.json"
        self.tmpdir = tmp / "tmpdir"
        self.config_file = default_config_path(self.home)
        self.cwd = tmp / "cwd"
        self.fakebin = tmp / "fakebin"
        self.markers = tmp / "markers"
        self.claude_key = throwaway_key()
        self.agy_key = throwaway_key()
        self.secrets = [*key_parts(self.claude_key), *key_parts(self.agy_key)]
        for d in (self.cfg, self.keys_dir, self.agy_dir, self.tmpdir, self.cwd, self.markers):
            d.mkdir(parents=True, exist_ok=True)
        self.cfg.chmod(0o700)
        self.keys_dir.chmod(0o700)
        self.key_file.write_text(self.claude_key + "\n")
        self.key_file.chmod(0o600)
        self.agy_key_file.write_text(self.agy_key + "\n")
        self.agy_key_file.chmod(0o600)
        self.write_agy("http://127.0.0.1:8120")
        # the config.json of the install (WS-C): the server URL and the two cards the old A2A_SERVER_URL, A2A_CARD and
        # A2A_AGY_CARD carried; every other key is at its default, the key files are the canonical ones
        write_config(
            self.home,
            client={"server_url": "http://127.0.0.1:8120"},
            harnesses={"claude-code": {"card": CLAUDE_CARD}, "antigravity": {"card": AGY_CARD}},
        )
        # a fake `agy` and `claude`: if the doctor ever started one, it leaves a marker
        for name in ("agy", "claude"):
            fake_tool(self.fakebin, name, f'echo "$0 $*" >> "{self.markers}/{name}"\nexit 0\n')

    def write_agy(self, url: str, key: str | None = None, **kw) -> None:
        self.agy_file.write_text(json.dumps(agy_config(url, key or self.agy_key, **kw)))
        self.agy_file.chmod(0o600)

    # -- config.json of the install: the one source of every setting (docs/specs/config.md) --------

    def set_url(self, url: str) -> None:
        """client.server_url (a valid URL: a test of a bad one uses `edit`)."""
        update_config(self.config_file, client={"server_url": url})

    def set_card(self, harness: str, card: str | None) -> None:
        update_config(self.config_file, harnesses={harness: {"card": card}})

    def set_key_file(self, harness: str, path: Path | str | None) -> None:
        update_config(self.config_file, harnesses={harness: {"key_file": None if path is None else str(path)}})

    def document(self) -> dict:
        return json.loads(self.config_file.read_text())

    def edit(self, change) -> None:
        """Change the document with `change(doc)` and write it back as it is, valid or not, mode 0600."""
        doc = self.document()
        change(doc)
        write_raw(self.config_file, json.dumps(doc, indent=2) + "\n")

    def env(self, url: str | None = None, **extra: str | None) -> dict[str, str]:
        """The environment of a doctor run: no A2A_* variable at all (a variable is a test's extra). `url`, when given,
        is written to config.json first."""
        if url is not None:
            self.set_url(url)
        env = {
            "PATH": f"{self.fakebin}:{os.environ.get('PATH', '/usr/bin:/bin')}",
            "HOME": str(self.home),
            "LANG": "C",
            "TMPDIR": str(self.tmpdir),
        }
        for name, value in extra.items():
            if value is None:
                env.pop(name, None)
            else:
                env[name] = value
        return env

    def run(
        self,
        *args: str,
        url: str | None = "http://127.0.0.1:1",
        runner: list[str] | None = None,
        snap: bool = True,
        extra_secrets: tuple[str, ...] = (),
        timeout: float = 60,
        **extra: str | None,
    ) -> Result:
        env = self.env(url, **extra)
        before = snapshot(self.tmp) if snap else None
        proc = subprocess.run(
            [*(runner or [DASH]), str(doctor_path()), *args],
            capture_output=True,
            text=True,
            env=env,
            cwd=self.cwd,
            timeout=timeout,
            check=False,
        )
        res = Result(proc)
        self.check_invariants(res, extra_secrets, args)
        if before is not None:
            assert snapshot(self.tmp) == before, "the doctor changed something under the temporary tree"
        return res

    def check_invariants(self, res: Result, extra_secrets: tuple[str, ...], args: tuple[str, ...]) -> None:
        if res.code == 2:  # a usage error: nothing but the usage line, on stderr
            return
        out = res.out
        assert res.code in (0, 1), (res.code, res.proc.stderr)
        for line in out.splitlines():
            ok = not line or line.startswith("== ") or LINE.match(line) or SUMMARY.match(line)
            assert ok, f"a line of no known shape: {line!r}"
        assert out.isascii() and res.proc.stderr.isascii()
        assert "\x1b" not in out, "no colour"
        summary = [m for m in (SUMMARY.match(line) for line in out.splitlines()) if m]
        assert len(summary) == 1, out
        assert (int(summary[0].group(1)), int(summary[0].group(2))) == (res.count("FAIL"), res.count("WARN")), out
        assert res.code == (1 if res.count("FAIL") else 0), (res.code, out)
        for secret in (*self.secrets, *extra_secrets):
            assert secret not in out, "a key (or a piece of one) was printed"
            assert secret not in res.proc.stderr, "a key (or a piece of one) reached stderr"
        for name in ("agy", "claude"):
            assert not (self.markers / name).exists(), f"the doctor started {name}"


@pytest.fixture
def world(tmp_path):
    return World(tmp_path)


def ready(
    stub: StubServer,
    *,
    claude: Reply | None = None,
    agy_reply: Reply | None = None,
    state: Reply | None = None,
    end: Reply | None = None,
) -> StubServer:
    """The stub answers /healthz 200, the two registrations (Claude first, then agy), /sessions/state and /sessions/end."""
    stub.script("/healthz", Reply(200, '{"ok":true}'))
    stub.script("/sessions", claude or session_reply(CLAUDE_HANDLE), agy_reply or session_reply(AGY_HANDLE))
    stub.script("/sessions/state", state or Reply(200, "{}"))
    stub.script("/sessions/end", end or Reply(200, '{"ended":true}'))
    return stub


def green(world: World, stub: StubServer, **kw) -> Result:
    world.write_agy(stub.url)
    ready(stub)
    return world.run(url=stub.url, **kw)


# ---- the happy path and the exit statuses -----------------------------------------------------


@need_jq
def test_a_healthy_install_is_all_green_and_exits_0(world, stub):
    res = green(world, stub)
    assert res.code == 0, res.out
    assert (res.count("FAIL"), res.count("WARN")) == (0, 0), res.out
    assert res.out.rstrip().endswith("a2a-doctor: 0 FAIL, 0 WARN")
    res.expect("OK", "GET", "/healthz answered 200")
    res.expect("OK", "claude-code key accepted: registered as", CLAUDE_HANDLE)
    res.expect("OK", "claude-code state route answered 200")
    res.expect("OK", "antigravity key accepted: registered as", AGY_HANDLE)
    res.expect("OK", "antigravity key file and mcp_config.json literal match")
    res.expect("OK", "claude/mcp.json declares headersHelper pointing to bin/a2a-mcp-headers")
    res.expect("OK", "bin/a2a-mcp-headers present and executable")
    res.expect("INFO", "claude-code probe session ended")
    res.expect("INFO", "antigravity probe session ended")


@need_jq
def test_state_route_429_is_warn_not_fail(world, stub):
    world.write_agy(stub.url)
    ready(stub)
    stub.script("/sessions/state", Reply(429, "{}"))
    res = world.run(url=stub.url)
    assert res.code == 0, res.out
    assert (res.count("FAIL"), res.count("WARN")) == (0, 1), res.out
    res.expect("WARN", "claude-code state route answered 429 (rate-limited)")


@need_jq
def test_the_doctor_calls_healthz_without_a_key_and_registers_and_ends_a_probe_per_harness(world, stub):
    green(world, stub)
    (health,) = stub.requests("/healthz")
    assert health.method == "GET" and "authorization" not in health.headers
    regs = stub.requests("/sessions")
    states = stub.requests("/sessions/state")
    ends = stub.requests("/sessions/end")
    assert [r.method for r in regs] == ["POST", "POST"] and [e.method for e in ends] == ["POST", "POST"]
    assert len(states) == 1 and states[0].method == "POST"
    assert states[0].headers["authorization"] == f"Bearer {world.claude_key}"
    claude_reg = json.loads(regs[0].body)
    assert json.loads(states[0].body) == {"session_id": claude_reg["harness_session_id"], "state": "working"}
    for reg, end, card, key in zip(regs, ends, (CLAUDE_CARD, AGY_CARD), (world.claude_key, world.agy_key), strict=True):
        body = json.loads(reg.body)
        assert body["card"] == card and re.fullmatch(r"doctor-[0-9]+", body["harness_session_id"]), body
        assert reg.headers["authorization"] == f"Bearer {key}"
        assert json.loads(end.body) == body
        assert end.headers["authorization"] == f"Bearer {key}"
        assert reg.at < end.at
    assert regs[0].at < states[0].at < ends[0].at < regs[1].at < ends[1].at  # Claude's probe + state, ended, then agy's


def test_the_output_has_the_documented_sections_in_order(world, stub):
    res = green(world, stub)
    heads = [line for line in res.out.splitlines() if line.startswith("== ")]
    assert heads == [
        "== Install commands ==",
        "== Plugin files ==",
        "== Config file ==",
        "== Harness: claude-code ==",
        "== Harness: antigravity ==",
        "== Server ==",
    ]


def test_the_install_commands_and_the_remote_main_rule_are_always_printed(world):
    res = world.run("--no-network")
    res.expect("INFO", "claude plugin marketplace add rockad/agentic-hub")
    res.expect("INFO", "claude plugin install coordination@agentic-hub")
    res.expect("INFO", "agy plugin install https://github.com/rockad/agentic-hub/tree/main/plugins/coordination")
    res.expect("INFO", "remote main", "never copy or symlink")


@pytest.mark.parametrize("args", [("--bogus",), ("--no-network", "--no-network"), ("a", "b"), ("",), ("-n",), ("--no-network", "x")])
def test_a_usage_error_exits_2_with_the_usage_on_stderr_and_nothing_on_stdout(world, args):
    res = world.run(*args)
    assert res.code == 2
    assert res.out == ""
    assert "usage: a2a-doctor [--no-network]" in res.proc.stderr


def test_help_prints_the_usage_and_exits_0(world):
    for flag in ("-h", "--help"):
        proc = subprocess.run([DASH, str(doctor_path()), flag], capture_output=True, text=True, env=world.env("http://127.0.0.1:1"), check=False)
        assert proc.returncode == 0 and "usage: a2a-doctor" in proc.stdout and proc.stderr == ""


def test_exit_status_is_1_exactly_when_there_is_a_fail(world):
    ok = world.run("--no-network")
    assert ok.code == 0 and ok.count("FAIL") == 0
    world.key_file.unlink()
    bad = world.run("--no-network")
    assert bad.code == 1 and bad.count("FAIL") == 1


def test_awk_is_a_check_the_agy_key_reader_needs_it(world):
    """S3-SEC d2: `a2a_agy_key` reads mcp_config.json with awk; a missing awk is a FAIL, not a silent no-key."""
    res = world.run("--no-network")
    res.expect("OK", "awk found")
    path = nojq_path(world.tmp / "noawk")
    (world.tmp / "noawk" / "awk").unlink()
    res = world.run("--no-network", PATH=f"{world.fakebin}:{path}")
    res.expect("FAIL", "awk not found", "mcp_config.json")
    assert res.code == 1


def test_a_warning_alone_does_not_make_the_exit_status_1(world):
    world.key_file.chmod(0o700)
    res = world.run("--no-network")
    res.expect("WARN", "wider than 600")
    assert res.count("FAIL") == 0 and res.code == 0


# ---- --no-network and the URL guard -----------------------------------------------------------


def test_no_network_makes_no_request(world, stub):
    ready(stub)
    res = world.run("--no-network", url=stub.url)
    assert stub.seen == []
    res.expect("INFO", "--no-network")
    res.expect_none("FAIL", "healthz")


def test_no_network_also_runs_when_nothing_listens(world):
    res = world.run("--no-network", url=f"http://127.0.0.1:{free_port()}")
    assert res.count("FAIL") == 0 and res.code == 0, res.out
    res.expect_none("FAIL", "no answer")


@pytest.mark.parametrize(
    "bad",
    [
        "ftp://127.0.0.1/x",
        "127.0.0.1:8120",
        "http://127.0.0.1:8120/a b",
        "http://127.0.0.1:8120/x;touch-y",
        "http://127.0.0.1:8120/$(x)",
        "http://127.0.0.1:8120/`x`",
        "-o/tmp/x",
        "http://",
        "http://h/é",
    ],
)
def test_a_bad_server_url_is_a_fail_with_the_reason_and_skips_the_network(world, stub, bad):
    ready(stub)
    world.edit(lambda d: d["client"].__setitem__("server_url", bad))  # the schema refuses it: the file is invalid
    res = world.run(url=None)
    assert res.code == 1
    assert res.has("FAIL", "client.server_url") and res.has("FAIL", "config.json is invalid"), res.out
    res.expect("INFO", "server checks skipped: config.json is not usable")
    assert stub.seen == []
    assert "REPLACE_WITH_YOUR_KEY" in res.out  # the snippet still prints, with the default url
    res.expect("INFO", "http://127.0.0.1:8120/mcp")


@pytest.mark.parametrize("bad", ["http://example.com:8120", "http://192.0.2.1:8120", "http://127.0.0.1@evil.test", "http://localhost.evil.test", "http://127.0.0.2:8120"])
def test_plain_http_to_a_host_that_is_not_loopback_is_a_fail_and_skips_the_network(world, stub, bad):
    """S3-SEC m3: the hooks refuse it, so the doctor says so and makes no request (it would send the key)."""
    ready(stub)
    res = world.run(url=bad)
    assert res.code == 1
    res.expect("FAIL", "client.server_url is plain http to a host that is not loopback", "use https://")
    res.expect("FAIL", "network checks are skipped")
    assert not any(bad in m for m in res.of("FAIL")), "the value is not echoed"
    assert stub.seen == []


@pytest.mark.parametrize("good", ["http://localhost:8120", "http://[::1]:8120", "https://coord.example.test"])
def test_a_loopback_http_or_any_https_url_is_accepted_by_the_url_check(world, good):
    res = world.run("--no-network", url=good)
    res.expect_none("FAIL", "client.server_url")


def test_a_server_url_with_a_trailing_slash_is_accepted(world, stub):
    ready(stub)
    res = world.run(url=stub.url + "/")
    res.expect("OK", "/healthz answered 200")
    assert [s.path for s in stub.requests("/healthz")] == ["/healthz"]


def test_the_server_url_comes_from_config_json_and_the_environment_is_not_a_source(world, stub):
    ready(stub)
    res = world.run(url=stub.url, A2A_SERVER_URL="http://127.0.0.1:1")
    res.expect("OK", "/healthz answered 200")
    assert stub.requests("/healthz")
    res.expect("WARN", "A2A_SERVER_URL is set in the environment: ignored; set client.server_url in config.json")


def test_the_key_file_and_card_of_config_json_are_the_ones_checked_and_used(world, stub):
    """A key file named only in config.json (harnesses.claude-code.key_file) is the one checked and used."""
    ready(stub)
    other = world.tmp / "other-key"
    other.write_text(world.claude_key + "\n")
    other.chmod(0o640)
    world.key_file.unlink()
    world.set_key_file("claude-code", other)
    res = world.run(url=stub.url)
    res.expect("FAIL", str(other), "lets group or other access it")
    res.expect_none("FAIL", "missing")
    assert json.loads(stub.requests("/sessions")[0].body)["card"] == CLAUDE_CARD


# ---- plugin files -----------------------------------------------------------------------------


def copy_plugin(tmp: Path) -> Path:
    """A copy of bin/, claude/ and plugin.json, to break the install in ways the real tree must not be."""
    plug = tmp / "plug"
    shutil.copytree(PLUGIN_DIR / "bin", plug / "bin")
    shutil.copytree(PLUGIN_DIR / "claude", plug / "claude")
    shutil.copy2(PLUGIN_DIR / "plugin.json", plug / "plugin.json")
    # the schema the doctor validates config.json against (the real one: a copy of the doctor needs it to read the file)
    schema = Path("servers") / "coordination" / "src" / "coordination" / "config_schema.json"
    (plug / schema).parent.mkdir(parents=True)
    shutil.copy2(PLUGIN_DIR / schema, plug / schema)
    return plug / "bin" / "a2a-doctor"


def run_copy(world: World, script: Path, *args: str, path: str | None = None, runner: list[str] | None = None) -> Result:
    env = world.env("http://127.0.0.1:1")
    if path is not None:
        env["PATH"] = f"{world.fakebin}:{path}"
    proc = subprocess.run([*(runner or [DASH]), str(script), *args], capture_output=True, text=True, env=env, cwd=world.cwd, check=False, timeout=60)
    res = Result(proc)
    world.check_invariants(res, (), args)
    return res


def test_all_scripts_are_found_and_the_version_is_printed(world):
    res = world.run("--no-network")
    for name in ("a2a-register", "a2a-listen", "a2a-pending", "a2a-state", "a2a-agy-session", "a2a-agy-pending", "a2a-agy-listen", "a2a-to-config"):
        res.expect("OK", name, "present and executable")
    res.expect("OK", "a2a-lib.sh found next to a2a-doctor")
    res.expect("OK", "skills/a2a-wake/SKILL.md present")
    res.expect("OK", "skills/to/SKILL.md present")
    expected = json.loads((PLUGIN_DIR / "plugin.json").read_text())["version"]
    res.expect("INFO", f"plugin version {expected}")


def test_a_missing_script_is_a_fail(world):
    script = copy_plugin(world.tmp)
    (script.parent / "a2a-pending").unlink()
    res = run_copy(world, script, "--no-network")
    res.expect("FAIL", "a2a-pending is missing")
    assert res.code == 1


def test_a_script_that_is_not_executable_is_a_fail(world):
    script = copy_plugin(world.tmp)
    (script.parent / "a2a-listen").chmod(0o644)
    res = run_copy(world, script, "--no-network")
    res.expect("FAIL", "a2a-listen is not executable")
    res.expect("OK", "a2a-register present and executable")


def test_a_missing_lib_is_a_fail_and_the_rest_still_runs(world):
    script = copy_plugin(world.tmp)
    (script.parent / "a2a-lib.sh").unlink()
    res = run_copy(world, script, "--no-network")
    res.expect("FAIL", "a2a-lib.sh not found next to a2a-doctor")
    assert res.code == 1
    assert res.has("OK", "a2a-register present"), res.out
    assert [h for h in res.out.splitlines() if h.startswith("== ")][-1] == "== Server =="


def test_the_version_is_read_with_and_without_jq(world):
    expected = json.loads((PLUGIN_DIR / "plugin.json").read_text())["version"]
    script = copy_plugin(world.tmp)
    res = run_copy(world, script, "--no-network", path=nojq_path(world.tmp / "nojq"))
    assert shutil.which("jq", path=str(world.tmp / "nojq")) is None
    res.expect("INFO", f"plugin version {expected}")


def test_an_unreadable_plugin_json_is_a_warning(world):
    script = copy_plugin(world.tmp)
    (script.parents[1] / "plugin.json").write_text("{not json")
    res = run_copy(world, script, "--no-network")
    res.expect("WARN", "plugin version not readable")
    (script.parents[1] / "plugin.json").unlink()
    res = run_copy(world, script, "--no-network")
    res.expect("WARN", "plugin version not readable")


def test_the_doctor_finds_the_lib_whatever_way_it_is_started(world):
    """`./a2a-doctor` from its own directory, `sh a2a-doctor` with no slash, and through a symlink-free
    absolute path all find the lib next to the script."""
    bin_dir = PLUGIN_DIR / "bin"
    for argv in ([DASH, "a2a-doctor"], [DASH, "./a2a-doctor"], ["./a2a-doctor"]):
        proc = subprocess.run([*argv, "--no-network"], capture_output=True, text=True, env=world.env("http://127.0.0.1:1"), cwd=bin_dir, check=False, timeout=60)
        res = Result(proc)
        res.expect("OK", "a2a-lib.sh found next to a2a-doctor")


# ---- config.json and the config directory -----------------------------------------------------


def test_a_missing_config_json_is_a_fail_that_says_how_to_create_it_and_the_server_checks_are_skipped(world):
    world.config_file.unlink()
    res = world.run("--no-network", url=None)
    res.expect("FAIL", "config.json is missing at", str(world.config_file), "the hooks do nothing until it exists", "bin/a2a-config init")
    res.expect("INFO", "server checks skipped: config.json is not usable")
    assert res.code == 1 and not world.config_file.exists(), "the doctor creates nothing"


def test_a_directory_at_the_config_path_is_a_fail(world):
    world.config_file.unlink()
    world.config_file.mkdir()
    res = world.run("--no-network", url=None)
    res.expect("FAIL", "is a directory; the hooks do nothing")
    assert res.code == 1


@pytest.mark.parametrize(
    ("mode", "level", "words"),
    [
        (0o600, "OK", ("config.json mode 600",)),
        (0o400, "OK", ("config.json mode 400",)),
        (0o700, "WARN", ("wider than 600",)),
        (0o644, "WARN", ("lets group or other read it",)),
        (0o640, "WARN", ("lets group or other read it",)),
        (0o604, "WARN", ("lets group or other read it",)),
        (0o666, "FAIL", ("lets group or other write it", "the hooks refuse it")),
        (0o620, "FAIL", ("lets group or other write it", "the hooks refuse it")),
        (0o602, "FAIL", ("lets group or other write it", "the hooks refuse it")),
    ],
)
def test_the_config_json_mode_is_checked_and_a_write_bit_is_a_fail_that_ends_the_validation(world, mode, level, words):
    world.config_file.chmod(mode)
    res = world.run("--no-network", url=None)
    res.expect(level, *words) if level != "OK" else res.expect("OK", *words)
    if level == "FAIL":
        res.expect_none("OK", "config.json is valid")  # an untrusted file is not read: the hooks would not read it either
        assert res.code == 1
    else:
        res.expect("OK", "config.json is valid")
        assert not res.has("FAIL", "config.json")


def test_a_symlink_to_a_private_target_is_trusted_and_to_a_group_writable_target_is_not(world, tmp_path):
    real = tmp_path / "dotfiles" / "config.json"
    real.parent.mkdir()
    real.write_text(world.config_file.read_text())
    real.chmod(0o600)
    world.config_file.unlink()
    world.config_file.symlink_to(real)
    res = world.run("--no-network", url=None)
    res.expect("OK", "config.json mode 600")
    res.expect("OK", "config.json is valid")
    real.chmod(0o664)
    res = world.run("--no-network", url=None)
    res.expect("FAIL", "mode 664", "lets group or other write it", "the hooks refuse it")


def test_a_config_json_the_user_does_not_own_is_a_fail(world):
    res = world.run("--no-network", url=None, A2A_CONFIG_FILE=str(foreign_file(world.tmp)))
    res.expect("FAIL", "not owned by you", "the hooks refuse a file you do not own")
    res.expect_none("OK", "config.json is valid")
    assert res.code == 1


def test_an_unreadable_config_json_is_a_fail(world):
    world.config_file.chmod(0o000)
    try:
        res = world.run("--no-network", url=None)
    finally:
        world.config_file.chmod(0o600)
    if IS_ROOT:  # root reads a mode-000 file: the same install is then healthy
        res.expect("OK", "config.json is valid")
    else:
        res.expect("FAIL", "not readable", "the hooks do nothing")
        assert res.code == 1


def test_a_valid_config_json_is_ok_and_every_effective_value_is_listed_with_its_source(world):
    res = world.run("--no-network", url="http://127.0.0.1:8120")
    res.expect("OK", "config.json", str(world.config_file), "exists")
    res.expect("OK", "config.json is valid: every key is checked against config_schema.json")
    res.expect("INFO", "claude-code effective client.server_url = http://127.0.0.1:8120 (section)")
    res.expect("INFO", "claude-code effective harness.card = claude-code@box (harness)")
    res.expect("INFO", "antigravity effective harness.card = antigravity@box (harness)")
    res.expect("INFO", "claude-code effective client.listen_round_s = 900 (default)")
    assert not res.has("INFO", "claude-code effective harness.listen_max_s"), "an agy-only key is not a claude-code key"
    res.expect("INFO", "antigravity effective harness.listen_max_s = 0 (default)")
    assert not any("effective client.cli_" in m for m in res.of("INFO")), "the CLI-only keys are not hook keys"
    assert res.count("FAIL") == 0 and res.code == 0


def test_the_not_valid_json_message_names_the_fix_and_prints_nothing_of_the_file(world):
    write_raw(world.config_file, '{"client": {"server_url": "http://SECRET-VALUE-77"')
    res = world.run("--no-network", url=None)
    res.expect("FAIL", "config.json is not valid JSON", "the hooks do nothing until it is fixed", "bin/a2a-config validate")
    assert "SECRET-VALUE-77" not in res.out and res.code == 1


INVALID_CONFIGS = {
    "unknown-key": ('{"client": {"nope": 1}}', "client.nope: unknown key"),
    "unknown-section": ('{"extra": {}}', "unknown section"),
    "unknown-server-key": ('{"server": {"nope": 1}}', "server.nope: unknown key"),
    "unknown-harness": ('{"harnesses": {"opencode": {}}}', "harnesses.opencode: unknown harness"),
    "harness-key-of-another-harness": ('{"harnesses": {"claude-code": {"listen_max_s": 5}}}', "harnesses.claude-code.listen_max_s: not a key of this harness"),
    "bad-type": ('{"client": {"listen_round_s": "fast"}}', "client.listen_round_s: expected a number"),
    "out-of-bounds": ('{"client": {"listen_round_s": 99999}}', "client.listen_round_s:"),
    "fraction": ('{"client": {"listen_poll_s": 1.5}}', "client.listen_poll_s: expected a whole number"),
    "null": ('{"client": {"listen_poll_s": null}}', "client.listen_poll_s: null is not allowed"),
    "bad-card": ('{"harnesses": {"claude-code": {"card": "Not A Card"}}}', "harnesses.claude-code.card: expected a card"),
    "bad-url": ('{"client": {"server_url": "ftp://x"}}', "client.server_url: expected a plain http(s) URL"),
    "constraint": (
        '{"harnesses": {"antigravity": {"listen_max_s": 7200, "listen_safety_cap_s": 3600}}}',
        "harnesses.antigravity: harness.listen_max_s must not exceed harness.listen_safety_cap_s",
    ),
    "top-level-list": ("[1]", "the top level must be a JSON object"),
}


@pytest.mark.parametrize("name", sorted(INVALID_CONFIGS))
def test_an_invalid_config_json_is_a_fail_naming_the_key_the_hooks_do_nothing_and_the_network_is_skipped(world, stub, name):
    text, expected = INVALID_CONFIGS[name]
    ready(stub)
    write_raw(world.config_file, text)
    res = world.run(url=None)
    res.expect("FAIL", "config.json is invalid:", expected)
    res.expect("INFO", "the hooks do nothing until config.json is valid", "bin/a2a-config validate")
    res.expect("INFO", "server checks skipped: config.json is not usable")
    assert res.code == 1 and stub.seen == []
    assert not any("effective" in m for m in res.of("INFO")), "no effective value of an invalid file"
    res.expect_none("OK", "config.json is valid")


def test_every_problem_of_the_file_is_a_line_not_only_the_first(world):
    write_raw(world.config_file, '{"client": {"nope": 1, "listen_round_s": 0}, "extra": {}}')
    res = world.run("--no-network", url=None)
    assert [m for m in res.of("FAIL") if m.startswith("config.json is invalid:")] == [
        "config.json is invalid: unknown section 'extra' (allowed: server, client, harnesses)",
        "config.json is invalid: client.nope: unknown key",
        "config.json is invalid: client.listen_round_s: 0 is outside 1..900",
    ]


def test_without_jq_the_doctor_fails_with_the_jq_text_and_prints_no_config_content(world):
    marker = "SECRET-VALUE-4711"
    world.edit(lambda d: d["harnesses"]["claude-code"].__setitem__("key_file", f"/k/{marker}.key"))
    path = nojq_path(world.tmp / "nojq")
    res = world.run("--no-network", url=None, PATH=f"{world.fakebin}:{path}")
    res.expect("FAIL", "jq not found", "the hooks need it to read config.json", "apt install jq", "brew install jq")
    res.expect("INFO", "config.json is not validated: jq is not installed")
    assert res.code == 1
    assert marker not in res.out and "effective" not in res.out and "client.server_url" not in res.out
    assert "http://127.0.0.1:8120" not in res.out.replace("http://127.0.0.1:8120/mcp", "")
    res.expect_none("OK", "config.json is valid")
    res.expect("INFO", "server checks skipped: config.json is not usable")


def test_a_missing_schema_is_a_fail_that_says_reinstall(world):
    script = copy_plugin(world.tmp)
    (script.parents[1] / "servers" / "coordination" / "src" / "coordination" / "config_schema.json").unlink()
    res = run_copy(world, script, "--no-network")
    res.expect("FAIL", "config_schema.json is missing", "reinstall the plugin")


@pytest.mark.parametrize(("mode", "wide"), [(0o700, False), (0o500, False), (0o755, True), (0o750, True), (0o710, True), (0o777, True)])
def test_the_config_directory_mode_is_checked_against_0700(world, mode, wide):
    world.cfg.chmod(mode)
    try:
        res = world.run("--no-network")
    finally:
        world.cfg.chmod(0o700)
    if wide:
        res.expect("WARN", "config directory", f"{mode:o}", "wider than 700")
    else:
        res.expect("OK", "config directory", f"{mode:o}")


def test_a_missing_config_directory_is_info_and_config_json_is_missing_with_it(world):
    shutil.rmtree(world.cfg)
    res = world.run("--no-network", url=None)
    res.expect("INFO", "no config directory at")
    res.expect("FAIL", "config.json is missing at")


def test_the_config_path_follows_a2a_config_file_and_xdg_config_home(world):
    other = world.tmp / "elsewhere.json"
    write_config(other, client={"listen_round_s": 321}, mode=0o666)
    res = world.run("--no-network", url=None, A2A_CONFIG_FILE=str(other))
    res.expect("FAIL", str(other), "lets group or other write it")
    xdg = world.tmp / "xdg"
    write_config(xdg / "a2a-coord" / "config" / "config.json", client={"listen_round_s": 123})
    (xdg / "a2a-coord").chmod(0o755)
    res = world.run("--no-network", url=None, XDG_CONFIG_HOME=str(xdg))
    res.expect("OK", str(xdg / "a2a-coord" / "config" / "config.json"), "exists")
    res.expect("INFO", "claude-code effective client.listen_round_s = 123 (section)")
    res.expect("WARN", "config directory", str(xdg / "a2a-coord"), "wider than 700")
    res = world.run("--no-network", url=None, A2A_CONFIG_FILE="")
    res.expect("OK", str(world.config_file), "exists")


# ---- environment variables that are no longer a source, and the leftover settings file ---------


def test_an_old_tunable_in_the_environment_is_a_warning_naming_the_variable_and_the_key_to_set_never_its_value(world):
    res = world.run("--no-network", A2A_SERVER_URL="http://SECRETVAL.example:1", A2A_KEY_FILE="/SECRETVAL/k", A2A_CARD="claude-code@SECRETVAL")
    res.expect("WARN", "A2A_SERVER_URL is set in the environment: ignored; set client.server_url in config.json")
    res.expect("WARN", "A2A_KEY_FILE is set in the environment: ignored; set harnesses.<harness>.key_file in config.json")
    res.expect("WARN", "A2A_CARD is set in the environment: ignored; set harnesses.<harness>.card in config.json")
    assert "SECRETVAL" not in res.out
    assert res.count("FAIL") == 0 and res.code == 0, "a warning is not a failure"


def test_the_ignored_variables_are_those_the_python_reader_lists_with_the_same_key(world):
    from coordination import configfile as cf

    names = ["A2A_SERVER_URL", "A2A_CARD", "A2A_AGY_CARD", "A2A_KEY_FILE", "A2A_AGY_KEY_FILE", "A2A_ROUND_S", "A2A_POLL_S",
             "A2A_LISTEN_MAX_S", "A2A_LISTEN_SAFETY_CAP_S", "A2A_SETTINGS_FILE", "A2A_NOT_A_THING"]  # fmt: skip
    env = dict.fromkeys(names, "x")
    res = world.run("--no-network", **env)
    for name, text in cf.ignored_env(env):
        if text.endswith("not a source of any setting"):  # the doctor words the unmapped case as "it is not a source ..."
            res.expect("WARN", f"{name} is set in the environment: ignored;", "not a source of any setting")
        else:
            res.expect("WARN", f"{name} is set in the environment: {text}")
    assert len([m for m in res.of("WARN") if "is set in the environment" in m]) == len(names), res.out


def test_bootstrap_per_job_and_test_variables_are_not_ignored_variables(world):
    res = world.run(
        "--no-network",
        url=None,
        A2A_STATE_DIR=str(world.tmp / "state"),
        A2A_PROC_DIR="/proc",
        A2A_OWNER_PID="1",
        A2A_CONFIG_FILE=str(world.config_file),
        A2A_TEST_ANYTHING="1",
        A2A_TCK_ANYTHING="1",
    )
    res.expect("OK", "no ignored A2A_* environment variable is set")
    assert not res.has("WARN", "is set in the environment")


def test_the_env_override_variables_of_the_schema_are_not_listed_as_ignored(world):
    res = world.run("--no-network", A2A_LOG_LEVEL="debug", A2A_ROUTE="shortest")
    assert not res.has("WARN", "A2A_LOG_LEVEL") and not res.has("WARN", "A2A_ROUTE")


def test_a_clean_environment_says_so(world):
    res = world.run("--no-network")
    res.expect("OK", "no ignored A2A_* environment variable is set")


def test_a_leftover_settings_file_is_a_warning_with_the_mapped_keys_and_no_value(world):
    settings = world.cfg / "settings"
    settings.write_text(
        "# the machine's settings\n"
        "A2A_SERVER_URL=http://SECRETVAL.example:1\n"
        "A2A_CARD=claude-code@box\n"
        "A2A_AGY_CARD=antigravity@box\n"
        "A2A_KEY_FILE=/SECRETVAL/claude\n"
        "A2A_AGY_KEY_FILE=/SECRETVAL/agy\n"
        "A2A_SERVER_URL=http://duplicate.example:1\n"
        "OTHER=1\n"
    )
    settings.chmod(0o600)
    res = world.run("--no-network")
    res.expect(
        "WARN",
        f"leftover settings file {settings}",
        "the hooks no longer read it",
        "A2A_SERVER_URL -> client.server_url",
        "A2A_CARD -> harnesses.claude-code.card",
        "A2A_AGY_CARD -> harnesses.antigravity.card",
        "A2A_KEY_FILE -> harnesses.claude-code.key_file",
        "A2A_AGY_KEY_FILE -> harnesses.antigravity.key_file",
    )
    assert "SECRETVAL" not in res.out and "duplicate.example" not in res.out
    (line,) = [m for m in res.of("WARN") if "leftover settings file" in m]
    assert line.count("A2A_SERVER_URL ->") == 1, "a name listed twice in the file is mapped once"
    assert res.code == 0, "a leftover file is a warning"


def test_a_leftover_settings_file_with_no_known_line_says_it_holds_nothing_to_move(world):
    settings = world.cfg / "settings"
    settings.write_text("# nothing useful\nOTHER=1\n")
    res = world.run("--no-network")
    res.expect("WARN", "leftover settings file", "holds no setting that maps to config.json", "Delete it")


@pytest.mark.parametrize("kind", ["directory", "symlink"])
def test_a_leftover_settings_directory_or_symlink_is_a_warning_too(world, kind):
    settings = world.cfg / "settings"
    if kind == "directory":
        settings.mkdir()
    else:
        settings.symlink_to(world.tmp / "nowhere")
    res = world.run("--no-network")
    res.expect("WARN", "leftover settings file", str(settings))
    assert res.code == 0


def test_no_settings_file_means_no_settings_line(world):
    res = world.run("--no-network")
    assert not res.has("WARN", "leftover settings file") and not res.has("INFO", "settings file")


def test_a_group_writable_script_is_a_warning_with_its_fix_and_the_clean_tree_is_ok(world):
    script = copy_plugin(world.tmp)
    for path in script.parent.iterdir():
        path.chmod(0o755 if path.name != "a2a-lib.sh" else 0o644)
    res = run_copy(world, script, "--no-network")
    res.expect("OK", "no script in bin/ is writable by group or other")
    assert not res.has("WARN", "group or other can write it")
    (script.parent / "a2a-register").chmod(0o775)
    (script.parent / "a2a-lib.sh").chmod(0o666)
    res = run_copy(world, script, "--no-network")
    res.expect("WARN", "bin/a2a-register has mode 775: group or other can write it", "chmod g-w,o-w")
    res.expect("WARN", "bin/a2a-lib.sh has mode 666: group or other can write it")
    res.expect_none("OK", "no script in bin/ is writable by group or other")
    assert res.code == 0


# ---- decision Z39: A2A_LISTEN_BACKGROUND is an ignored variable ---------------------------------


@pytest.mark.parametrize("value", ["1", "0", "true"])
def test_a2a_listen_background_is_listed_as_ignored_without_echoing_the_value(world, value):
    res = world.run("--no-network", A2A_LISTEN_BACKGROUND=value)
    res.expect("WARN", "A2A_LISTEN_BACKGROUND is set in the environment: ignored", "numeric CLAUDE_PID")
    bg_lines = [line for line in res.out.splitlines() if "A2A_LISTEN_BACKGROUND" in line]
    assert len(bg_lines) == 1 and not any(f"={value}" in line for line in bg_lines)
    assert res.count("FAIL") == 0


def test_nothing_is_printed_about_the_background_listener_when_the_variable_is_unset(world):
    res = world.run("--no-network", A2A_LISTEN_BACKGROUND=None)
    assert "A2A_LISTEN_BACKGROUND" not in res.out
    assert "background Claude session is not woken" not in res.out


def test_a_listen_background_line_in_config_json_is_an_unknown_key_not_a_source(world):
    write_raw(world.config_file, '{"client": {"listen_background": 1}}')
    res = world.run("--no-network", url=None)
    res.expect("FAIL", "config.json is invalid:", "client.listen_background: unknown key")


def test_the_mode_falls_back_to_the_bsd_stat_form(world):
    """macOS `stat` has no -c: a fake `stat` that fails on -c and answers `-f %Lp` stands in for it."""
    body = (
        'case "$1" in\n'
        '  -c) exit 1 ;;\n'
        '  -f) f=$3; [ "$2" = "%Lp" ] || exit 1\n'
        '      case $f in *claude-code.key) echo 644 ;; *a2a-mcp-headers) echo 755 ;; *) echo 700 ;; esac ;;\n'
        'esac\n'
    )
    fake_tool(world.tmp / "bsd", "stat", body)
    res = world.run("--no-network", PATH=f"{world.tmp / 'bsd'}:{world.fakebin}:{os.environ['PATH']}")
    res.expect("FAIL", "claude-code key file", "mode 644", "lets group or other access it")


def test_an_unreadable_mode_is_info_not_a_failure(world):
    fake_tool(world.tmp / "nostat", "stat", "exit 1\n")
    res = world.run("--no-network", PATH=f"{world.tmp / 'nostat'}:{world.fakebin}:{os.environ['PATH']}")
    res.expect("INFO", "claude-code key file", "mode could not be read")
    res.expect("INFO", "antigravity key file", "mode could not be read")
    res.expect("INFO", "keys directory", "mode could not be read")
    res.expect("INFO", "agy file mode could not be read")
    res.expect("INFO", "config directory", "mode could not be read")
    assert res.count("FAIL") == 0


# ---- the Claude key, headersHelper, and keys/ dir ---------------------------------------------


def test_a_missing_claude_key_file_is_a_fail_that_says_how_to_create_it_and_creates_nothing(world):
    world.key_file.unlink()
    res = world.run("--no-network")
    res.expect("FAIL", str(world.key_file), "missing", "mode-0600", "first line is the API key")
    assert not world.key_file.exists()
    assert res.code == 1


def test_a_directory_at_the_key_path_is_a_fail(world):
    world.key_file.unlink()
    world.key_file.mkdir()
    res = world.run("--no-network")
    res.expect("FAIL", "is a directory")


def test_a_fifo_at_the_key_path_fails_fast_as_not_a_regular_file(world):
    world.key_file.unlink()
    os.mkfifo(world.key_file, 0o600)
    res = world.run("--no-network", timeout=5)
    res.expect("FAIL", "claude-code key file", "is not a regular file")
    assert res.code == 1

    # Fallback FIFO also fails fast without hanging
    world.key_file.unlink()
    os.mkfifo(world.legacy_claude_file, 0o600)
    res_fb = world.run("--no-network", timeout=5)
    res_fb.expect("FAIL", "claude-code fallback key file", "is not a regular file")
    assert res_fb.code == 1

    # Override FIFO also fails fast without hanging
    world.legacy_claude_file.unlink()
    world.key_file.write_text(world.claude_key + "\n")
    world.key_file.chmod(0o600)
    fifo_override = world.tmp / "override.fifo"
    os.mkfifo(fifo_override, 0o600)
    world.set_key_file("claude-code", fifo_override)
    res_ov = world.run("--no-network", timeout=5)
    res_ov.expect("FAIL", "claude-code key file", "is not a regular file")
    assert res_ov.code == 1


@need_non_root
def test_an_unreadable_claude_key_file_is_a_fail(world):
    world.key_file.chmod(0o000)
    try:
        res = world.run("--no-network")
    finally:
        world.key_file.chmod(0o600)
    res.expect("FAIL", "claude-code key file", "not readable")


@pytest.mark.parametrize(("mode", "wide"), [(0o600, False), (0o400, False), (0o640, True), (0o644, True), (0o660, True), (0o604, True), (0o700, True)])
def test_the_claude_key_file_mode_is_checked_against_0600(world, mode, wide):
    world.key_file.chmod(mode)
    try:
        res = world.run("--no-network")
    finally:
        world.key_file.chmod(0o600)
    if wide and mode == 0o700:
        res.expect("WARN", "claude-code key file", f"mode {mode:o}", "wider than 600")
    elif wide:
        res.expect("FAIL", "claude-code key file", f"mode {mode:o}", "lets group or other access it")
    else:
        res.expect("OK", "claude-code key file", f"mode {mode:o}")
        res.expect_none("WARN", "claude-code key file")


@pytest.mark.parametrize(("mode", "wide"), [(0o700, False), (0o500, False), (0o755, True), (0o750, True), (0o777, True)])
def test_the_keys_directory_mode_is_checked_against_0700(world, mode, wide):
    world.keys_dir.chmod(mode)
    try:
        res = world.run("--no-network")
    finally:
        world.keys_dir.chmod(0o700)
    if wide:
        res.expect("WARN", "keys directory", f"mode {mode:o}", "wider than 700")
    else:
        res.expect("OK", "keys directory", f"mode {mode:o}")
        res.expect_none("WARN", "keys directory")


def test_a_good_claude_key_is_ok_and_never_shown(world):
    res = world.run("--no-network")
    res.expect("OK", "claude-code key file first line looks like an a2a key")


@pytest.mark.parametrize(
    "content",
    [
        "hello\n",
        "",
        "\n",
        "a2ak_\n",
        "a2ak_has space\n",
        "a2ak_tab\there\n",
        "a2ak_test_deadbeef_SECRETSECRETSECRET\r\n",
        "\na2ak_test_deadbeef_SECRETSECRETSECRET\n",
        "Bearer a2ak_test_deadbeef_SECRETSECRETSECRET\n",
        "a2ak_test_deadbeef_SECRET'SECRET\n",
        'a2ak_test_deadbeef_SECRET"SECRET\n',
        "a2ak_test_deadbeef_SECRET$SECRET\n",
        "A2AK_test_deadbeef_SECRETSECRET\n",
    ],
)
def test_a_key_file_that_does_not_look_like_a_key_is_a_fail_and_is_never_printed(world, stub, content):
    ready(stub, claude=session_reply(AGY_HANDLE))
    world.write_agy(stub.url)
    world.key_file.write_text(content)
    world.key_file.chmod(0o600)
    res = world.run(url=stub.url, extra_secrets=("SECRETSECRET",))
    res.expect("FAIL", "does not look like an a2a key")
    assert res.code == 1
    res.expect("INFO", "claude-code probe skipped")
    # the antigravity probe is independent of the claude-code key: at most that one registration is made
    assert len(stub.requests("/sessions")) <= 1


def test_the_probe_runs_for_a_key_with_every_allowed_character(world, stub):
    key = "a2ak_test_abc123_A-b.c_d~e+f/g=h"
    world.key_file.write_text(key + "\n")
    world.key_file.chmod(0o600)
    world.write_agy(stub.url)
    ready(stub)
    res = world.run(url=stub.url, extra_secrets=("A-b.c_d~e+f/g=h",))
    res.expect("OK", "claude-code key accepted")
    assert stub.requests("/sessions")[0].headers["authorization"] == f"Bearer {key}"


@pytest.mark.parametrize(
    "extra_payload",
    [
        pytest.param("\n# rotated 2026-11\n", id="comment-second-line"),
        pytest.param("\n# rotated 2026-11", id="comment-second-line-no-nl"),
        pytest.param("\n\n", id="trailing-blank-line"),
        pytest.param("\nsecond line with spaces\n", id="second-line-text"),
    ],
)
def test_multiline_claude_key_file_is_a_fail_matching_mcp_headers(world, stub, extra_payload):
    world.key_file.write_text(world.claude_key + extra_payload)
    world.key_file.chmod(0o600)
    world.write_agy(stub.url)
    ready(stub, claude=session_reply(AGY_HANDLE))
    res = world.run(url=stub.url)
    res.expect("FAIL", "claude-code key file", "has more than one line")
    res.expect_none("OK", "claude-code key file first line looks like an a2a key")
    res.expect("INFO", "claude-code probe skipped")
    assert res.code == 1
    assert len(stub.requests("/sessions")) == 1  # antigravity only


def test_multiline_fallback_agy_and_override_key_files_all_fail(world, stub):
    # Legacy api-key fallback with 2nd line -> FAIL
    world.key_file.unlink()
    world.legacy_claude_file.write_text(world.claude_key + "\n# rotated 2026-11\n")
    world.legacy_claude_file.chmod(0o600)
    res_fb = world.run("--no-network")
    res_fb.expect("FAIL", "claude-code fallback key file", "has more than one line")
    assert res_fb.code == 1

    # Canonical antigravity.key with 2nd line -> FAIL
    world.legacy_claude_file.unlink()
    world.key_file.write_text(world.claude_key + "\n")
    world.key_file.chmod(0o600)
    world.agy_key_file.write_text(world.agy_key + "\n# rotated 2026-11\n")
    world.agy_key_file.chmod(0o600)
    res_agy = world.run("--no-network")
    res_agy.expect("FAIL", "antigravity key file", "has more than one line")
    res_agy.expect("OK", "claude-code key file first line looks like an a2a key")
    assert res_agy.code == 1

    # harnesses.claude-code.key_file override with 2nd line -> FAIL
    world.agy_key_file.write_text(world.agy_key + "\n")
    world.agy_key_file.chmod(0o600)
    override = world.tmp / "override-multiline.key"
    override.write_text(world.claude_key + "\n# rotated 2026-11\n")
    override.chmod(0o600)
    world.set_key_file("claude-code", override)
    res_ov = world.run("--no-network")
    res_ov.expect("FAIL", "claude-code key file", "has more than one line")
    assert res_ov.code == 1


def test_a2a_api_key_is_not_checked_or_warned_and_never_printed(world):
    value = "a2ak_test_envenv_ENVSECRETVALUE" + secrets.token_hex(4)
    for env_val in (value, None, "", "something-else"):
        res = world.run("--no-network", url="http://127.0.0.1:8120", A2A_API_KEY=env_val, extra_secrets=(value, "ENVSECRETVALUE"))
        assert "A2A_API_KEY" not in res.out
        assert (res.count("FAIL"), res.count("WARN")) == (0, 0), res.out


def test_claude_fallback_api_key_warns_with_migration_commands_and_still_probes(world, stub):
    world.key_file.unlink()
    world.legacy_claude_file.write_text(world.claude_key + "\n")
    world.legacy_claude_file.chmod(0o600)
    world.write_agy(stub.url)
    ready(stub)
    res = world.run(url=stub.url)
    assert res.code == 0
    res.expect("WARN", "claude-code canonical key file", "is missing; using one-release fallback")
    res.expect("INFO", "mkdir -p -m 700 ~/.config/a2a-coord/keys")
    res.expect("INFO", "mv ~/.config/a2a-coord/api-key ~/.config/a2a-coord/keys/claude-code.key")
    res.expect("INFO", "bin/a2a-doctor")
    res.expect("OK", "claude-code key accepted")
    assert stub.requests("/sessions")[0].headers["authorization"] == f"Bearer {world.claude_key}"


def test_claude_canonical_wins_over_legacy_api_key_without_warning(world, stub):
    legacy = throwaway_key()
    world.legacy_claude_file.write_text(legacy + "\n")
    world.legacy_claude_file.chmod(0o600)
    world.write_agy(stub.url)
    ready(stub)
    res = world.run(url=stub.url, extra_secrets=tuple(key_parts(legacy)))
    assert (res.count("FAIL"), res.count("WARN")) == (0, 0), res.out
    res.expect_none("WARN", "one-release fallback")
    assert stub.requests("/sessions")[0].headers["authorization"] == f"Bearer {world.claude_key}"


def test_claude_headers_helper_and_mcp_json_checks(world):
    script = copy_plugin(world.tmp)
    res = run_copy(world, script, "--no-network")
    res.expect("OK", "claude/mcp.json declares headersHelper pointing to bin/a2a-mcp-headers")
    res.expect("OK", "bin/a2a-mcp-headers present and executable")

    # (the mode of the helper is no longer compared with 0755: a group or other write bit on any script is the WARN
    # of the "bin/ is writable" check, tested in test_a_group_writable_script_is_a_warning_with_its_fix_and_the_clean_tree_is_ok)
    helper = script.parent / "a2a-mcp-headers"

    # Non-executable helper -> FAIL
    helper.chmod(0o644)
    res_nx = run_copy(world, script, "--no-network")
    res_nx.expect("FAIL", "bin/a2a-mcp-headers is not executable")
    assert res_nx.code == 1

    # Missing helper -> FAIL
    helper.unlink()
    res_miss = run_copy(world, script, "--no-network")
    res_miss.expect("FAIL", "bin/a2a-mcp-headers is missing")
    assert res_miss.code == 1

    # Missing headersHelper in claude/mcp.json -> FAIL
    mcp_json = script.parents[1] / "claude" / "mcp.json"
    mcp_json.write_text(json.dumps({"mcpServers": {"a2a-coord": {"type": "http", "url": "http://127.0.0.1:8120/mcp"}}}))
    res_nohh = run_copy(world, script, "--no-network")
    res_nohh.expect("FAIL", "claude/mcp.json does not declare headersHelper")
    assert res_nohh.code == 1


def test_a_key_file_named_in_config_json_is_the_one_checked(world):
    other = world.tmp / "elsewhere-key"
    other.write_text(world.claude_key + "\n")
    other.chmod(0o666)
    world.key_file.unlink()
    world.set_key_file("claude-code", other)
    res = world.run("--no-network")
    res.expect("FAIL", str(other), "lets group or other access it")
    res.expect_none("FAIL", "missing")


def test_a_key_file_named_by_the_environment_is_ignored_and_listed_never_checked(world):
    """A2A_KEY_FILE (and A2A_AGY_KEY_FILE) name nothing since WS-C: the canonical file is the one checked, the variable
    is a WARN that says which key to set, and a bad file behind it is never looked at."""
    other = world.tmp / "env-override.key"
    other.write_text(world.claude_key + "\n")
    other.chmod(0o666)
    res = world.run("--no-network", A2A_KEY_FILE=str(other), A2A_AGY_KEY_FILE=str(other))
    res.expect("WARN", "A2A_KEY_FILE is set in the environment: ignored; set harnesses.<harness>.key_file in config.json")
    res.expect("WARN", "A2A_AGY_KEY_FILE is set in the environment: ignored; set harnesses.<harness>.key_file in config.json")
    assert not res.has("FAIL", str(other)) and res.count("FAIL") == 0
    res.expect("OK", f"claude-code key file {world.key_file} mode 600")


def test_the_mcp_json_check_passes_without_jq_and_the_key_file_is_still_resolved(world):
    path = nojq_path(world.tmp / "nojq-mcp")
    res = world.run("--no-network", url="http://127.0.0.1:8120", PATH=f"{world.fakebin}:{path}")
    res.expect("OK", "claude/mcp.json declares headersHelper pointing to bin/a2a-mcp-headers")
    res.expect("FAIL", "jq not found")
    res.expect("OK", f"claude-code key file {world.key_file} mode 600")


# ---- agy ---------------------------------------------------------------------------------------


def test_a_missing_agy_file_is_a_warning_with_the_snippet_and_not_a_fail(world):
    world.agy_file.unlink()
    res = world.run("--no-network")
    res.expect("WARN", "agy entry not set up", str(world.agy_file), "does not exist")
    assert res.count("FAIL") == 0 and res.code == 0


def test_the_agy_snippet_is_printed_with_the_placeholder_and_the_effective_url(world):
    res = world.run("--no-network", url="http://127.0.0.1:9999")
    snippet = next(m for m in res.of("INFO") if m.startswith('{"mcpServers"'))
    assert json.loads(snippet) == {
        "mcpServers": {
            "a2a-coord": {
                "type": "http",
                "url": "http://127.0.0.1:9999/mcp",
                "headers": {"Authorization": "Bearer a2ak_REPLACE_WITH_YOUR_KEY"},
            }
        }
    }
    res.expect("INFO", "merge it into the existing mcpServers object", "by hand", "mode 0600", "the plugin never edits it")
    assert "a2ak_" not in snippet.replace("a2ak_REPLACE_WITH_YOUR_KEY", "")


def test_the_snippet_url_is_the_default_when_none_is_set(world):
    write_raw(world.config_file, "{}\n")  # valid, and it sets no server_url
    res = world.run("--no-network", url=None)
    assert any("http://127.0.0.1:8120/mcp" in m for m in res.of("INFO"))


@pytest.mark.parametrize(("mode", "wide"), [(0o600, False), (0o400, False), (0o644, True), (0o660, True), (0o666, True), (0o700, True)])
def test_the_agy_file_mode_is_checked_against_0600(world, mode, wide):
    world.agy_file.chmod(mode)
    try:
        res = world.run("--no-network")
    finally:
        world.agy_file.chmod(0o600)
    if wide and mode == 0o700:
        res.expect("WARN", "agy file", f"mode {mode:o}", "wider than 600", "holds a key")
    elif wide:
        res.expect("FAIL", "agy file", f"mode {mode:o}", "lets group or other access it", "holds a key")
    else:
        res.expect("OK", "agy file", f"mode {mode:o}")


@need_jq
def test_a_good_agy_entry_is_ok(world):
    world.write_agy("http://127.0.0.1:8120")
    res = world.run("--no-network", url="http://127.0.0.1:8120")
    res.expect("OK", "agy file has an a2a-coord server entry")
    res.expect("OK", "agy file holds an a2ak_ key")
    res.expect("OK", "agy entry url is http://127.0.0.1:8120/mcp")
    res.expect("OK", "agy entry has an Authorization header")
    assert not [m for m in res.of("WARN") if "agy" in m or "orphan" in m], res.out


def test_a_file_without_an_a2a_coord_entry_is_a_warning(world):
    world.agy_file.write_text(json.dumps({"mcpServers": {"obsidian": {"serverUrl": "http://127.0.0.1:1/mcp"}}}))
    world.agy_file.chmod(0o600)
    res = world.run("--no-network")
    res.expect("WARN", "agy entry not set up", "no a2a-coord server entry")
    assert res.count("FAIL") == 0


def test_an_empty_object_and_a_file_without_mcpservers_are_a_missing_entry(world):
    for content in ("{}", '{"mcpServers": null}', '{"mcpServers": []}', '{"other": {"a2a-coord": 1}}'):
        world.agy_file.write_text(content)
        res = world.run("--no-network")
        res.expect("WARN", "agy entry not set up")
        assert res.count("FAIL") == 0, content


@pytest.mark.parametrize(
    "mutate",
    [
        pytest.param(lambda c: c["mcpServers"]["a2a-coord"].pop("headers"), id="no-headers"),
        pytest.param(lambda c: c["mcpServers"]["a2a-coord"].update(headers={"Authorization": "Bearer nothing"}), id="header-without-a-key"),
        pytest.param(lambda c: c["mcpServers"]["a2a-coord"].update(headers={"Authorization": "Bearer a2ak_short"}), id="malformed-key"),
        pytest.param(lambda c: c["mcpServers"]["a2a-coord"].update(headers={"Authorization": "Bearer a2ak_REPLACE_WITH_YOUR_KEY"}), id="placeholder"),
    ],
)
def test_an_entry_without_a_usable_key_is_a_fail(world, mutate):
    config = agy_config("http://127.0.0.1:8120", world.agy_key)
    mutate(config)
    world.agy_file.write_text(json.dumps(config))
    res = world.run("--no-network")
    assert res.has("FAIL", "agy file"), res.out
    assert res.code == 1


def test_an_entry_without_a_key_is_a_fail_with_the_no_key_wording(world):
    world.agy_file.write_text(json.dumps(agy_config("http://127.0.0.1:8120", None, auth=False)))
    res = world.run("--no-network")
    res.expect("FAIL", "has an a2a-coord entry but no a2ak_ key")
    assert res.code == 1


def test_the_placeholder_key_is_a_fail_and_is_not_probed(world, stub):
    ready(stub)
    world.agy_key_file.unlink()
    config = agy_config(stub.url, "a2ak_REPLACE_WITH_YOUR_KEY")
    world.agy_file.write_text(json.dumps(config))
    res = world.run(url=stub.url)
    res.expect("FAIL", "still holds the placeholder key")
    res.expect("INFO", "antigravity probe skipped")
    assert len(stub.requests("/sessions")) == 1  # Claude's only


@need_jq
def test_an_entry_url_that_is_not_the_effective_server_url_is_a_warning_and_is_not_echoed(world):
    leaky = f"http://elsewhere.example/mcp?k={world.agy_key}"
    config = agy_config("http://127.0.0.1:8120", world.agy_key)
    config["mcpServers"]["a2a-coord"]["url"] = leaky
    world.agy_file.write_text(json.dumps(config))
    res = world.run("--no-network", url="http://127.0.0.1:8120")
    res.expect("WARN", "agy entry url is not http://127.0.0.1:8120/mcp")
    assert "elsewhere" not in res.out


@need_jq
def test_the_legacy_serverurl_key_counts_as_the_entry_url(world):
    config = agy_config("http://127.0.0.1:8120", world.agy_key)
    entry = config["mcpServers"]["a2a-coord"]
    entry["serverUrl"] = entry.pop("url")
    world.agy_file.write_text(json.dumps(config))
    res = world.run("--no-network", url="http://127.0.0.1:8120")
    res.expect("OK", "agy entry url is http://127.0.0.1:8120/mcp")


@need_jq
def test_a_first_key_that_is_not_the_entrys_key_is_a_warning(world):
    other = throwaway_key()
    config = agy_config(
        "http://127.0.0.1:8120",
        world.agy_key,
        servers_before={"obsidian": {"url": "http://127.0.0.1:1", "headers": {"Authorization": f"Bearer {other}"}}},
    )
    world.agy_file.write_text(json.dumps(config))
    res = world.run("--no-network", extra_secrets=tuple(key_parts(other)))
    res.expect("WARN", "another a2ak_ key before the one in the a2a-coord entry", "the hooks use only the a2a-coord entry key")


@need_jq
def test_a_file_that_is_not_valid_json_is_a_warning_and_the_text_checks_still_run(world):
    world.agy_file.write_text('{"mcpServers": {"a2a-coord": {"headers": {"Authorization": "Bearer ' + world.agy_key + '"}}},}')
    res = world.run("--no-network")
    res.expect("WARN", "not a valid JSON object")
    res.expect("OK", "agy file has an a2a-coord server entry")
    res.expect("OK", "holds an a2ak_ key")


def test_a_directory_at_the_agy_path_is_a_fail(world):
    world.agy_file.unlink()
    world.agy_file.mkdir()
    res = world.run("--no-network")
    res.expect("FAIL", "agy file", "is a directory")


@need_non_root
def test_an_unreadable_agy_file_is_a_warning(world):
    world.agy_file.chmod(0o000)
    try:
        res = world.run("--no-network")
    finally:
        world.agy_file.chmod(0o600)
    res.expect("WARN", "agy file", "not readable")
    assert res.count("FAIL") == 0


def test_the_agy_key_file_named_in_config_json_is_the_one_checked(world):
    other = world.tmp / "elsewhere-agy.key"
    other.write_text(world.agy_key + "\n")
    other.chmod(0o666)
    world.agy_key_file.unlink()
    world.set_key_file("antigravity", other)
    res = world.run("--no-network")
    res.expect("FAIL", str(other), "lets group or other access it")
    res.expect("OK", "antigravity key file first line looks like an a2a key")
    res.expect("OK", "antigravity key file and mcp_config.json literal match")
    res.expect_none("FAIL", "missing")


def test_agy_fallback_mcp_config_warns_with_migration_commands_and_still_probes(world, stub):
    world.agy_key_file.unlink()
    world.write_agy(stub.url)
    ready(stub)
    res = world.run(url=stub.url)
    assert res.code == 0
    res.expect("WARN", "antigravity canonical key file", "is missing; using one-release fallback")
    res.expect("INFO", "mkdir -p -m 700 ~/.config/a2a-coord/keys")
    res.expect("INFO", "jq -r '.mcpServers[\"a2a-coord\"].headers.Authorization' ~/.gemini/config/mcp_config.json")
    res.expect("INFO", "bin/a2a-doctor")
    res.expect("OK", "antigravity key accepted")
    assert stub.requests("/sessions")[1].headers["authorization"] == f"Bearer {world.agy_key}"


def test_agy_fallback_with_earlier_decoy_token_probes_a2a_coord_key_and_rejects_decoy_only(world, stub):
    """S3-SEC: fallback mode uses a2a-coord's key (never an earlier decoy token) for selection and probing."""
    world.agy_key_file.unlink()
    decoy = throwaway_key()
    cfg = agy_config(
        stub.url,
        world.agy_key,
        servers_before={"stale": {"url": "http://127.0.0.1:1", "headers": {"Authorization": f"Bearer {decoy}"}}},
    )
    world.agy_file.write_text(json.dumps(cfg))
    ready(stub)
    res = world.run(url=stub.url, extra_secrets=tuple(key_parts(decoy)))
    assert res.code == 0
    res.expect("WARN", "antigravity canonical key file", "is missing; using one-release fallback")
    res.expect("OK", "antigravity key accepted")
    if HAVE_JQ:
        res.expect("WARN", "another a2ak_ key before the one in the a2a-coord entry")
    assert stub.requests("/sessions")[1].headers["authorization"] == f"Bearer {world.agy_key}"

    # When a2a-coord holds only the placeholder while an earlier decoy has a key-shaped token,
    # fallback must NOT pick the decoy and must NOT probe it.
    stub.seen.clear()
    cfg_bad = agy_config(
        stub.url,
        "a2ak_REPLACE_WITH_YOUR_KEY",
        servers_before={"stale": {"url": "http://127.0.0.1:1", "headers": {"Authorization": f"Bearer {decoy}"}}},
    )
    world.agy_file.write_text(json.dumps(cfg_bad))
    res_bad = world.run(url=stub.url, extra_secrets=tuple(key_parts(decoy)))
    assert res_bad.code == 1
    res_bad.expect("FAIL", "antigravity canonical key file", "is missing")
    res_bad.expect("FAIL", "still holds the placeholder key")
    res_bad.expect("INFO", "antigravity probe skipped")
    assert len(stub.requests("/sessions")) == 1  # Claude's only, decoy never probed


@need_jq
def test_agy_hash_compare_matches_and_warns_when_differing_without_printing_keys(world, tmp_path_factory):
    # Matching (even without trailing newline in keys/antigravity.key) -> OK, 0 WARN
    world.agy_key_file.write_text(world.agy_key)
    res_ok = world.run("--no-network")
    res_ok.expect("OK", "antigravity key file and mcp_config.json literal match")
    res_ok.expect_none("WARN", "differ")

    # Differing -> WARN, neither key printed anywhere
    other = throwaway_key()
    world.write_agy("http://127.0.0.1:8120", key=other)
    res_diff = world.run("--no-network", extra_secrets=tuple(key_parts(other)))
    res_diff.expect("WARN", "antigravity key file and mcp_config.json literal differ")
    assert res_diff.code == 0

    # Verify hash tool receives key on stdin only, never argv/env
    log = tmp_path_factory.mktemp("hashlog") / "hash.log"
    real_sha = shutil.which("sha256sum")
    if real_sha:
        spy_body = f'{{ printf "ARGV:%s\\n" "$*"; env | sed "s/^/ENV:/"; }} >> "$A2A_HASH_LOG"\nexec {real_sha} "$@"\n'
        fake_tool(world.tmp / "hashspy", "sha256sum", spy_body)
        res_spy = world.run(
            "--no-network",
            snap=False,
            PATH=f"{world.tmp / 'hashspy'}:{world.fakebin}:{os.environ['PATH']}",
            A2A_HASH_LOG=str(log),
            extra_secrets=tuple(key_parts(other)),
        )
        res_spy.expect("WARN", "antigravity key file and mcp_config.json literal differ")
        spy_text = log.read_text()
        assert world.agy_key not in spy_text and other not in spy_text


def test_the_old_pre_z20_plugin_folder_file_is_an_orphan_warning_with_its_exact_path(world):
    old = world.home / ".gemini" / "config" / "plugins" / "coordination" / "mcp_config.json"
    old.parent.mkdir(parents=True)
    old.write_text(json.dumps({"mcpServers": {"a2a": {"url": "http://127.0.0.1:8120/mcp"}}}))
    old.chmod(0o600)
    res = world.run("--no-network")
    res.expect("WARN", "orphan", str(old), "delete it by hand")
    assert old.exists(), "the doctor deletes nothing"


def test_no_orphan_warning_without_the_old_file(world):
    res = world.run("--no-network")
    res.expect_none("WARN", "orphan entry")
    res.expect_none("WARN", "orphan file")


@need_jq
def test_another_a2a_server_entry_in_the_global_file_is_an_orphan_warning(world):
    config = agy_config(
        "http://127.0.0.1:8120",
        world.agy_key,
        servers_after={"a2a-old": {"url": "http://127.0.0.1:8120/mcp"}, "a2a": {"url": "x"}, "obsidian": {"url": "y"}},
    )
    world.agy_file.write_text(json.dumps(config))
    res = world.run("--no-network", url="http://127.0.0.1:8120")
    res.expect("WARN", "orphan entry", "besides a2a-coord: a2a-old (remove it by hand")
    assert not res.has("WARN", "orphan entry", "obsidian") and not res.has("WARN", "orphan entry", "a2a-old a2a")


@need_jq
def test_an_orphan_name_that_holds_a_key_is_shown_with_the_key_hidden(world):
    config = agy_config("http://127.0.0.1:8120", world.agy_key, servers_after={f"a2a-{world.claude_key}": {"url": "x"}})
    world.agy_file.write_text(json.dumps(config))
    res = world.run("--no-network", url="http://127.0.0.1:8120")
    res.expect("WARN", "orphan entry", "a2ak_<hidden>")


@need_jq
def test_a_lone_a2a_coord_entry_is_not_an_orphan(world):
    res = world.run("--no-network", url="http://127.0.0.1:8120")
    res.expect_none("WARN", "orphan")


def test_without_jq_the_entry_and_orphans_are_found_by_text_and_the_url_check_is_skipped(world):
    path = nojq_path(world.tmp / "nojq")
    config = agy_config("http://127.0.0.1:8120", world.agy_key, servers_after={"a2a-old": {"url": "x"}})
    config["mcpServers"]["a2a-coord"]["url"] = "http://wrong.example/mcp"
    world.agy_file.write_text(json.dumps(config))
    res = world.run("--no-network", url="http://127.0.0.1:8120", PATH=f"{world.fakebin}:{path}")
    res.expect("INFO", "jq is not installed")
    res.expect("OK", "agy file has an a2a-coord server entry")
    res.expect("OK", "agy file holds an a2ak_ key")
    res.expect("WARN", "orphan entry", "a2a-old")
    res.expect_none("WARN", "agy entry url")
    world.agy_file.write_text(json.dumps({"mcpServers": {"obsidian": {}}}))
    res = world.run("--no-network", PATH=f"{world.fakebin}:{path}")
    res.expect("WARN", "agy entry not set up")


# ---- the server --------------------------------------------------------------------------------


def test_healthz_200_is_ok(world, stub):
    res = green(world, stub)
    res.expect("OK", f"GET {stub.url}/healthz answered 200")


@pytest.mark.parametrize("status", [500, 503, 404, 302, 401])
def test_healthz_with_another_status_is_a_fail_with_the_status_and_the_hint_and_no_probe(world, stub, status):
    ready(stub)
    stub.script("/healthz", Reply(status, "SERVERTEXT-do-not-print"))
    res = world.run(url=stub.url, extra_secrets=("SERVERTEXT",))
    res.expect("FAIL", f"answered {status}", stub.url, "docker compose", "plugins/coordination")
    assert res.code == 1
    assert stub.requests("/sessions") == [], "no probe when the server is not healthy"
    res.expect("INFO", "probe sessions skipped")
    assert "SERVERTEXT" not in res.out


def test_healthz_with_nothing_listening_is_a_fail_no_answer_and_fast(world):
    start = time.monotonic()
    url = f"http://127.0.0.1:{free_port()}"
    res = world.run(url=url)
    assert time.monotonic() - start < 4
    res.expect("FAIL", "no answer", url, "docker compose")
    assert res.code == 1


def test_a_slow_server_is_cut_at_5_seconds_and_reported_as_no_answer(world, stub):
    ready(stub)
    stub.script("/healthz", Reply(200, "{}", delay=7))
    start = time.monotonic()
    res = world.run(url=stub.url)
    elapsed = time.monotonic() - start
    assert 4.5 < elapsed < 9, elapsed
    res.expect("FAIL", "no answer")


def test_a_probe_that_hangs_is_cut_at_5_seconds_too(world, stub):
    ready(stub, claude=Reply(201, "{}", delay=7))
    start = time.monotonic()
    res = world.run(url=stub.url)
    assert time.monotonic() - start < 14
    res.expect("FAIL", "claude-code registration: no answer")


@need_jq
def test_every_call_is_bounded_and_ignores_proxies(world, stub):
    """A proxy variable must not send a probe (and its key) anywhere else: `--noproxy '*'`."""
    ready(stub)
    world.write_agy(stub.url)
    res = world.run(url=stub.url, HTTP_PROXY="http://127.0.0.1:1", http_proxy="http://127.0.0.1:1", ALL_PROXY="http://127.0.0.1:1")
    res.expect("OK", "healthz answered 200")
    res.expect("OK", "claude-code key accepted")


@pytest.mark.parametrize("status", [401, 403])
def test_a_rejected_claude_key_is_a_fail(world, stub, status):
    ready(stub, claude=Reply(status, "SERVERTEXT"))
    res = world.run(url=stub.url, extra_secrets=("SERVERTEXT",))
    res.expect("FAIL", "the server rejected the claude-code key", str(status), "expired or revoked, run key rotate")
    assert res.code == 1


@pytest.mark.parametrize("status", [410, 400, 409, 429, 500])
def test_another_probe_status_is_a_fail_with_the_status_only(world, stub, status):
    ready(stub, claude=Reply(status, '{"detail":"SERVERTEXT"}'))
    res = world.run(url=stub.url, extra_secrets=("SERVERTEXT",))
    res.expect("FAIL", "claude-code registration failed with status", str(status))
    assert "SERVERTEXT" not in res.out
    # a failed registration is not ended
    assert len(stub.requests("/sessions/end")) <= 1  # only the antigravity probe's


@pytest.mark.parametrize(
    "reply",
    [
        pytest.param(Reply(201, "not json"), id="not-json"),
        pytest.param(Reply(201, "{}"), id="no-handle"),
        pytest.param(Reply(201, '{"handle": "<script>alert(1)</script>"}'), id="html-handle"),
        pytest.param(Reply(201, '{"handle": "claude-code@box/UPPER~3f2a9c1d"}'), id="bad-name"),
        pytest.param(Reply(201, '{"handle": "claude-code@box/x~3f2a9c1"}'), id="short-sid"),
        pytest.param(Reply(201, '{"handle": "claude-code@box/x~3F2A9C1D"}'), id="upper-sid"),
        pytest.param(Reply(200, '{"handle": "claude-code@other/x~3f2a9c1d"}'), id="another-card"),
        pytest.param(Reply(200, '{"handle": "antigravity@box/x~3f2a9c1d"}'), id="another-harness"),
        pytest.param(Reply(201, '{"handle": "claude-code@box/x~3f2a9c1d\\nSERVERTEXT"}'), id="newline"),
    ],
)
def test_a_registration_without_a_valid_handle_for_this_card_is_a_fail_and_prints_nothing_of_the_server(world, stub, reply):
    ready(stub, claude=reply)
    res = world.run(url=stub.url, extra_secrets=("SERVERTEXT", "alert(1)"))
    res.expect("FAIL", "not with a valid handle for card")
    assert "<script>" not in res.out and "other" not in res.out.replace("another", "").replace("group or other", ""), res.out
    assert res.code == 1


def test_a_probe_session_is_ended_and_a_failed_end_is_info(world, stub):
    ready(stub, end=Reply(404, "SERVERTEXT"))
    res = world.run(url=stub.url, extra_secrets=("SERVERTEXT",))
    res.expect("OK", "registered as")
    res.expect("INFO", "claude-code probe session could not be ended", "404")
    assert res.code in (0, 1) and not res.has("FAIL", "ended")


def test_the_end_request_is_not_sent_for_a_failed_registration(world, stub):
    ready(stub, claude=Reply(401, ""), agy_reply=Reply(401, ""))
    world.run(url=stub.url)
    assert stub.requests("/sessions/end") == []


def test_the_default_cards_are_computed_from_the_host_name_like_the_hook_scripts(world, stub):
    fake_tool(world.tmp / "host", "uname", 'echo "Box.Example.Org"\n')
    ready(stub)
    res = world.run(url=stub.url, A2A_CARD=None, A2A_AGY_CARD=None, PATH=f"{world.tmp / 'host'}:{world.fakebin}:{os.environ['PATH']}")
    res.expect("OK", "registered as", CLAUDE_HANDLE)
    res.expect("OK", "registered as", AGY_HANDLE)
    assert [json.loads(r.body)["card"] for r in stub.requests("/sessions")] == [CLAUDE_CARD, AGY_CARD]


def test_a_host_name_with_odd_characters_is_reduced_like_the_hooks_do(world, stub):
    """With no card in config.json (null) the card is derived from `uname -n`, reduced to the card grammar."""
    fake_tool(world.tmp / "host", "uname", 'echo "My_Box.local"\n')
    ready(stub, claude=session_reply("claude-code@my-box/doctor-1~3f2a9c1d"), agy_reply=session_reply("antigravity@my-box/doctor-2~3f2a9c1e"))
    world.set_card("claude-code", None)
    world.set_card("antigravity", None)
    res = world.run(url=stub.url, PATH=f"{world.tmp / 'host'}:{world.fakebin}:{os.environ['PATH']}")
    assert [json.loads(r.body)["card"] for r in stub.requests("/sessions")] == ["claude-code@my-box", "antigravity@my-box"], res.out


@pytest.mark.parametrize("card", ["Claude-Code@box", "claude-code", "claude-code@", "@box", "claude code@box", "-x@box", "claude-code@bo_x", "a" * 40 + "@box"])
def test_an_invalid_claude_card_makes_the_file_invalid_and_nothing_is_probed(world, stub, card):
    """The schema checks the card (the same pattern the doctor used for the probe), so a bad card is a config.json problem
    that names the key: the whole file is refused and no probe is made at all (both harnesses read the same file)."""
    ready(stub)
    world.edit(lambda d: d["harnesses"]["claude-code"].__setitem__("card", card))
    res = world.run(url=None)
    res.expect("FAIL", "config.json is invalid:", "harnesses.claude-code.card: expected a card")
    assert stub.requests("/sessions") == []
    assert res.code == 1


@pytest.mark.parametrize("card", ["claude-code@box", "antigravity", "antigravity@", "antigravity@Box", "antigravity@-x", "antigravity@bo_x", "antigravity@" + "a" * 33])
def test_an_invalid_agy_card_makes_the_file_invalid_and_nothing_is_probed(world, stub, card):
    ready(stub)
    world.set_url(stub.url)
    world.edit(lambda d: d["harnesses"]["antigravity"].__setitem__("card", card))
    res = world.run(url=None)
    if card == "claude-code@box":  # a well-formed card of the wrong harness: the schema accepts it, the probe does not
        res.expect("FAIL", "antigravity card claude-code@box is not a valid card", "set harnesses.antigravity.card in config.json")
        assert len(stub.requests("/sessions")) == 1  # claude-code's only
    else:
        res.expect("FAIL", "config.json is invalid:", "harnesses.antigravity.card: expected a card")
        assert stub.requests("/sessions") == []
    assert res.code == 1


@pytest.mark.parametrize("harness", ["claude-code", "antigravity"])
def test_a_host_name_that_gives_no_valid_card_is_a_fail_naming_the_key_and_that_harness_is_not_probed(world, stub, harness):
    fake_tool(world.tmp / "host", "uname", 'echo ""\n')
    ready(stub)
    world.set_card("claude-code", None)
    world.set_card("antigravity", None)
    res = world.run(url=stub.url, PATH=f"{world.tmp / 'host'}:{world.fakebin}:{os.environ['PATH']}")
    res.expect("FAIL", f"{harness} card", "is not a valid card", f"set harnesses.{harness}.card in config.json")
    assert stub.requests("/sessions") == []


def test_with_no_usable_claude_key_only_the_agy_probe_runs(world, stub):
    ready(stub, claude=session_reply(AGY_HANDLE))  # the first registration is antigravity's now
    world.key_file.unlink()
    res = world.run(url=stub.url)
    res.expect("INFO", "claude-code probe skipped")
    res.expect("OK", "antigravity key accepted")
    assert [json.loads(r.body)["card"] for r in stub.requests("/sessions")] == [AGY_CARD]


def test_with_no_agy_key_only_the_claude_probe_runs(world, stub):
    ready(stub)
    world.agy_key_file.unlink()
    world.agy_file.unlink()
    res = world.run(url=stub.url)
    res.expect("INFO", "antigravity probe skipped")
    res.expect("OK", "claude-code key accepted")
    assert [json.loads(r.body)["card"] for r in stub.requests("/sessions")] == [CLAUDE_CARD]


@pytest.mark.parametrize("status", [401, 403])
def test_a_rejected_agy_key_is_a_fail_naming_agy(world, stub, status):
    ready(stub, agy_reply=Reply(status, ""))
    res = world.run(url=stub.url)
    res.expect("OK", "claude-code key accepted")
    res.expect("FAIL", "the server rejected the antigravity key", str(status), "expired or revoked, run key rotate")


def test_the_agy_key_is_the_a2a_coord_entries_token_and_goes_to_the_server(world, stub):
    other = throwaway_key()
    world.agy_key_file.unlink()
    config = agy_config(stub.url, world.agy_key, servers_before={"first": {"headers": {"Authorization": f"Bearer {other}"}}})
    world.agy_file.write_text(json.dumps(config))
    ready(stub)
    world.run(url=stub.url, extra_secrets=tuple(key_parts(other)))
    assert stub.requests("/sessions")[1].headers["authorization"] == f"Bearer {world.agy_key}"


# ---- secrets, writes, and the two harnesses that are never started -----------------------------


@pytest.mark.parametrize("which", ["claude", "agy"])
def test_a_key_is_never_in_any_process_argument_list_or_a_childs_environment(world, stub, which):
    """The sampler of the agy hook tests: while the doctor runs (the stub holds each answer for a
    while, so each curl lives long enough to be seen), no process's argument list holds the key and no
    descendant's environment holds it either, with `A2A_API_KEY` set in the doctor's own environment."""
    world.write_agy(stub.url)
    ready(stub)
    for path in ("/healthz", "/sessions", "/sessions/state", "/sessions/end"):
        replies = stub._scripts[path]
        for r in replies:
            r.delay = 0.3
    key = world.claude_key if which == "claude" else world.agy_key
    # No A2A_API_KEY in this environment: a forked subshell shows its parent's initial environment in
    # /proc, so the sampler cannot tell it from a child that really holds it. The test below, with a fake
    # curl and `A2A_API_KEY` set, covers that variable.
    env = world.env(stub.url, A2A_API_KEY=None)
    proc = subprocess.Popen([DASH, str(doctor_path())], stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, env=env, cwd=world.cwd)
    hits, samples = agy.sample_for_secret(proc, key, interval=0.01)
    out, err = proc.communicate(timeout=30)
    assert samples >= 5, samples
    assert hits == [], hits
    assert proc.returncode == 0, out
    assert "registered as" in out and key not in out + err


@need_jq
def test_a_fake_curl_sees_the_key_on_stdin_only_and_every_call_is_bounded(world, tmp_path_factory):
    """A curl that records its argument list, its environment and its stdin: the key is on stdin
    (`-K -`), nowhere else, and every call has the options the hooks use."""
    log_dir = tmp_path_factory.mktemp("curlog")
    log = log_dir / "curl.log"
    body = (
        'for a; do last=$a; case $prev in --data) data=$a ;; esac; prev=$a; done\n'
        '{ printf "ARGV:"; for a; do printf " [%s]" "$a"; done; printf "\\n"; env | sed "s/^/ENV:/"; printf "STDIN:\\n"; cat; printf "\\nEND\\n"; } >> "$A2A_TEST_LOG"\n'
        'case $last in\n'
        '  */healthz) printf 200 ;;\n'
        '  */sessions/state) printf 200 ;;\n'
        '  */sessions/end) printf 200 ;;\n'
        '  */sessions) case $data in\n'
        '      *antigravity@box*) printf \'{"handle":"antigravity@box/doctor-2~3f2a9c1e"}\\n201\' ;;\n'
        '      *) printf \'{"handle":"claude-code@box/doctor-1~3f2a9c1d"}\\n201\' ;;\n'
        '    esac ;;\n'
        'esac\n'
    )
    fake_tool(world.tmp / "fakecurl", "curl", body)
    world.write_agy("http://127.0.0.1:8120")
    res = world.run(
        snap=False,
        url="http://127.0.0.1:8120",
        PATH=f"{world.tmp / 'fakecurl'}:{world.fakebin}:{os.environ['PATH']}",
        A2A_TEST_LOG=str(log),
    )
    text = log.read_text()
    assert res.has("OK", "claude-code key accepted")
    argv_lines = [line for line in text.splitlines() if line.startswith("ARGV:")]
    env_lines = [line for line in text.splitlines() if line.startswith("ENV:")]
    assert len(argv_lines) >= 5  # healthz, two registrations, two ends
    for secret in world.secrets:
        assert not any(secret in line for line in argv_lines), "a key is in a curl argument list"
        assert not any(secret in line for line in env_lines), "a key is in a curl environment"
    assert not any(line.startswith("ENV:A2A_API_KEY") for line in env_lines)
    for line in argv_lines:
        assert line.startswith("ARGV: [-q]"), line
        for part in ("[--proto] [=http,https]", "[--noproxy] [*]", "[--connect-timeout] [2]", "[--max-time] [5]"):
            assert part in line, (part, line)
    stdin_headers = re.findall(r'^header = "Authorization: Bearer (\S+)"$', text, re.MULTILINE)
    assert stdin_headers.count(world.claude_key) >= 2  # register and end
    assert any(h == world.agy_key for h in stdin_headers)
    assert all("-K" in line and "[-]" in line for line in argv_lines if "/healthz" not in line)
    assert not any("Authorization" in line for line in argv_lines)


@pytest.mark.parametrize("scenario", ["green", "no-key", "bad-url", "refused", "rejected"])
def test_the_doctor_writes_nothing_and_changes_nothing_under_the_temporary_tree(world, stub, scenario):
    """`World.run` compares the whole tree (HOME, TMPDIR, the working directory, the key files with
    their modes and mtimes) before and after; this runs it through every kind of outcome."""
    ready(stub)
    old = world.home / ".gemini" / "config" / "plugins" / "coordination" / "mcp_config.json"
    old.parent.mkdir(parents=True)
    old.write_text("{}")
    (world.cfg / "settings").mkdir()
    url: str | None = stub.url
    if scenario == "no-key":
        world.key_file.unlink()
    elif scenario == "bad-url":
        world.edit(lambda d: d["client"].__setitem__("server_url", "ftp://nope"))  # the schema refuses it
        url = None
    elif scenario == "refused":
        url = f"http://127.0.0.1:{free_port()}"
    elif scenario == "rejected":
        ready(stub, claude=Reply(401, ""), agy_reply=Reply(401, ""))
    world.key_file.chmod(0o644) if scenario == "green" and world.key_file.exists() else None
    before_key = world.key_file.stat().st_mtime_ns if world.key_file.exists() else None
    before_agy = world.agy_file.stat().st_mtime_ns
    world.run(url=url)
    assert not (world.tmpdir.exists() and any(world.tmpdir.iterdir())), "a temporary file was left"
    assert not any(world.cwd.iterdir())
    assert world.agy_file.stat().st_mtime_ns == before_agy
    if before_key is not None:
        assert world.key_file.stat().st_mtime_ns == before_key
    assert old.read_text() == "{}", "the orphan file is reported, never deleted"


def test_the_doctor_never_starts_agy_or_claude_even_with_both_on_the_path_first(world, stub):
    """`World.run` plants a fake `agy` and `claude` first on PATH and fails on a marker; this makes the
    point once more with the most thorough run, the fakes executable and `$0` visible."""
    for name in ("agy", "claude"):
        assert os.access(world.fakebin / name, os.X_OK)
    green(world, stub)
    assert list(world.markers.iterdir()) == []


def test_the_doctor_leaves_the_environment_variable_out_of_every_child(world, tmp_path_factory):
    """`A2A_API_KEY` is unset so no child sees it: a fake `sed` (run by the doctor) sees no such variable."""
    log_dir = tmp_path_factory.mktemp("envlog")
    log = log_dir / "env.log"
    fake_tool(world.tmp / "spy", "sed", f'env >> "$A2A_TEST_LOG"\nexec {shutil.which("sed")} "$@"\n')
    world.run(
        "--no-network",
        snap=False,
        PATH=f"{world.tmp / 'spy'}:{world.fakebin}:{os.environ['PATH']}",
        A2A_TEST_LOG=str(log),
        A2A_API_KEY="some-env-secret",
        extra_secrets=("some-env-secret",),
    )
    assert log.exists() and log.read_text()
    assert "A2A_API_KEY" not in log.read_text()


def test_an_imported_variable_of_the_same_name_as_a_secret_holder_does_not_reach_a_child(world, tmp_path_factory):
    log_dir = tmp_path_factory.mktemp("envlog2")
    log = log_dir / "env.log"
    fake_tool(world.tmp / "spy", "sed", f'env >> "$A2A_TEST_LOG"\nexec {shutil.which("sed")} "$@"\n')
    world.run(
        "--no-network",
        snap=False,
        PATH=f"{world.tmp / 'spy'}:{world.fakebin}:{os.environ['PATH']}",
        A2A_TEST_LOG=str(log),
        dr_ckey="imported",
        dr_atok="imported",
    )
    text = log.read_text()
    assert world.claude_key not in text and world.agy_key not in text
    assert "dr_ckey" not in text and "dr_atok" not in text


# ---- dash and bash --posix ---------------------------------------------------------------------


@need_jq
@pytest.mark.skipif(BASH is None, reason="bash is not installed")
def test_it_runs_under_bash_posix_and_prints_what_dash_prints(world, stub):
    world.write_agy(stub.url)
    ready(stub)
    dash = world.run(url=stub.url)
    ready(stub)
    bash = world.run(url=stub.url, runner=[BASH, "--posix"])
    assert bash.proc.returncode == dash.proc.returncode
    assert bash.out == dash.out


@pytest.mark.skipif(BASH is None, reason="bash is not installed")
def test_bash_posix_gives_the_same_output_for_a_broken_install(world, stub):
    world.key_file.write_text("nonsense\n")
    world.key_file.chmod(0o644)
    world.agy_file.chmod(0o666)
    (world.cfg / "settings").mkdir()
    ready(stub)
    dash = world.run(url=stub.url)
    ready(stub)
    bash = subprocess.run([BASH, "--posix", str(doctor_path())], capture_output=True, text=True, env=world.env(stub.url), cwd=world.cwd, check=False, timeout=60)
    assert bash.returncode == dash.code == 1
    assert bash.stdout == dash.out
    assert bash.stderr == ""


@pytest.mark.skipif(BASH is None, reason="bash is not installed")
def test_bash_posix_runs_the_usage_error_too(world):
    bash = subprocess.run([BASH, "--posix", str(doctor_path()), "--nope"], capture_output=True, text=True, env=world.env("http://127.0.0.1:1"), check=False, timeout=30)
    assert bash.returncode == 2 and bash.stdout == ""


# ---- the script itself --------------------------------------------------------------------------


def source_lines() -> list[str]:
    return doctor_path().read_text().splitlines()


def code() -> str:
    return "\n".join(line for line in source_lines() if not line.lstrip().startswith("#"))


def code_without_strings() -> str:
    """The code with every quoted string emptied (`''` and `""`), by a small shell-aware scan: a quote of the other kind
    inside a string (an apostrophe in a message, a double quote in a jq program) does not start a new string."""
    text = code()

    def skip_double(i: int) -> int:  # `i` is after the opening quote; returns the index after the closing one
        while i < len(text):
            if text[i] == "\\":
                i += 2
            elif text[i] == '"':
                return i + 1
            elif text.startswith("$(", i) and not text.startswith("$((", i):
                i = skip_command(i + 2)
            else:
                i += 1
        return i

    def skip_command(i: int) -> int:  # `i` is after `$(`; quoting starts afresh inside it
        depth = 1
        while i < len(text):
            ch = text[i]
            if ch == "'":
                i = text.find("'", i + 1) + 1 or len(text)
            elif ch == '"':
                i = skip_double(i + 1)
            elif ch == "\\":
                i += 2
            else:
                depth += (ch == "(") - (ch == ")")
                i += 1
                if depth == 0:
                    return i
        return i

    out: list[str] = []
    i = 0
    while i < len(text):
        ch = text[i]
        if ch == "'":
            out.append("''")
            i = text.find("'", i + 1) + 1 or len(text)
        elif ch == '"':
            out.append('""')
            i = skip_double(i + 1)
        elif ch == "\\" and i + 1 < len(text):
            out.append(text[i : i + 2])
            i += 2
        elif ch == "#" and (i == 0 or text[i - 1] in " \t\n;"):  # a trailing comment may hold an apostrophe
            i = text.find("\n", i) if "\n" in text[i:] else len(text)
        else:
            out.append(ch)
            i += 1
    return "".join(out)


def test_the_doctor_is_posix_sh_executable_and_not_a_hook_script():
    path = doctor_path()
    assert path.read_text().startswith("#!/bin/sh\n")
    assert os.access(path, os.X_OK)


def test_the_doctor_parses_under_dash():
    r = subprocess.run([DASH, "-n", str(doctor_path())], capture_output=True, text=True, check=False)
    assert r.returncode == 0, r.stderr


def test_the_doctor_is_shellcheck_clean_at_style_level():
    if shutil.which("shellcheck") is None:
        pytest.skip("shellcheck is not installed")
    r = subprocess.run(["shellcheck", "-s", "sh", "-S", "style", str(doctor_path())], capture_output=True, text=True, check=False)
    assert r.returncode == 0, r.stdout + r.stderr


def test_the_doctor_has_no_bashism():
    text = code_without_strings()
    for bashism in ("local ", "function ", "<<<", "&>", "${!", "declare ", "read -p", "echo -e", "==", "$RANDOM", "set -o pipefail", "<(", ">("):
        assert bashism not in text, bashism
    assert not re.search(r"^\s*source\s", text, re.MULTILINE)
    assert not re.search(r"\[\[(?!:)", text)
    assert not re.search(r"(?<!:)\]\]", text)


def test_the_doctor_reads_config_json_the_way_the_hooks_do():
    """The doctor sources the same lib, validates with its `a2a_validate_config` and reads effective values with its
    `a2a_jq_config` (the one jq program of the hooks); it reads no tunable from the environment."""
    text = code()
    assert "LC_ALL=C" in text
    assert re.search(r'\. "\$DIR/a2a-lib\.sh"', text)
    lines = text.splitlines()
    sourced = next(i for i, line in enumerate(lines) if re.search(r'\. "\$DIR/a2a-lib\.sh"', line))
    validated = next(i for i, line in enumerate(lines) if "a2a_validate_config" in line)
    effective = next(i for i, line in enumerate(lines) if "a2a_jq_config effective" in line)
    assert sourced < validated < effective
    assert "unset A2A_API_KEY" in text
    assert "export" not in re.sub(r"export LC_ALL", "", code_without_strings()), "only LC_ALL is exported"
    for old in ("A2A_SERVER_URL", "A2A_KEY_FILE", "A2A_CARD", "A2A_AGY_KEY_FILE", "A2A_AGY_CARD"):
        assert f"${{{old}" not in text and f"${old}" not in text, f"{old} is read from the environment"
    for name in ("A2A_C_SERVER_URL", "A2A_C_CARD", "A2A_C_KEY_FILE"):
        assert name not in text, "the doctor takes its values from `a2a_jq_config effective`, not from a2a_load_config"


def curl_calls() -> list[str]:
    """Each curl invocation with its continuation lines."""
    calls: list[str] = []
    lines = code().splitlines()
    i = 0
    while i < len(lines):
        if re.search(r"\bcurl\b\s+-q", lines[i]):
            call = lines[i]
            while call.rstrip().endswith("\\") and i + 1 < len(lines):
                i += 1
                call += "\n" + lines[i]
            calls.append(call)
        i += 1
    return calls


def test_every_curl_call_is_bounded_protocol_limited_and_ignores_proxies():
    calls = curl_calls()
    assert len(calls) == 4, calls  # healthz, the probe registration, state route, the probe end
    for call in calls:
        for needle in ("--proto '=http,https'", "--connect-timeout 2", "--max-time 5", "--noproxy '*'"):
            assert needle in call, (needle, call)
    bare = code_without_strings()
    for m in re.finditer(r"\bcurl\b", bare):
        assert bare[: m.start()].endswith("command -v ") or bare[m.end() :].startswith(" -q"), "every curl starts with -q"


def test_a_key_only_reaches_curl_on_stdin():
    text = code()
    assert not re.search(r"-H\s+['\"]?Authorization", text)
    assert "--header" not in text
    for call in curl_calls():
        assert not re.search(r"\s-u\s|--user|--oauth2", call), call
        if "/sessions" in call:
            assert "-K -" in call
    assert text.count('header = "Authorization: Bearer %s') == 3
    assert not re.search(r"echo[^\n]*\$(pr_key|dr_ckey|dr_atok)", text)


def test_nothing_in_the_doctor_writes_runs_the_harnesses_or_evaluates_text():
    bare = code_without_strings()
    assert not re.search(r"\b(chmod|chown|mkdir|touch|rm|mv|cp|tee|ln|install|dd|mktemp|truncate)\s", bare), "a command that writes"
    assert not re.search(r"\b(eval|exec|trap|set\s+-[a-z]*[eu])\b", bare)
    assert not re.search(r"(^|[\s;|&(])(agy|claude)(\s|$)", bare), "a harness command"
    targets = [t.rstrip(");") for t in re.findall(r"\d?>>?\s*(\S+)", bare)]
    assert set(targets) <= {"/dev/null", "&1", "&2"}, targets
    assert "sd -i" not in bare and "sed -i" not in bare


def test_every_key_holder_is_unset_before_it_is_assigned_and_no_secret_is_echoed():
    text = code()
    assert "unset dr_ckey dr_akey dr_hkey dr_fbtok dr_atok dr_ctok dr_etok dr_eauth dr_mcp_key dr_pkey pr_key A2A_AGY_KEY" in text
    assert text.index("set +x") < text.index("unset A2A_API_KEY"), "set +x comes before anything that handles a key"
    for line in text.splitlines():
        if re.match(r"\s*(info|ok|warn|fail)\b", line):
            assert not re.search(r"\$\{?(dr_ckey|dr_akey|dr_hkey|dr_fbtok|dr_atok|dr_ctok|dr_etok|dr_mcp_key|dr_pkey|pr_key|A2A_AGY_KEY|KEY)\b", line), line


def test_the_doctor_output_is_ascii_only_in_the_source_too():
    assert doctor_path().read_bytes().isascii()


# ---- review findings of PR #105 (Opus) ---------------------------------------------------------

HOLDERS = ("dr_ckey", "dr_akey", "dr_hkey", "dr_fbtok", "dr_atok", "dr_ctok", "dr_etok", "dr_eauth", "dr_mcp_key", "dr_pkey", "pr_key", "A2A_AGY_KEY")


def test_no_imported_secret_holder_reaches_a_child_on_the_probe_path_either(world, stub, tmp_path_factory):
    """The first fix unset three of the five holders and the test only imported two of them with
    --no-network: `pr_key` (the raw key) and `dr_eauth` (the whole Bearer header value) stayed exported
    when imported, and every curl, grep and jq child received the key. All five names are imported here
    and the probe path runs against the stub."""
    log = tmp_path_factory.mktemp("envlog3") / "env.log"
    world.write_agy(stub.url)
    ready(stub)
    spies = world.tmp / "spies"
    for name in ("curl", "grep", "jq", "sed"):
        real = shutil.which(name)
        if real:
            fake_tool(spies, name, f'env >> "$A2A_TEST_LOG"\nexec {real} "$@"\n')
    imported = {name: "imported-" + name for name in HOLDERS}
    res = world.run(url=stub.url, snap=False, PATH=f"{spies}:{world.fakebin}:{os.environ['PATH']}", A2A_TEST_LOG=str(log), **imported)
    text = log.read_text()
    assert text, "the spies ran"
    for name in HOLDERS:
        assert f"{name}=" not in text, f"{name} reached a child"
    assert world.claude_key not in text and world.agy_key not in text, "a key reached a child's environment"
    assert res.count("OK") > 0


@pytest.mark.parametrize("flag", ["-x"])
def test_a_shell_trace_does_not_print_a_key(world, stub, flag):
    """`sh -x a2a-doctor` is what a user runs when a script misbehaves, and pastes into an issue."""
    world.write_agy(stub.url)
    ready(stub)
    res = world.run(url=stub.url, runner=[DASH, flag], snap=False)
    assert world.claude_key not in res.proc.stderr and world.agy_key not in res.proc.stderr
    assert world.claude_key not in res.out and world.agy_key not in res.out
    res = world.run("--no-network", runner=[DASH, flag], snap=False)
    assert world.claude_key not in res.proc.stderr and world.agy_key not in res.proc.stderr


def test_a_trace_in_shellopts_does_not_print_a_key_under_bash(world, stub):
    if BASH is None:
        pytest.skip("bash is not installed")
    world.write_agy(stub.url)
    ready(stub)
    res = world.run(url=stub.url, runner=[BASH, "--posix", "-x"], snap=False)
    assert world.claude_key not in res.proc.stderr and world.agy_key not in res.proc.stderr


# ---- AW4 (Z23): the agy idle-wake listener and its skill --------------------------------------------


def test_a_missing_agy_listener_is_a_fail(world):
    script = copy_plugin(world.tmp)
    (script.parent / "a2a-agy-listen").unlink()
    res = run_copy(world, script, "--no-network")
    res.expect("FAIL", "a2a-agy-listen is missing")
    assert res.code == 1


def test_an_agy_listener_that_is_not_executable_is_a_fail(world):
    script = copy_plugin(world.tmp)
    (script.parent / "a2a-agy-listen").chmod(0o644)
    res = run_copy(world, script, "--no-network")
    res.expect("FAIL", "a2a-agy-listen is not executable")
    res.expect("OK", "a2a-agy-pending present and executable")


def test_a_missing_wake_skill_is_a_warning_not_a_fail(world):
    script = copy_plugin(world.tmp)  # the copy has no skills/ folder
    res = run_copy(world, script, "--no-network")
    res.expect("WARN", "skills/a2a-wake/SKILL.md not found")
    res.expect("WARN", "skills/to/SKILL.md not found")
    assert res.code == 0, res.out


def test_a_missing_to_config_is_a_fail(world):
    script = copy_plugin(world.tmp)
    (script.parent / "a2a-to-config").unlink()
    res = run_copy(world, script, "--no-network")
    res.expect("FAIL", "a2a-to-config is missing")
    assert res.code == 1
