"""`/clear` cleanup of `bin/a2a-agy-session` (docs/specs/agy-hooks.md section "/clear cleanup").

In Antigravity, `/clear` starts a new root conversation (a new `conversationId`, a fresh `SessionStart`)
and nothing ends the old one: its registration stays active and an armed `a2a-agy-listen` keeps parking
on the server. The hook pairs the old and the new conversation through the long-lived `agy` ancestor
process (`$A2A_STATE_DIR/agy-conv/<agy pid>`), and on a root `SessionStart` for a different conversation
it ends the abandoned one: SIGTERM to its recorded listener, `POST /sessions/end`.

These tests drive the real script under dash against a stub server. The `agy` process is faked through
the `A2A_PROC_DIR` seam: the hook runs under a real parent `sh` whose fake `/proc/<pid>/status` names a
fake `agy` process as its parent. What is pinned:

- the rotation: the second root event ends the first conversation exactly once, terminates its listener,
  moves the pairing file and registers the new conversation; stdout is byte-identical to a run with no
  cleanup, and the cleanup runs before the registration;
- a subagent event (`rootConversationId` different from `conversationId`) touches nothing;
- no `agy` ancestor, the same conversation again, another `agy` pid: no end call;
- a failing `POST /sessions/end` changes neither stdout nor the exit code;
- a tampered state file never reaches a request body, and a listener pid that is not an
  `a2a-agy-listen` process is never signalled.
"""

from __future__ import annotations

import pytest

pytestmark = pytest.mark.hooks

import json
import os
import shutil
import signal
import subprocess
import time
from itertools import count
from pathlib import Path

from agy_hook_helpers import (
    CARD,
    OPTOUT,
    SESSION,
    Reply,
    hook_env,
    hook_input,
    script,
    start_stub,
    throwaway_key,
    write_key_file,
)
from conftest import free_port
from hook_config import update_config

CONV_A = "00000000-0000-4000-8000-0000000000a1"
CONV_B = "11111111-1111-4111-8111-1111111111b2"
CONV_SUB = "22222222-2222-4222-8222-2222222222c3"
AGY_X = 900001  # fake pids: far above pid_max of any test machine, never a real process
AGY_Y = 900002
AGY_PARENT = 900009  # what the fake agy process hangs under (a terminal multiplexer, say)


@pytest.fixture
def stub():
    s = start_stub()
    yield s
    s.server.shutdown()
    s.server.server_close()


@pytest.fixture
def world(tmp_path, stub):
    """The scratch environment of one test: a state directory (mode 0700), a fake /proc and the hook env."""
    state = tmp_path / "state"
    state.mkdir()
    state.chmod(0o700)
    proc = tmp_path / "proc"
    proc.mkdir()
    env = hook_env(
        tmp_path,
        url=stub.url,
        key_file=write_key_file(tmp_path, throwaway_key()),
        A2A_STATE_DIR=str(state),
        A2A_PROC_DIR=str(proc),
    )
    return World(tmp_path, state, proc, env, stub)


class World:
    def __init__(self, tmp: Path, state: Path, proc: Path, env: dict[str, str], stub) -> None:
        self.tmp, self.state, self.proc, self.env, self.stub = tmp, state, proc, env, stub
        self._n = count()
        self.listeners: list[subprocess.Popen] = []

    # -- the fake process table ---------------------------------------------------------------

    def fake_process(self, pid: int, comm: str, ppid: int) -> None:
        d = self.proc / str(pid)
        d.mkdir(exist_ok=True)
        (d / "comm").write_text(comm + "\n")
        (d / "status").write_text(f"Name:\t{comm}\nState:\tS (sleeping)\nPPid:\t{ppid}\n")

    def fire(
        self,
        conv: str,
        *,
        root: str | None = "same",
        agy_pid: int | None = AGY_X,
        agy_comm: str = "agy",
        workspace: str | None = None,
        env: dict[str, str] | None = None,
    ):
        """Run the SessionStart hook for `conv` under a real parent `sh` (its pid is the one the hook sees as
        `$PPID`), whose fake parent is the fake `agy` process `agy_pid` (none: the chain has no agy).
        `root` "same" sends rootConversationId == conv, None leaves the key out (the pre-1.6 shape)."""
        n = next(self._n)
        go = self.tmp / f"go{n}"
        parent = subprocess.Popen(
            ["sh", "-c", 'while [ ! -e "$0" ]; do sleep 0.02; done; "$1" "$2"; :', str(go), shutil.which("dash"), str(script(SESSION))],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            env=env or self.env,
        )
        try:
            if agy_pid is None:
                self.fake_process(parent.pid, "sh", AGY_PARENT)
                self.fake_process(AGY_PARENT, "tmux", 0)
            else:
                self.fake_process(parent.pid, "sh", agy_pid)
                self.fake_process(agy_pid, agy_comm, AGY_PARENT)
                self.fake_process(AGY_PARENT, "tmux", 0)
            go.write_text("")
            stdin = hook_input(conv, event="SessionStart", workspace=workspace, root=conv if root == "same" else root)
            out, err = parent.communicate(stdin, timeout=30)
        finally:
            if parent.poll() is None:
                parent.kill()
        return parent.returncode, out, err

    # -- state files and the stub's view --------------------------------------------------------

    def conv_file(self, agy_pid: int = AGY_X) -> Path:
        return self.state / "agy-conv" / str(agy_pid)

    def put_conv_file(self, content: str, agy_pid: int = AGY_X) -> None:
        self.conv_file(agy_pid).parent.mkdir(mode=0o700, exist_ok=True)
        self.conv_file(agy_pid).write_text(content)

    def listen_file(self, conv: str) -> Path:
        return self.state / "agy-listen" / conv

    def fake_listener(self, conv: str, *, argv_conv: str | None = None) -> subprocess.Popen:
        """A real, harmless process whose command line contains `a2a-agy-listen` (a sh loop that dies on
        SIGTERM), recorded as the listener of `conv` the way the real listener records itself."""
        p = subprocess.Popen(
            [shutil.which("dash"), "-c", "while :; do sleep 1; done", "a2a-agy-listen", conv if argv_conv is None else argv_conv],
            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        )  # fmt: skip
        self.listeners.append(p)
        self.put_listen_file(conv, str(p.pid))
        return p

    def put_listen_file(self, conv: str, content: str) -> None:
        self.listen_file(conv).parent.mkdir(mode=0o700, exist_ok=True)
        self.listen_file(conv).write_text(content + "\n")

    def ends(self) -> list[dict]:
        return [json.loads(s.body) for s in self.stub.seen if s.path == "/sessions/end"]

    def paths(self) -> list[str]:
        return [s.path.split("?")[0] for s in self.stub.seen]

    def cleanup(self) -> None:
        for p in self.listeners:
            if p.poll() is None:
                p.kill()
            p.wait(timeout=5)


@pytest.fixture(autouse=True)
def _reap(world):
    yield
    world.cleanup()


def killed_by_term(p: subprocess.Popen) -> bool:
    try:
        return p.wait(timeout=5) == -signal.SIGTERM
    except subprocess.TimeoutExpired:
        return False


# ---- the rotation ----------------------------------------------------------------------------


def test_a_second_root_conversation_under_the_same_agy_ends_the_first(world):
    code, first_out, err = world.fire(CONV_A)
    assert (code, err) == (0, "") and first_out != ""
    assert world.ends() == [], "nothing to end on the first event"
    assert world.conv_file().read_text() == f"{CONV_A} {CARD}\n"
    listener = world.fake_listener(CONV_A)

    code, second_out, err = world.fire(CONV_B)  # a /clear: a new root conversation, the same agy process
    assert (code, err) == (0, "")
    assert second_out == first_out, "stdout is byte-identical to the run without cleanup"
    assert world.ends() == [{"card": CARD, "harness_session_id": CONV_A}]
    assert killed_by_term(listener), "the old conversation's armed listener got SIGTERM"
    assert not world.listen_file(CONV_A).exists()
    assert world.conv_file().read_text() == f"{CONV_B} {CARD}\n"
    # the cleanup ran before the registration of the new conversation, which still happened
    assert world.paths() == [
        "/sessions", "/wake/pending",  # A
        "/sessions/end", "/sessions", "/wake/pending",  # B: end A, then register B
    ]  # fmt: skip
    assert json.loads(world.stub.seen[3].body)["harness_session_id"] == CONV_B


def test_a_third_conversation_ends_only_the_second(world):
    world.fire(CONV_A)
    world.fire(CONV_B)
    world.fire(CONV_SUB)  # a root again (rootConversationId == its own id)
    assert world.ends() == [
        {"card": CARD, "harness_session_id": CONV_A},
        {"card": CARD, "harness_session_id": CONV_B},
    ]


def test_the_hook_without_cleanup_prints_the_same_line(world, tmp_path):
    """The reference run: no agy ancestor at all, so no cleanup is possible."""
    _, plain, _ = world.fire(CONV_A, agy_pid=None)
    world.fire(CONV_A)
    _, rotated, _ = world.fire(CONV_B)
    assert rotated == plain


# ---- what must not be touched ----------------------------------------------------------------


def test_a_subagent_event_never_ends_the_parent_and_never_rewrites_the_pairing(world):
    world.fire(CONV_A)
    before = world.conv_file().read_text()
    listener = world.fake_listener(CONV_A)

    code, out, err = world.fire(CONV_SUB, root=CONV_A)  # invoke_subagent: rootConversationId is the parent's id
    assert (code, err) == (0, "") and out != ""
    assert world.ends() == []
    assert world.conv_file().read_text() == before
    assert listener.poll() is None and world.listen_file(CONV_A).exists()
    assert world.paths().count("/sessions") == 2, "the subagent still registers as before"

    world.fire(CONV_B)  # the next real /clear ends the parent, not the subagent
    assert world.ends() == [{"card": CARD, "harness_session_id": CONV_A}]


def test_a_subagent_event_alone_writes_no_state(world):
    world.fire(CONV_SUB, root=CONV_A)
    assert not (world.state / "agy-conv").exists()



@pytest.mark.parametrize("root", [None, ""], ids=["key-missing", "empty"])
def test_a_missing_or_empty_root_conversation_id_is_not_a_root_event(world, root):
    """Unknown is not a root: with no usable rootConversationId the cleanup fails closed (nothing ended, no
    listener signalled, the pairing file untouched) and the registration is the ordinary one."""
    _, reference, _ = world.fire(CONV_A, agy_pid=None)
    world.put_conv_file(f"{CONV_A} {CARD}\n")
    listener = world.fake_listener(CONV_A)
    code, out, err = world.fire(CONV_B, root=root)
    assert (code, out, err) == (0, reference, "")
    assert world.ends() == []
    assert world.conv_file().read_text() == f"{CONV_A} {CARD}\n"
    assert listener.poll() is None and world.listen_file(CONV_A).exists()
    assert world.paths().count("/sessions") == 2, "the conversation still registers"


@pytest.mark.parametrize("root", [None, ""], ids=["key-missing", "empty"])
def test_a_missing_or_empty_root_conversation_id_writes_no_state(world, root):
    world.fire(CONV_A, root=root)
    world.fire(CONV_B, root=root)
    assert world.ends() == [] and not (world.state / "agy-conv").exists()


def test_without_an_agy_ancestor_nothing_is_ended_and_no_state_is_written(world):
    world.fire(CONV_A, agy_pid=None)
    world.fire(CONV_B, agy_pid=None)
    world.fire(CONV_B, agy_comm="agy-wrapper")  # comm must be exactly `agy`
    world.fire(CONV_A, agy_comm="node")
    assert world.ends() == []
    assert not (world.state / "agy-conv").exists()


def test_the_same_conversation_twice_ends_nothing(world):
    world.fire(CONV_A)
    listener = world.fake_listener(CONV_A)
    world.fire(CONV_A)  # a re-fire of the hook
    assert world.ends() == []
    assert listener.poll() is None and world.listen_file(CONV_A).exists()
    assert world.conv_file().read_text() == f"{CONV_A} {CARD}\n"


def test_another_agy_process_is_not_cleaned_up(world):
    world.fire(CONV_A, agy_pid=AGY_X)
    listener = world.fake_listener(CONV_A)
    world.fire(CONV_B, agy_pid=AGY_Y)  # two CLIs side by side: not a /clear
    assert world.ends() == []
    assert listener.poll() is None
    assert world.conv_file(AGY_X).read_text() == f"{CONV_A} {CARD}\n"
    assert world.conv_file(AGY_Y).read_text() == f"{CONV_B} {CARD}\n"


def test_an_opted_out_workspace_writes_no_state_and_ends_nothing(world, tmp_path):
    ws = tmp_path / "private"
    ws.mkdir()
    (ws / OPTOUT).write_text("")
    world.fire(CONV_A, workspace=str(ws))
    world.fire(CONV_B, workspace=str(ws))
    assert world.stub.seen == [] and not (world.state / "agy-conv").exists()


# ---- failures of the cleanup never reach the model --------------------------------------------

END_FAILURES = [
    pytest.param(Reply(500, "{}"), id="500"),
    pytest.param(Reply(404, "{}"), id="404"),
    pytest.param(Reply(200, "not json"), id="200-garbage"),
    pytest.param(Reply(reset=True), id="connection-reset"),
    pytest.param(Reply(200, "{}", delay=3.5), id="timeout"),
]


@pytest.mark.parametrize("reply", END_FAILURES)
def test_a_failing_end_call_changes_neither_stdout_nor_the_exit_code(world, reply):
    _, reference, _ = world.fire(CONV_A, agy_pid=None)
    world.fire(CONV_A)
    listener = world.fake_listener(CONV_A)
    world.stub.end = reply
    code, out, err = world.fire(CONV_B)
    assert (code, out, err) == (0, reference, "")
    assert len(world.ends()) == 1
    assert killed_by_term(listener)
    assert world.conv_file().read_text() == f"{CONV_B} {CARD}\n", "the pairing still moves on"
    assert world.paths().count("/sessions") == 3, "the new conversation was registered"


def test_an_unreachable_server_changes_nothing_either(world):
    world.fire(CONV_A)
    listener = world.fake_listener(CONV_A)
    update_config(world.env["A2A_CONFIG_FILE"], client={"server_url": f"http://127.0.0.1:{free_port()}"})
    code, out, err = world.fire(CONV_B)
    assert (code, out, err) == (0, "", "")
    assert killed_by_term(listener)
    assert world.conv_file().read_text() == f"{CONV_B} {CARD}\n"


# ---- a tampered state file ---------------------------------------------------------------------

TAMPERED = [
    pytest.param(f'{CONV_A}", "x": "y antigravity@box', id="extra-fields"),
    pytest.param(f'a"b {CARD}', id="quote-in-conversation"),
    pytest.param(f"a\\b {CARD}", id="backslash-in-conversation"),
    pytest.param(f'{CONV_A} antigravity@box"}}', id="quote-in-card"),
    pytest.param(f"{CONV_A} evil@box", id="foreign-card"),
    pytest.param(f"{CONV_A} antigravity@", id="empty-machine"),
    pytest.param(f"{CONV_A} antigravity@Box", id="uppercase-machine"),
    pytest.param(CONV_A, id="one-field"),
    pytest.param(f"{CONV_A} {CARD} extra", id="three-fields"),
    pytest.param("", id="empty"),
    pytest.param(f"-{CONV_A} {CARD}", id="leading-dash"),
    pytest.param("x" * 200 + f" {CARD}", id="overlong-conversation"),
]


@pytest.mark.parametrize("content", TAMPERED)
def test_a_tampered_pairing_file_makes_no_request_and_is_overwritten(world, content):
    world.put_conv_file(content + "\n")
    _, reference, _ = world.fire(CONV_B, agy_pid=None)
    n_before = len(world.stub.seen)
    code, out, err = world.fire(CONV_B)
    assert (code, out, err) == (0, reference, "")
    assert world.ends() == []
    for s in world.stub.seen[n_before:]:
        assert s.path != "/sessions/end"
        assert b"injected" not in s.body and (s.path != "/sessions" or json.loads(s.body) == {"card": CARD, "harness_session_id": CONV_B})
    assert world.conv_file().read_text() == f"{CONV_B} {CARD}\n"


@pytest.mark.parametrize("content", ["abc", "0", "-1", "12 34", "99999999999999999999", ""])
def test_a_tampered_listener_file_is_ignored_and_the_old_conversation_is_still_ended(world, content):
    world.fire(CONV_A)
    world.put_listen_file(CONV_A, content)
    code, _out, err = world.fire(CONV_B)
    assert (code, err) == (0, "")
    assert world.ends() == [{"card": CARD, "harness_session_id": CONV_A}]
    assert not world.listen_file(CONV_A).exists()


def test_a_live_process_that_is_not_a_listener_is_never_signalled(world):
    """The recorded pid may have been reused by something else after the listener died."""
    world.fire(CONV_A)
    bystander = subprocess.Popen(["sleep", "60"], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    world.listeners.append(bystander)
    world.put_listen_file(CONV_A, str(bystander.pid))
    world.fire(CONV_B)
    assert bystander.poll() is None
    assert world.ends() == [{"card": CARD, "harness_session_id": CONV_A}]
    assert not world.listen_file(CONV_A).exists()


def test_a_dead_listener_pid_is_harmless(world):
    world.fire(CONV_A)
    dead = subprocess.Popen(["true"])
    dead.wait()
    world.put_listen_file(CONV_A, str(dead.pid))
    code, _out, _err = world.fire(CONV_B)
    assert code == 0 and len(world.ends()) == 1


def test_the_state_files_are_private(world):
    world.fire(CONV_A)
    assert oct((world.state / "agy-conv").stat().st_mode & 0o777) == "0o700"
    assert oct(world.conv_file().stat().st_mode & 0o777) == "0o600"
    assert str(os.getuid()) == str(world.conv_file().stat().st_uid)


def test_a_listener_of_another_conversation_is_never_signalled(world):
    """The recorded pid may have been reused by a listener of a DIFFERENT conversation of the same user."""
    world.fire(CONV_A)
    other = world.fake_listener(CONV_A, argv_conv=CONV_SUB)  # the record for A points at SUB's listener
    world.fire(CONV_B)
    assert other.poll() is None
    assert world.ends() == [{"card": CARD, "harness_session_id": CONV_A}]
    assert not world.listen_file(CONV_A).exists()


def test_a_command_line_that_only_names_the_listener_script_is_never_signalled(world):
    """`less bin/a2a-agy-listen`: the script name is there, but no conversation id follows it."""
    world.fire(CONV_A)
    viewer = subprocess.Popen(
        [shutil.which("dash"), "-c", "while :; do sleep 1; done", "bin/a2a-agy-listen"],
        stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
    )  # fmt: skip
    world.listeners.append(viewer)
    world.put_listen_file(CONV_A, str(viewer.pid))
    world.fire(CONV_B)
    assert viewer.poll() is None
    assert len(world.ends()) == 1


def test_a_listener_whose_conversation_id_only_starts_like_the_old_one_is_never_signalled(world):
    world.fire(CONV_A)
    longer = world.fake_listener(CONV_A, argv_conv=CONV_A + "x")
    world.fire(CONV_B)
    assert longer.poll() is None


# ---- the end call has a small fixed budget ----------------------------------------------------


def test_a_stalled_end_call_does_not_hold_the_hook_beyond_its_cap(world):
    """The hook timeout is 10 s: the extra call gets min(max_time_s, 1.5 s), not the 2 to 4 s of a registration."""
    update_config(world.env["A2A_CONFIG_FILE"], harnesses={"antigravity": {"max_time_s": 4}})  # the largest allowed
    world.fire(CONV_A)
    world.stub.end = Reply(200, "{}", delay=8)
    t0 = time.monotonic()
    code, out, err = world.fire(CONV_B)
    took = time.monotonic() - t0
    assert (code, err) == (0, "") and out != ""
    assert len(world.ends()) == 1
    assert took < 3.2, f"the end call held the hook for {took:.1f} s"
    assert world.paths().count("/sessions") == 2, "the registration followed"


def test_a_smaller_max_time_is_kept_for_the_end_call(world):
    update_config(world.env["A2A_CONFIG_FILE"], harnesses={"antigravity": {"max_time_s": 0.5}})
    world.fire(CONV_A)
    world.stub.end = Reply(200, "{}", delay=8)
    t0 = time.monotonic()
    world.fire(CONV_B)
    assert time.monotonic() - t0 < 2.0


# ---- symlinks in the state directory are never followed ---------------------------------------


def _elsewhere(world) -> Path:
    d = world.tmp / "elsewhere"
    d.mkdir(exist_ok=True)
    return d


def test_an_agy_conv_directory_that_is_a_symlink_is_not_used(world):
    target = _elsewhere(world)
    (world.state / "agy-conv").symlink_to(target)
    world.fire(CONV_A)
    world.fire(CONV_B)
    assert world.ends() == [] and list(target.iterdir()) == []
    assert world.paths().count("/sessions") == 2


def test_an_agy_conv_file_that_is_a_symlink_is_not_read_and_not_written_through(world):
    target = _elsewhere(world) / "victim"
    target.write_text(f"{CONV_A} {CARD}\n")
    (world.state / "agy-conv").mkdir(mode=0o700)
    world.conv_file().symlink_to(target)
    world.fire(CONV_B)
    assert world.ends() == []
    assert target.read_text() == f"{CONV_A} {CARD}\n"
    assert not world.conv_file().is_symlink() and world.conv_file().read_text() == f"{CONV_B} {CARD}\n"


def test_an_agy_listen_directory_that_is_a_symlink_is_not_read(world):
    world.fire(CONV_A)
    listener = world.fake_listener(CONV_A)
    moved = _elsewhere(world) / "agy-listen"
    (world.state / "agy-listen").rename(moved)
    (world.state / "agy-listen").symlink_to(moved)
    world.fire(CONV_B)
    assert listener.poll() is None and (moved / CONV_A).exists()
    assert world.ends() == [{"card": CARD, "harness_session_id": CONV_A}], "the old conversation is still ended"


def test_a_listener_record_that_is_a_symlink_is_not_read(world):
    world.fire(CONV_A)
    listener = world.fake_listener(CONV_A)
    real = _elsewhere(world) / "record"
    real.write_text(f"{listener.pid}\n")
    world.listen_file(CONV_A).unlink()
    world.listen_file(CONV_A).symlink_to(real)
    world.fire(CONV_B)
    assert listener.poll() is None and real.read_text() == f"{listener.pid}\n"
    assert world.ends() == [{"card": CARD, "harness_session_id": CONV_A}]
