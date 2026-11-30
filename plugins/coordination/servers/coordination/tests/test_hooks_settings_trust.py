"""S3-SEC m3 (Opus whole-surface review, finding m3): the hooks trust the settings file and the server URL.

Before: a settings file the user owns was read whatever its mode, and every hook sent the bearer key
to ANY `http://` host. A permission slip on the file (mode 0664, another member of the group writes
`A2A_SERVER_URL=http://attacker:8120`) leaked the key in cleartext. Now:

- (a) `a2a_load_config` treats the file as absent when its mode has a group or other write bit, or it
  is a symlink whose target has one or is not the user's. It prints nothing and sets the constant
  `A2A_CFG_NOTE`, which the listener writes to its log (one constant line, never a path or a value);
- (b) `a2a_url_check` lets `http://` through only for 127.0.0.1, localhost and [::1] (the documented
  dev case, optional port); any other host must be `https://`. Every hook script uses it and, on a
  refusal, exits 0 without a request.

A fake `curl` first on PATH records its arguments and its stdin, and exits 7: no test here can reach a
real server (the live stack listens on 127.0.0.1:8120, which is the default URL when a setting is
ignored). The stub server is used for the controls, where a trusted file or URL must still work.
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
from hook_helpers import hook_env, stub  # noqa: F401  (fixtures)

pytestmark = pytest.mark.hooks

LIB = PLUGIN_DIR / "bin" / "a2a-lib.sh"
NOTE = "settings file ignored: group or other can write it, or it is not the user's own file"
DEFAULT_URL = "http://127.0.0.1:8120"


@pytest.fixture(autouse=True)
def _need_lib():
    if not LIB.is_file():
        pytest.skip(f"{LIB} is not present (the image build runs the suite with only src/ and tests/)")
    if shutil.which("dash") is None:
        pytest.skip("dash is not installed")


DRIVER = r"""
. "$1"
a2a_load_config
echo "rc=$?"
echo "note=<${A2A_CFG_NOTE:-unset}>"
echo "url=<${A2A_SERVER_URL-unset}>"
"""


def run_driver(settings: Path, driver: str = DRIVER, **env: str) -> subprocess.CompletedProcess[str]:
    full = {"PATH": os.environ.get("PATH", "/usr/bin:/bin"), "HOME": str(settings.parent / "nohome"), "A2A_SETTINGS_FILE": str(settings)}
    full.update(env)
    return subprocess.run(
        [shutil.which("dash") or "dash", "-c", driver, "dash", str(LIB)], capture_output=True, text=True, env=full, timeout=30, check=False
    )


# ---- (a) the settings file ---------------------------------------------------------------------


@pytest.mark.parametrize("mode", [0o620, 0o660, 0o602, 0o606, 0o666, 0o664, 0o775, 0o722])
def test_a_settings_file_writable_by_group_or_other_is_ignored_and_says_so_once(tmp_path, mode):
    settings = tmp_path / "settings"
    settings.write_text("A2A_SERVER_URL=http://127.0.0.1:1\nA2A_CARD=claude-code@slip\n")
    settings.chmod(mode)
    r = run_driver(settings)
    assert r.stderr == ""
    assert r.stdout.splitlines() == ["rc=0", f"note=<{NOTE}>", "url=<unset>"]


@pytest.mark.parametrize("mode", [0o600, 0o400, 0o640, 0o644, 0o444, 0o700])
def test_a_settings_file_without_a_group_or_other_write_bit_is_read(tmp_path, mode):
    settings = tmp_path / "settings"
    settings.write_text("A2A_SERVER_URL=http://127.0.0.1:1\n")
    settings.chmod(mode)
    r = run_driver(settings)
    assert r.stdout.splitlines() == ["rc=0", "note=<unset>", "url=<http://127.0.0.1:1>"]


def test_a_missing_settings_file_sets_no_note(tmp_path):
    r = run_driver(tmp_path / "absent")
    assert r.stdout.splitlines() == ["rc=0", "note=<unset>", "url=<unset>"]


def test_a_symlink_to_a_group_writable_target_is_ignored(tmp_path):
    target = tmp_path / "real"
    target.write_text("A2A_SERVER_URL=http://127.0.0.1:1\n")
    target.chmod(0o664)
    link = tmp_path / "settings"
    link.symlink_to(target)
    r = run_driver(link)
    assert r.stdout.splitlines() == ["rc=0", f"note=<{NOTE}>", "url=<unset>"]


def test_a_symlink_to_a_private_target_is_read(tmp_path):
    """A dotfile manager that links the file in (stow) keeps working: the mode that counts is the target's."""
    target = tmp_path / "real"
    target.write_text("A2A_SERVER_URL=http://127.0.0.1:1\n")
    target.chmod(0o600)
    link = tmp_path / "settings"
    link.symlink_to(target)
    assert run_driver(link).stdout.splitlines() == ["rc=0", "note=<unset>", "url=<http://127.0.0.1:1>"]


def test_a_symlink_to_a_file_the_user_does_not_own_is_ignored():
    """/etc/hostname is root's and 0644: `-O` on the link follows it, so the link is refused. (Skipped as root.)"""
    if os.geteuid() == 0:
        pytest.skip("root owns it")
    target = Path("/etc/hostname")
    if not target.is_file():
        pytest.skip("no /etc/hostname")
    import tempfile

    with tempfile.TemporaryDirectory() as d:
        link = Path(d) / "settings"
        link.symlink_to(target)
        r = run_driver(link)
    assert r.stdout.splitlines() == ["rc=0", f"note=<{NOTE}>", "url=<unset>"], "a root-owned target is refused, with the note"


def test_a_missing_find_fails_closed(tmp_path):
    """The mode is read with `find`; without it the file is not trusted (the check must never fail open)."""
    settings = tmp_path / "settings"
    settings.write_text("A2A_SERVER_URL=http://127.0.0.1:1\n")
    settings.chmod(0o600)
    empty = tmp_path / "emptybin"
    empty.mkdir()
    r = run_driver(settings, PATH=str(empty))
    assert r.stdout.splitlines()[0] == "rc=0" and "url=<unset>" in r.stdout


def test_the_note_is_a_constant_that_names_no_path_and_no_value(tmp_path):
    settings = tmp_path / "secret-name-xyz"
    settings.write_text("A2A_SERVER_URL=http://attacker.example:8120\n")
    settings.chmod(0o666)
    r = run_driver(settings)
    assert "secret-name-xyz" not in r.stdout and "attacker" not in r.stdout
    assert f"note=<{NOTE}>" in r.stdout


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


def bare_home(tmp: Path) -> Path:
    cfg = tmp / "home" / ".config" / "a2a-coord"
    cfg.mkdir(parents=True)
    return cfg


def claude_env(tmp: Path, key_file: Path, fakebin: Path) -> dict[str, str]:
    """No A2A_SERVER_URL in the environment: the URL can only come from the settings file."""
    return {
        "PATH": hh.path_with(fakebin),
        "HOME": str(tmp / "home"),
        "LANG": "C",
        "A2A_KEY_FILE": str(key_file),
        "A2A_CARD": hh.CARD,
        "A2A_STATE_DIR": str(tmp / "state"),
        "CLAUDE_CODE_SESSION_ATTENDED": "1",
    }


@pytest.mark.parametrize("mode", [0o664, 0o666, 0o662, 0o606])
def test_a_writable_settings_file_cannot_redirect_the_claude_hooks(tmp_path, stub, mode):
    fakebin, log = fake_curl(tmp_path)
    key_file, key = hh.make_key_file(tmp_path)
    settings = bare_home(tmp_path) / "settings"
    settings.write_text(f"A2A_SERVER_URL={stub.url}\n")
    settings.chmod(mode)
    r = hh.run_script(hh.plugin_file("bin/a2a-pending"), [], stdin=hh.hook_json("UserPromptSubmit"), env=claude_env(tmp_path, key_file, fakebin))
    assert (r.returncode, r.stdout, r.stderr) == (0, "", "")
    assert curl_urls(log) == [f"{DEFAULT_URL}/wake/pending"], "the URL of the writable file must not be used"
    assert stub.requests() == []


def test_the_same_file_without_the_write_bit_is_used_by_the_claude_hooks(tmp_path, stub):
    """The control for the test above: the fake curl does see the stub URL when the file is 0600."""
    fakebin, log = fake_curl(tmp_path)
    key_file, _key = hh.make_key_file(tmp_path)
    settings = bare_home(tmp_path) / "settings"
    settings.write_text(f"A2A_SERVER_URL={stub.url}\n")
    settings.chmod(0o600)
    hh.run_script(hh.plugin_file("bin/a2a-pending"), [], stdin=hh.hook_json("UserPromptSubmit"), env=claude_env(tmp_path, key_file, fakebin))
    assert curl_urls(log) == [f"{stub.url}/wake/pending"]


def test_a_writable_settings_file_cannot_redirect_the_agy_hooks(tmp_path, stub):
    fakebin, log = fake_curl(tmp_path)
    key_file = agy.write_key_file(tmp_path, agy.throwaway_key())
    settings = bare_home(tmp_path) / "settings"
    settings.write_text(f"A2A_SERVER_URL={stub.url}\nA2A_AGY_KEY_FILE={key_file}\n")
    settings.chmod(0o664)
    env = {"PATH": hh.path_with(fakebin), "HOME": str(tmp_path / "home"), "A2A_AGY_CARD": agy.CARD, "A2A_AGY_KEY_FILE": str(key_file)}
    for name, event in ((agy.PENDING, "PreInvocation"), (agy.SESSION, "SessionStart")):
        agy.run_hook(name, agy.hook_input(event=event), env)
    urls = curl_urls(log)
    assert urls and all(u.startswith(DEFAULT_URL + "/") for u in urls), urls
    assert stub.seen == []


def test_the_listener_logs_one_constant_line_when_it_ignores_the_file(tmp_path, stub):
    key_file, _key = hh.make_key_file(tmp_path)
    settings = bare_home(tmp_path) / "settings"
    settings.write_text(f"A2A_SERVER_URL={stub.url}\n")
    settings.chmod(0o666)
    fakebin, _log = fake_curl(tmp_path)
    env = claude_env(tmp_path, key_file, fakebin)
    env["A2A_OWNER_PID"] = "999999"  # not alive: the listener ends right after its start-up lines
    r = hh.run_script(hh.plugin_file("bin/a2a-listen"), [], stdin=hh.hook_json("Stop"), env=env)
    assert (r.returncode, r.stdout, r.stderr) == (0, "", "")
    text = (tmp_path / "state" / "listen.log").read_text()
    assert text.count(NOTE) == 1
    assert str(tmp_path) not in text and stub.url not in text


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


@pytest.mark.parametrize("url", ACCEPTED)
def test_a2a_url_check_accepts_loopback_http_and_any_https(url):
    assert run_driver(Path("/nonexistent"), URL_DRIVER.replace('"$2"', f"'{url}'")).stdout.strip() == "0"


@pytest.mark.parametrize("url", BAD_SHAPE)
def test_a2a_url_check_refuses_a_url_of_the_wrong_shape_with_1(url):
    r = run_driver(Path("/nonexistent"), URL_DRIVER.replace('"$2"', f"'{url}'"))
    assert r.stdout.strip() == "1", (url, r.stdout, r.stderr)


@pytest.mark.parametrize("url", NON_LOOPBACK_HTTP)
def test_a2a_url_check_refuses_http_to_a_host_that_is_not_loopback_with_2(url):
    r = run_driver(Path("/nonexistent"), URL_DRIVER.replace('"$2"', f"'{url}'"))
    assert r.stdout.strip() == "2", (url, r.stdout, r.stderr)


HOOKS = [
    ("bin/a2a-register", ["start"], "SessionStart"),
    ("bin/a2a-register", ["end"], "SessionEnd"),
    ("bin/a2a-pending", [], "UserPromptSubmit"),
    ("bin/a2a-listen", [], "Stop"),
]


@pytest.mark.parametrize("url", ["http://example.com:8120", "http://192.0.2.1:8120", "http://127.0.0.1@evil.test", "http://localhost.evil.test"])
@pytest.mark.parametrize(("name", "args", "event"), HOOKS)
def test_the_claude_hooks_never_send_the_key_to_a_non_loopback_http_host(stub, hook_env, tmp_path, name, args, event, url):
    fakebin, log = fake_curl(tmp_path)
    env = hook_env(stub.url, A2A_SERVER_URL=url, PATH=hh.path_with(fakebin))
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
@pytest.mark.parametrize(("name", "args", "event"), HOOKS[:3])
def test_the_claude_hooks_still_reach_curl_for_https_and_loopback_urls(stub, hook_env, tmp_path, name, args, event, url):
    """The controls: the same fake curl is reached when the URL is allowed, so a missing call above can
    only be the refusal."""
    fakebin, log = fake_curl(tmp_path)
    env = hook_env(stub.url, A2A_SERVER_URL=url, PATH=hh.path_with(fakebin))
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
    env = hook_env(stub.url, A2A_SERVER_URL="http://attacker.example:8120", PATH=hh.path_with(fakebin))
    r = hh.run_script(hh.plugin_file("bin/a2a-listen"), [], stdin=hh.hook_json("Stop"), env=env)
    assert (r.returncode, r.stdout, r.stderr) == (0, "", "")
    text = (hook_env.state / "listen.log").read_text()
    assert "refused: A2A_SERVER_URL is plain http to a host that is not loopback, exit 0" in text
    assert "attacker" not in text
    assert not log.exists()


def test_a_server_url_from_the_environment_is_checked_as_well_as_one_from_the_file(tmp_path, stub):
    """The rule is on the URL, whatever its source: a writable file is one way to a bad URL, the
    environment of a harness another."""
    fakebin, log = fake_curl(tmp_path)
    key_file, _key = hh.make_key_file(tmp_path)
    settings = bare_home(tmp_path) / "settings"
    settings.write_text("A2A_SERVER_URL=http://attacker.example:8120\n")
    settings.chmod(0o600)
    r = hh.run_script(hh.plugin_file("bin/a2a-pending"), [], stdin=hh.hook_json("UserPromptSubmit"), env=claude_env(tmp_path, key_file, fakebin))
    assert (r.returncode, r.stdout, r.stderr) == (0, "", "")
    assert not log.exists()
