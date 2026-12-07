"""S3-SEC m4 (Opus whole-surface review): the listener's state directory and its temp files.

Before: the state directory was checked for ownership only and the listener's temp files had the
predictable names `run.<pid>.body`, `.hdr`, `.code`, `.err`, which curl opened without exclusive
create: in a group- or world-writable directory another account could plant a symlink at one of them
and have curl write through it as the user. Now (`a2a_state_dir` in bin/a2a-lib.sh, used by
a2a-listen, a2a-agy-listen and a2a-register):

- the directory is made with umask 077 and used only when it is a real directory (never a symlink)
  of this user with mode exactly 0700; a looser own directory is tightened with chmod 700;
- the temp files live in a fresh `mktemp -d` directory inside it, so no name is predictable, and the
  directory is removed on exit;
- a name planted under the old predictable pattern is never touched, followed or overwritten.

A fake `curl` records where it was told to write (`-o`, `-D`, and the `-w` output redirection is
the caller's) and answers like a server that returns 408 forever, so the listener runs a round or
two and the owner process then ends it.
"""

from __future__ import annotations

import os
import re
import stat
import subprocess
import time
from pathlib import Path

import agy_hook_helpers as agy
import hook_helpers as hh
import pytest
from hook_helpers import hook_env, stub  # noqa: F401  (fixtures)

pytestmark = pytest.mark.hooks

LISTENERS = [("bin/a2a-listen", "run"), ("bin/a2a-agy-listen", "agy-run")]
# the listener runs one-second rounds with a one-second owner-watch tick (the old A2A_ROUND_S=1, A2A_POLL_S=1)
SHORT_ROUND = {"listen_round_s": 1, "listen_poll_s": 1}


def listener_args(name: str) -> tuple[list[str], str]:
    return ([agy.CONV], "") if name == "bin/a2a-agy-listen" else ([], hh.hook_json("Stop"))


def recording_curl(tmp: Path) -> tuple[Path, Path]:
    """A curl that logs its `-o`/`-D` targets, writes through them like curl does (so a symlink at one of
    them would be followed), and prints 408 as `-w` does, so the listener loops until its owner ends."""
    log = tmp / "targets.log"
    body = (
        'o=; d=; prev=\n'
        'for a in "$@"; do\n'
        '  case $prev in -o) o=$a ;; -D) d=$a ;; esac\n'
        '  prev=$a\n'
        'done\n'
        f'printf "o=%s\\nd=%s\\n" "$o" "$d" >> \'{log}\'\n'
        'cat >/dev/null\n'
        '[ -n "$o" ] && echo body > "$o"\n'
        '[ -n "$d" ] && echo HTTP/1.1 > "$d"\n'
        'sleep 0.3\n'
        'printf 408\n'
        'exit 0\n'
    )
    return hh.fake_tool(tmp / "fakebin", "curl", body).parent, log


def run_listener(name: str, tmp: Path, env: dict[str, str], *, seconds: float = 2.0) -> subprocess.CompletedProcess[str]:
    """Run the listener under dash for a moment; its owner is a `sleep` that ends after `seconds`."""
    args, stdin = listener_args(name)
    owner = subprocess.Popen(["sleep", str(seconds)])
    try:
        env = {**env, "A2A_OWNER_PID": str(owner.pid)}
        return hh.run_script(hh.plugin_file(name), args, stdin=stdin, env=env, timeout=30)
    finally:
        owner.kill()
        owner.wait()


def make_env(name: str, tmp: Path, stub_url: str, fakebin: Path, state: Path) -> dict[str, str]:
    if name == "bin/a2a-agy-listen":
        key_file = agy.write_key_file(tmp, agy.throwaway_key())
        return agy.hook_env(tmp, url=stub_url, key_file=key_file, client=SHORT_ROUND, PATH=hh.path_with(fakebin), A2A_STATE_DIR=str(state))
    key_file, _ = hh.make_key_file(tmp)
    return hh.base_env(tmp, stub_url, key_file, client=SHORT_ROUND, PATH=hh.path_with(fakebin), A2A_STATE_DIR=str(state))


@pytest.fixture
def tmp_home(tmp_path):
    (tmp_path / "home").mkdir(exist_ok=True)
    return tmp_path


def targets(log: Path) -> list[str]:
    if not log.exists():
        return []
    return [line[2:] for line in log.read_text().splitlines() if line[:2] in ("o=", "d=") and line[2:] not in ("", "/dev/null")]


@pytest.mark.parametrize(("name", "prefix"), LISTENERS)
def test_the_temp_files_are_in_a_fresh_mktemp_directory_and_not_under_a_predictable_name(tmp_home, stub, name, prefix):
    fakebin, log = recording_curl(tmp_home)
    state = tmp_home / "state"
    env = make_env(name, tmp_home, stub.url, fakebin, state)
    r = run_listener(name, tmp_home, env)
    assert r.returncode == 0, (r.stdout, r.stderr)
    paths = targets(log)
    assert paths, "the fake curl was never given a target"
    for p in paths:
        parent = Path(p).parent
        assert parent.parent == state, p
        assert re.fullmatch(rf"{prefix}\.[A-Za-z0-9]{{6}}", parent.name), parent.name
        assert not re.fullmatch(rf"{prefix}\.[0-9]+\.[a-z]+", Path(p).name), "the old predictable file name"
        assert not re.search(r"\.\d+\.(body|hdr|code|err)$", p)


@pytest.mark.parametrize(("name", "prefix"), LISTENERS)
def test_the_run_directory_is_private_and_is_removed_on_exit(tmp_home, stub, name, prefix):
    fakebin, log = recording_curl(tmp_home)
    state = tmp_home / "state"
    env = make_env(name, tmp_home, stub.url, fakebin, state)
    run_listener(name, tmp_home, env)
    assert stat.S_IMODE(state.stat().st_mode) == 0o700
    assert [p for p in state.iterdir() if p.name.startswith(prefix + ".")] == [], "a run directory was left behind"


@pytest.mark.parametrize(("name", "prefix"), LISTENERS)
def test_a_symlink_planted_at_the_old_predictable_names_is_never_touched_or_followed(tmp_home, stub, name, prefix):
    """The wrapper plants the symlinks under the names the old code would use for ITS pid (`exec` keeps the
    pid), then runs the listener. The new code never looks at those names: the links are still there and the
    victim files they point to are unchanged. The old code deleted the links first (`rm -f`) and recreated
    the names, so this test fails against it."""
    fakebin, log = recording_curl(tmp_home)
    state = tmp_home / "state"
    state.mkdir(mode=0o700)
    victim_dir = tmp_home / "victims"
    victim_dir.mkdir()
    victims = {s: victim_dir / s for s in ("body", "hdr", "code", "err")}
    for v in victims.values():
        v.write_text("precious\n")
    env = make_env(name, tmp_home, stub.url, fakebin, state)
    args, stdin = listener_args(name)
    plant = "; ".join(f"ln -s '{v}' '{state}/{prefix}.'$$'.{s}'" for s, v in victims.items())
    owner = subprocess.Popen(["sleep", "2"])
    try:
        env = {**env, "A2A_OWNER_PID": str(owner.pid)}
        script = hh.plugin_file(name)
        proc = subprocess.run(
            ["sh", "-c", f'{plant}; exec "$0" "$@"', hh.DASH, str(script), *args],
            input=stdin, capture_output=True, text=True, env=env, timeout=30, check=False,
        )
    finally:
        owner.kill()
        owner.wait()
    assert proc.returncode == 0
    for s, v in victims.items():
        assert v.read_text() == "precious\n", f"{s} was written through a planted link"
    links = [p for p in state.iterdir() if p.is_symlink()]
    assert len(links) == 4, "the planted links were removed or replaced: the old predictable names are still in use"


@pytest.mark.parametrize(("name", "prefix"), LISTENERS)
def test_a_symlink_as_the_state_directory_is_refused_and_nothing_is_written_through_it(tmp_home, stub, name, prefix):
    fakebin, log = recording_curl(tmp_home)
    real = tmp_home / "elsewhere"
    real.mkdir(mode=0o700)
    link = tmp_home / "state"
    link.symlink_to(real)
    env = make_env(name, tmp_home, stub.url, fakebin, link)
    r = run_listener(name, tmp_home, env, seconds=1.0)
    assert (r.returncode, r.stdout, r.stderr) == (0, "", "")
    assert list(real.iterdir()) == [], "something was written through the symlinked state directory"
    assert not log.exists(), "curl was reached although the state directory is a symlink"


@pytest.mark.parametrize(("name", "prefix"), LISTENERS)
def test_a_symlink_with_trailing_slash_as_the_state_directory_is_refused(tmp_home, stub, name, prefix):
    """S3-SEC: `test ! -L link/` resolves through the symlink on POSIX/Linux; trailing slashes must be stripped first."""
    fakebin, log = recording_curl(tmp_home)
    real = tmp_home / "elsewhere"
    real.mkdir(mode=0o700)
    link = tmp_home / "state"
    link.symlink_to(real)
    env = make_env(name, tmp_home, stub.url, fakebin, link)
    env["A2A_STATE_DIR"] = f"{link}/"
    r = run_listener(name, tmp_home, env, seconds=1.0)
    assert (r.returncode, r.stdout, r.stderr) == (0, "", "")
    assert list(real.iterdir()) == [], "something was written through the trailing-slash symlinked state directory"
    assert not log.exists(), "curl was reached although the trailing-slash state directory is a symlink"


@pytest.mark.parametrize("mode", [0o755, 0o775, 0o777, 0o750])
@pytest.mark.parametrize(("name", "prefix"), LISTENERS)
def test_a_loose_own_state_directory_is_tightened_to_0700_before_use(tmp_home, stub, name, prefix, mode):
    fakebin, log = recording_curl(tmp_home)
    state = tmp_home / "state"
    state.mkdir()
    state.chmod(mode)
    env = make_env(name, tmp_home, stub.url, fakebin, state)
    run_listener(name, tmp_home, env)
    assert stat.S_IMODE(state.stat().st_mode) == 0o700
    assert targets(log), "the listener should have run after tightening an own directory"


@pytest.mark.parametrize(("name", "prefix"), LISTENERS)
def test_a_new_state_directory_is_created_0700(tmp_home, stub, name, prefix):
    fakebin, _log = recording_curl(tmp_home)
    state = tmp_home / "deep" / "state"
    env = make_env(name, tmp_home, stub.url, fakebin, state)
    run_listener(name, tmp_home, env, seconds=1.0)
    assert stat.S_IMODE(state.stat().st_mode) == 0o700


@pytest.mark.skipif(os.geteuid() == 0, reason="root can write anywhere")
@pytest.mark.parametrize(("name", "prefix"), LISTENERS)
def test_a_state_directory_that_cannot_be_made_0700_is_refused(tmp_home, stub, name, prefix):
    """A fake `chmod` that does nothing stands for a directory the user cannot tighten: the listener must
    refuse it, not run in a directory others can write."""
    fakebin, log = recording_curl(tmp_home)
    hh.fake_tool(fakebin, "chmod", "exit 0\n")
    state = tmp_home / "state"
    state.mkdir()
    state.chmod(0o775)
    env = make_env(name, tmp_home, stub.url, fakebin, state)
    r = run_listener(name, tmp_home, env, seconds=1.0)
    assert (r.returncode, r.stdout, r.stderr) == (0, "", "")
    assert not log.exists()
    assert list(state.iterdir()) == []


def test_register_end_writes_its_marker_only_in_a_proper_state_directory(stub, hook_env):
    tmp_home = hook_env.tmp
    """a2a-register shares the rule: a symlinked state directory gets no marker, a proper one does."""
    real = tmp_home / "elsewhere"
    real.mkdir(mode=0o700)
    link = tmp_home / "linked"
    link.symlink_to(real)
    script = hh.plugin_file("bin/a2a-register")
    hh.run_script(script, ["end"], stdin=hh.hook_json("SessionEnd"), env=hook_env(stub.url, A2A_STATE_DIR=str(link)))
    assert list(real.iterdir()) == []
    good = tmp_home / "good"
    hh.run_script(script, ["end"], stdin=hh.hook_json("SessionEnd"), env=hook_env(stub.url, A2A_STATE_DIR=str(good)))
    assert (good / f"notice-{hh.SID}").exists()
    assert stat.S_IMODE(good.stat().st_mode) == 0o700


def test_a_stale_run_directory_of_a_killed_listener_is_swept_but_a_symlink_named_like_one_is_not_followed(tmp_home, stub):
    fakebin, log = recording_curl(tmp_home)
    state = tmp_home / "state"
    state.mkdir(mode=0o700)
    stale = state / "run.AbCdEf"
    stale.mkdir()
    (stale / "r.body").write_text("x")
    old = time.time() - 3 * 86400
    os.utime(stale, (old, old))
    victim = tmp_home / "victim"
    victim.mkdir()
    (victim / "keep").write_text("keep")
    os.utime(victim, (old, old))
    link = state / "run.LinkLk"
    link.symlink_to(victim)
    env = make_env("bin/a2a-listen", tmp_home, stub.url, fakebin, state)
    run_listener("bin/a2a-listen", tmp_home, env, seconds=1.0)
    assert not stale.exists()
    assert (victim / "keep").read_text() == "keep", "the sweep followed a symlink"
