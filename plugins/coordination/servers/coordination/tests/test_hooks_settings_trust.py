"""S3-SEC m3 (Opus whole-surface review, finding m3), as it stands since WS-C: the hooks trust config.json and
the server URL.

Before: a settings file the user owns was read whatever its mode, and every hook sent the bearer key to ANY
`http://` host. A permission slip on the file (mode 0664, another member of the group writes the server URL
as `http://attacker:8120`) leaked the key in cleartext. Now, for `config.json`:

- (a) `a2a_load_config` refuses the file when its mode has a group or other write bit, or it is a symlink
  whose target has one or is not the user's. It prints nothing, returns 1 and sets the constants
  `A2A_CFG_NOTE` (one of a few constant texts, never a path or a value) and `A2A_CFG_LOG` (the note, the file
  path and the fix; never any file content). A refused file is NOT replaced by a default: no URL, no request;
  a hook that prints a line prints the constant `A2A_CFG_HOOK_LINE`;
- (b) `a2a_url_check` lets `http://` through only for 127.0.0.1, localhost and [::1] (the documented dev
  case, optional port); any other host must be `https://`. Every hook script uses it and, on a refusal,
  exits 0 without a request.

A fake `curl` first on PATH records its arguments and its stdin, and exits 7: no test here can reach a real
server (the live stack listens on 127.0.0.1:8120). The stub server is used for the controls, where a trusted
file or URL must still work. Every untrusted-file case, the missing-file case and the jq cases of every
hook script are in `tests/test_hook_config_failures.py`.
"""

from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path

import agy_hook_helpers as agy
import hook_helpers as hh
import pytest
from conftest import PLUGIN_DIR
from hook_config import CONSTANT_LINE, config_env, write_config
from hook_helpers import hook_env, stub  # noqa: F401  (fixtures)

pytestmark = pytest.mark.hooks

LIB = PLUGIN_DIR / "bin" / "a2a-lib.sh"
NOTE = "config.json is not trusted: not your own file, or group or other can write it"
DEFAULT_URL = "http://127.0.0.1:8120"


@pytest.fixture(autouse=True)
def _need_lib():
    if not LIB.is_file():
        pytest.skip(f"{LIB} is not present (the image build runs the suite with only src/ and tests/)")
    if shutil.which("dash") is None:
        pytest.skip("dash is not installed")


DRIVER = r"""
. "$1"
a2a_load_config claude-code "${1%/*}"
echo "rc=$?"
echo "note=<${A2A_CFG_NOTE:-unset}>"
echo "url=<${A2A_C_SERVER_URL-unset}>"
"""


def run_driver(config: Path, driver: str = DRIVER, **env: str) -> subprocess.CompletedProcess[str]:
    full = {"PATH": os.environ.get("PATH", "/usr/bin:/bin"), "HOME": str(config.parent / "nohome"), **config_env(config)}
    full.update(env)
    return subprocess.run(
        [shutil.which("dash") or "dash", "-c", driver, "dash", str(LIB)], capture_output=True, text=True, env=full, timeout=30, check=False
    )


def url_doc(path: Path, url: str = "http://127.0.0.1:1", mode: int = 0o600) -> Path:
    return write_config(path, client={"server_url": url}, mode=mode)


# ---- (a) the config file ---------------------------------------------------------------------


@pytest.mark.parametrize("mode", [0o620, 0o660, 0o602, 0o606, 0o666, 0o664, 0o775, 0o722])
def test_a_config_file_writable_by_group_or_other_is_refused_and_says_so_once(tmp_path, mode):
    cfg = url_doc(tmp_path / "config.json", mode=mode)
    r = run_driver(cfg)
    assert r.stderr == ""
    assert r.stdout.splitlines() == ["rc=1", f"note=<{NOTE}>", "url=<unset>"]


@pytest.mark.parametrize("mode", [0o600, 0o400, 0o640, 0o644, 0o444, 0o700])
def test_a_config_file_without_a_group_or_other_write_bit_is_read(tmp_path, mode):
    cfg = url_doc(tmp_path / "config.json", mode=mode)
    r = run_driver(cfg)
    assert r.stdout.splitlines() == ["rc=0", "note=<unset>", "url=<http://127.0.0.1:1>"]


def test_a_missing_config_file_is_refused_with_its_own_note_and_no_default(tmp_path):
    r = run_driver(tmp_path / "absent.json")
    assert r.stdout.splitlines() == ["rc=1", "note=<config.json is missing>", "url=<unset>"], "no silent default URL"


def test_a_symlink_to_a_group_writable_target_is_refused(tmp_path):
    target = url_doc(tmp_path / "real.json", mode=0o664)
    link = tmp_path / "config.json"
    link.symlink_to(target)
    r = run_driver(link)
    assert r.stdout.splitlines() == ["rc=1", f"note=<{NOTE}>", "url=<unset>"]


def test_a_symlink_to_a_private_target_is_read(tmp_path):
    """A dotfile manager that links the file in (stow) keeps working: the mode that counts is the target's."""
    target = url_doc(tmp_path / "real.json", mode=0o600)
    link = tmp_path / "config.json"
    link.symlink_to(target)
    assert run_driver(link).stdout.splitlines() == ["rc=0", "note=<unset>", "url=<http://127.0.0.1:1>"]


def foreign_file(tmp: Path) -> Path:
    """A file the user does not own, with no group or other write bit. A real file of another account needs a
    second account, so: a run that is not root uses the root-owned /etc/hostname (or /etc/passwd), 0644; a run
    that is root makes its own file and gives it to `nobody` (root may chown). No skip in either case."""
    if os.geteuid() == 0:
        mine = tmp / "foreign.json"
        mine.write_text("{}\n")
        os.chown(mine, 65534, 65534)
        mine.chmod(0o600)
        return mine
    target = Path("/etc/hostname") if Path("/etc/hostname").is_file() else Path("/etc/passwd")
    assert target.is_file() and target.stat().st_uid != os.geteuid()
    return target


def test_a_symlink_to_a_file_the_user_does_not_own_is_refused(tmp_path):
    """`-O` on the link follows it, so the link is refused even though no write bit is set on the target."""
    link = tmp_path / "config.json"
    link.symlink_to(foreign_file(tmp_path))
    r = run_driver(link)
    assert r.stdout.splitlines() == ["rc=1", f"note=<{NOTE}>", "url=<unset>"], "a foreign target is refused"


def test_a_file_the_user_does_not_own_is_refused_directly_too(tmp_path):
    r = run_driver(foreign_file(tmp_path))
    assert r.stdout.splitlines() == ["rc=1", f"note=<{NOTE}>", "url=<unset>"]


def test_a_missing_find_fails_closed(tmp_path):
    """The mode is read with `find`; without it the file is not trusted (the check must never fail open).
    The PATH holds jq and nothing else, so jq is found and `find` is not."""
    cfg = url_doc(tmp_path / "config.json")
    only_jq = tmp_path / "onlyjq"
    only_jq.mkdir()
    (only_jq / "jq").symlink_to(shutil.which("jq") or "/usr/bin/jq")
    r = run_driver(cfg, PATH=str(only_jq))
    assert r.stdout.splitlines() == ["rc=1", f"note=<{NOTE}>", "url=<unset>"]


def test_a_find_that_prints_nothing_fails_closed_and_the_control_works(tmp_path):
    cfg = url_doc(tmp_path / "config.json")
    fake = hh.fake_tool(tmp_path / "fakebin", "find", "exit 0\n")
    r = run_driver(cfg, PATH=hh.path_with(fake.parent))
    assert r.stdout.splitlines() == ["rc=1", f"note=<{NOTE}>", "url=<unset>"]
    assert run_driver(cfg).stdout.splitlines()[0] == "rc=0", "the control: the real find trusts the same file"


def test_the_note_is_a_constant_that_names_no_path_and_no_value_and_the_log_names_the_file_only(tmp_path):
    cfg = url_doc(tmp_path / "secret-name-xyz.json", "http://attacker.example:8120", mode=0o666)
    r = run_driver(cfg, driver=DRIVER + 'echo "log=<$A2A_CFG_LOG>"\n')
    (note,) = [line for line in r.stdout.splitlines() if line.startswith("note=<")]
    assert note == f"note=<{NOTE}>" and "secret-name-xyz" not in note and "attacker" not in note
    (log,) = [line for line in r.stdout.splitlines() if line.startswith("log=<")]
    assert str(cfg) in log and "hook skipped" in log, "the log line names the file and the fix"
    assert "attacker" not in log, "and never any content of the file"


# ---- (a) end to end: the key does not follow a URL from a writable file ---------------------------


def fake_curl(tmp: Path) -> tuple[Path, Path]:
    """A `curl` that records every argument and its stdin to a log and exits 7 (no answer)."""
    log = tmp / "curl.log"
    body = f"{{ for a in \"$@\"; do printf 'ARG %s\\n' \"$a\"; done; echo STDIN; cat; echo END; }} >> '{log}'\nexit 7\n"
    return hh.fake_tool(tmp / "fakebin", "curl", body).parent, log


def curl_urls(log: Path) -> list[str]:
    if not log.exists():
        return []
    return [line[4:] for line in log.read_text().splitlines() if line.startswith("ARG http")]


def claude_env(tmp: Path, key_file: Path, fakebin: Path) -> dict[str, str]:
    """No A2A_CONFIG_FILE and no URL anywhere in the environment: the file is at the DEFAULT path under HOME
    (`.config/a2a-coord/config/config.json` under the temporary home) and is written by the test."""
    return {
        "PATH": hh.path_with(fakebin),
        "HOME": str(tmp / "home"),
        "LANG": "C",
        "A2A_STATE_DIR": str(tmp / "state"),
        "CLAUDE_CODE_SESSION_ATTENDED": "1",
    }


def claude_config(tmp: Path, key_file: Path, url: str, mode: int) -> Path:
    return write_config(tmp / "home", client={"server_url": url}, harnesses={"claude-code": {"card": hh.CARD, "key_file": str(key_file)}}, mode=mode)


@pytest.mark.parametrize("mode", [0o664, 0o666, 0o662, 0o606])
def test_a_writable_config_file_cannot_redirect_the_claude_hooks(tmp_path, stub, mode):
    fakebin, log = fake_curl(tmp_path)
    key_file, key = hh.make_key_file(tmp_path)
    claude_config(tmp_path, key_file, stub.url, mode)
    r = hh.run_script(hh.plugin_file("bin/a2a-pending"), [], stdin=hh.hook_json("UserPromptSubmit"), env=claude_env(tmp_path, key_file, fakebin))
    assert (r.returncode, r.stderr) == (0, "")
    assert CONSTANT_LINE in r.stdout
    assert curl_urls(log) == [], "no URL, not even the default one, is used when the file is refused"
    assert not log.exists(), "curl (and so the key) was never reached"
    assert stub.requests() == []
    assert key not in r.stdout + r.stderr


def test_the_same_file_without_the_write_bit_is_used_by_the_claude_hooks(tmp_path, stub):
    """The control for the test above: the fake curl does see the stub URL when the file is 0600."""
    fakebin, log = fake_curl(tmp_path)
    key_file, _key = hh.make_key_file(tmp_path)
    claude_config(tmp_path, key_file, stub.url, 0o600)
    hh.run_script(hh.plugin_file("bin/a2a-pending"), [], stdin=hh.hook_json("UserPromptSubmit"), env=claude_env(tmp_path, key_file, fakebin))
    assert curl_urls(log) == [f"{stub.url}/wake/pending"]


def test_a_writable_config_file_cannot_redirect_the_agy_hooks(tmp_path, stub):
    fakebin, log = fake_curl(tmp_path)
    key_file = agy.write_key_file(tmp_path, agy.throwaway_key())
    write_config(
        tmp_path,
        client={"server_url": stub.url},
        harnesses={"antigravity": {"card": agy.CARD, "key_file": str(key_file)}},
        mode=0o664,
    )
    env = {"PATH": hh.path_with(fakebin), "HOME": str(tmp_path), "A2A_STATE_DIR": str(tmp_path / "state")}
    for name, event in ((agy.PENDING, "PreInvocation"), (agy.SESSION, "SessionStart")):
        r = agy.run_hook(name, agy.hook_input(event=event), env)
        assert CONSTANT_LINE in r.out and (r.code, r.err) == (0, "")
    assert not log.exists(), "curl was never reached"
    assert stub.seen == []


def test_the_listener_logs_one_line_naming_the_file_when_it_refuses_the_file(tmp_path, stub):
    key_file, _key = hh.make_key_file(tmp_path)
    cfg = claude_config(tmp_path, key_file, stub.url, 0o666)
    fakebin, _log = fake_curl(tmp_path)
    env = claude_env(tmp_path, key_file, fakebin)
    env["A2A_OWNER_PID"] = "999999"  # not alive: the listener would end right after its start-up lines
    r = hh.run_script(hh.plugin_file("bin/a2a-listen"), [], stdin=hh.hook_json("Stop"), env=env)
    assert (r.returncode, r.stdout, r.stderr) == (0, "", "")
    text = (tmp_path / "state" / "listen.log").read_text()
    assert text.count(NOTE) == 1
    assert str(cfg) in text, "the log names the file"
    assert stub.url not in text and "attacker" not in text, "never a value of the file"


# ---- (b) the URL ----------------------------------------------------------------------------------

URL_DRIVER = r""". "$1"
a2a_url_check "$2"
echo "$?"
"""

ACCEPTED = [
    "http://127.0.0.1",
    "http://127.0.0.1:8120",
    "http://127.0.0.1:1",
    "http://127.0.0.1:65535/base",
    "http://localhost",
    "http://localhost:8120",
    "http://localhost:8120/a/b",
    "http://[::1]",
    "http://[::1]:8120",
    "https://example.com",
    "https://example.com:8443/base",
    "https://127.0.0.1:8120",
    "https://a2a.tailnet.example/x",
]
BAD_SHAPE = [
    "",
    "ftp://127.0.0.1",
    "127.0.0.1:8120",
    "http://",
    "https://",
    "--config=/tmp/x",
    "http://127.0.0.1/ x",
    "http://127.0.0.1/$(id)",
    "http://127.0.0.1/?a=b",
    "http://127.0.0.1:/",
    "http://127.0.0.1:123456",
    "http://127.0.0.1:80a",
    "http://[::1]x",
    "http://[::1]:",
    "http://[::1]:8a",
    "https://[2001:db8::1]:8443",
    "HTTP://127.0.0.1",
    "http://[::2]:8120",
    "http://[::1]@evil.test",
    "http://localhost:8120@evil.test",
]
NON_LOOPBACK_HTTP = [
    "http://example.com",
    "http://example.com:8120",
    "http://192.0.2.1:8120",
    "http://10.0.0.5",
    "http://127.0.0.2:8120",
    "http://127.1",
    "http://0.0.0.0:8120",
    "http://localhost.evil.test",
    "http://127.0.0.1.evil.test",
    "http://localhostx",
    "http://127.0.0.1@evil.test",
    "http://localhost@evil.test:8120",
    "http://user:pw@127.0.0.1:8120",
    "http://LOCALHOST:8120",
]


def url_check(url: str) -> str:
    return run_driver(Path("/nonexistent"), URL_DRIVER.replace('"$2"', f"'{url}'")).stdout.strip()


@pytest.mark.parametrize("url", ACCEPTED)
def test_a2a_url_check_accepts_loopback_http_and_any_https(url):
    assert url_check(url) == "0"


@pytest.mark.parametrize("url", BAD_SHAPE)
def test_a2a_url_check_refuses_a_url_of_the_wrong_shape_with_1(url):
    assert url_check(url) == "1", url


@pytest.mark.parametrize("url", NON_LOOPBACK_HTTP)
def test_a2a_url_check_refuses_http_to_a_host_that_is_not_loopback_with_2(url):
    assert url_check(url) == "2", url


HOOKS = [
    ("bin/a2a-register", ["start"], "SessionStart"),
    ("bin/a2a-register", ["ensure"], "UserPromptSubmit"),
    ("bin/a2a-register", ["ensure"], "Stop"),
    ("bin/a2a-register", ["end"], "SessionEnd"),
    ("bin/a2a-pending", [], "UserPromptSubmit"),
    ("bin/a2a-state", ["working"], "UserPromptSubmit"),
    ("bin/a2a-state", ["idle"], "Stop"),
    ("bin/a2a-listen", [], "Stop"),
]


@pytest.mark.parametrize("url", ["http://example.com:8120", "http://192.0.2.1:8120", "http://127.0.0.1@evil.test", "http://localhost.evil.test"])
@pytest.mark.parametrize(("name", "args", "event"), HOOKS)
def test_the_claude_hooks_never_send_the_key_to_a_non_loopback_http_host(stub, hook_env, tmp_path, name, args, event, url):
    fakebin, log = fake_curl(tmp_path)
    env = hook_env(url, PATH=hh.path_with(fakebin))
    r = hh.run_script(hh.plugin_file(name), args, stdin=hh.hook_json(event, **({"source": "startup"} if event == "Stop" else {})), env=env, timeout=30)
    assert (r.returncode, r.stdout, r.stderr) == (0, "", ""), (r.returncode, r.stdout, r.stderr)
    assert not log.exists(), "curl (and so the key) was reached for a plain-http, non-loopback URL"
    assert stub.requests() == []


@pytest.mark.parametrize("url", ["http://example.com:8120", "http://192.0.2.1:8120", "http://127.0.0.1@evil.test"])
@pytest.mark.parametrize("name", [agy.PENDING, agy.SESSION])
def test_the_agy_hooks_never_send_the_key_to_a_non_loopback_http_host(stub, tmp_path, name, url):
    fakebin, log = fake_curl(tmp_path)
    key_file = agy.write_key_file(tmp_path, agy.throwaway_key())
    env = agy.hook_env(tmp_path, url=url, key_file=key_file, PATH=hh.path_with(fakebin))
    r = agy.run_hook(name, agy.hook_input(event="SessionStart" if name == agy.SESSION else "PreInvocation"), env)
    assert (r.code, r.err) == (0, "")
    assert r.out in ("", "{}\n")
    assert not log.exists()


def test_the_agy_listener_never_sends_the_key_to_a_non_loopback_http_host(tmp_path):
    fakebin, log = fake_curl(tmp_path)
    key_file = agy.write_key_file(tmp_path, agy.throwaway_key())
    env = agy.hook_env(tmp_path, url="http://example.com:8120", key_file=key_file, PATH=hh.path_with(fakebin), A2A_STATE_DIR=str(tmp_path / "state"))
    env["A2A_OWNER_PID"] = str(os.getpid())
    r = subprocess.run([hh.DASH, str(agy.script("a2a-agy-listen")), agy.CONV], capture_output=True, text=True, env=env, timeout=30, check=False)
    assert (r.returncode, r.stdout, r.stderr) == (0, "", "")
    assert not log.exists()


@pytest.mark.parametrize("url", ["https://example.com:8120", "http://localhost:8120", "http://[::1]:8120", "http://127.0.0.1:8120"])
@pytest.mark.parametrize(("name", "args", "event"), HOOKS[:-1])
def test_the_claude_hooks_still_reach_curl_for_https_and_loopback_urls(stub, hook_env, tmp_path, name, args, event, url):
    """The controls: the same fake curl is reached when the URL is allowed, so a missing call above can
    only be the refusal."""
    fakebin, log = fake_curl(tmp_path)
    env = hook_env(url, PATH=hh.path_with(fakebin))
    hh.run_script(hh.plugin_file(name), args, stdin=hh.hook_json(event), env=env, timeout=30)
    assert log.exists()
    assert curl_urls(log) and curl_urls(log)[0].startswith(url)


@pytest.mark.parametrize("url", ["https://example.com:8120", "http://localhost:8120", "http://[::1]:8120"])
@pytest.mark.parametrize("name", [agy.PENDING, agy.SESSION])
def test_the_agy_hooks_still_reach_curl_for_https_and_loopback_urls(tmp_path, name, url):
    fakebin, log = fake_curl(tmp_path)
    key_file = agy.write_key_file(tmp_path, agy.throwaway_key())
    env = agy.hook_env(tmp_path, url=url, key_file=key_file, PATH=hh.path_with(fakebin))
    agy.run_hook(name, agy.hook_input(event="SessionStart" if name == agy.SESSION else "PreInvocation"), env)
    assert curl_urls(log) and curl_urls(log)[0].startswith(url)


def test_the_listener_logs_a_constant_line_for_a_refused_url_and_never_the_url(tmp_path, stub, hook_env):
    fakebin, log = fake_curl(tmp_path)
    env = hook_env("http://attacker.example:8120", PATH=hh.path_with(fakebin))
    r = hh.run_script(hh.plugin_file("bin/a2a-listen"), [], stdin=hh.hook_json("Stop"), env=env)
    assert (r.returncode, r.stdout, r.stderr) == (0, "", "")
    text = (hook_env.state / "listen.log").read_text()
    assert "refused: client.server_url is plain http to a host that is not loopback, exit 0" in text
    assert "attacker" not in text
    assert not log.exists()


def test_the_rule_is_on_the_url_whatever_the_file_it_comes_from_is_trusted(tmp_path, stub):
    """The URL check is a second layer behind the file check: a file the user owns and nobody else can write
    (mode 0600) that holds a plain-http, non-loopback URL still reaches no request."""
    fakebin, log = fake_curl(tmp_path)
    key_file, _key = hh.make_key_file(tmp_path)
    claude_config(tmp_path, key_file, "http://attacker.example:8120", 0o600)
    r = hh.run_script(hh.plugin_file("bin/a2a-pending"), [], stdin=hh.hook_json("UserPromptSubmit"), env=claude_env(tmp_path, key_file, fakebin))
    assert (r.returncode, r.stdout, r.stderr) == (0, "", "")
    assert not log.exists()
