"""`/clear` cleanup of `bin/a2a-agy-session` on a host without `/proc` (macOS): the portable `ps` fallback.

docs/specs/agy-hooks.md section 12. Where the proc directory is unusable (absent or empty: macOS has no
`/proc`) the hook asks POSIX `ps` instead (`ps -o comm= -p`, `ps -o ppid= -p`, `ps -o command= -p`). Where
the proc directory has entries it is the only source, exactly as before; `test_agy_clear_cleanup.py` pins
that path and is untouched.

No Mac is available to these tests, so the `ps` here is a FAKE: an executable `sh` script on a
test-controlled `PATH`, answering from a table of files (`<pid>.comm`, `<pid>.ppid`, `<pid>.command`, and an
optional `<pid>.<field>.rc` exit status). It is still run by the real hook under dash, with real helper
processes for the listener, like the Linux tests. What it cannot prove is the exact output format of the BSD
`ps` of a given macOS release: that is one live check on a Mac (the spec marks it).

Pinned here:

- the rotation end to end through `ps` (an empty and an absent proc directory): the old conversation is ended
  once, its real listener process gets SIGTERM, the pairing file moves on, stdout is byte-identical;
- `comm` equality on the BASENAME (`/Applications/x/agy` yes; `agy-foo`, `xagy`, `agy/` no), garbage, empty,
  failing and multi-line `ps` answers mean skip, a missing `ps` means skip, pid 0 and 1 are refused, the walk
  is bounded;
- the listener is killed only when its `ps` command line ends with `a2a-agy-listen <old conv>`;
- a usable proc directory is used and `ps` is never run.
"""

from __future__ import annotations

import pytest

pytestmark = pytest.mark.hooks

import os
import shutil
import subprocess
import time
from pathlib import Path

from agy_hook_helpers import CARD
from test_agy_clear_cleanup import (  # noqa: F401  (fixtures and the process-table world of the Linux tests)
    AGY_X,
    CONV_A,
    CONV_B,
    CONV_SUB,
    World,
    _reap,
    killed_by_term,
    stub,
    world,
)

FAKE_PS = r"""#!/bin/sh
# a test double of `ps -o <field>= -p <pid>`: answers from $FAKE_PS_TABLE, else (when FAKE_PS_REAL is set) from the real ps
printf '%s\n' "$*" >> "$FAKE_PS_TABLE/calls.log"
[ "$#" -eq 4 ] && [ "$1" = "-o" ] && [ "$3" = "-p" ] || exit 2
field=${2%=}
f=$FAKE_PS_TABLE/$4.$field
if [ -f "$f" ]; then
  cat "$f"
  rc=0
  [ -f "$f.rc" ] && rc=$(cat "$f.rc")
  exit "$rc"
fi
[ -n "$FAKE_PS_REAL" ] && exec "$FAKE_PS_REAL" "$@"
exit 1
"""

# what the hook needs besides `ps` (a missing-ps PATH is built from these; `ps` is never among them)
TOOLS = "curl jq grep sed tr head uname cut mkdir mv rm cat chmod awk find id date env wc mktemp sleep dash sh true false test".split()


def install_fake_ps(tmp: Path, *, real: bool) -> tuple[Path, Path]:
    """The fake `ps` on its own directory (to be put on PATH) and its answer table."""
    bindir = tmp / "fakeps-bin"
    table = tmp / "fakeps-table"
    bindir.mkdir()
    table.mkdir()
    exe = bindir / "ps"
    exe.write_text(FAKE_PS)
    exe.chmod(0o755)
    return bindir, table


def calls(table: Path) -> list[str]:
    f = table / "calls.log"
    return f.read_text().splitlines() if f.exists() else []


class PsWorld(World):
    """The process table lives in the fake ps's files; the proc directory is empty (or absent)."""

    def __init__(self, base: World, bindir: Path, table: Path, ps_real: bool) -> None:
        super().__init__(base.tmp, base.state, base.proc, base.env, base.stub)
        self.table = table
        self.chain: list[str] | None = None
        self.env = {
            **base.env,
            "PATH": f"{bindir}{os.pathsep}{base.env['PATH']}",
            "FAKE_PS_TABLE": str(table),
            "FAKE_PS_REAL": (shutil.which("ps") or "") if ps_real else "",
        }

    def answer(self, pid: int, field: str, text: str, rc: int = 0) -> None:
        (self.table / f"{pid}.{field}").write_text(text)
        if rc:
            (self.table / f"{pid}.{field}.rc").write_text(f"{rc}\n")

    def fake_process(self, pid: int, comm: str, ppid: int) -> None:
        if self.chain is not None:  # a custom ancestor chain replaces what `fire` describes
            if comm == "sh":  # the hook's parent: the first call of `fire`
                first = 910000
                self.answer(pid, "comm", "sh\n")
                self.answer(pid, "ppid", f"{first}\n")
                for i, c in enumerate(self.chain):
                    nxt = 910000 + i + 1 if i + 1 < len(self.chain) else 0
                    self.answer(910000 + i, "comm", c + "\n")
                    self.answer(910000 + i, "ppid", f"{nxt}\n")
            return
        self.answer(pid, "comm", comm + "\n")
        self.answer(pid, "ppid", f"{ppid:>8}\n")  # ps pads the number


@pytest.fixture
def psworld(world, tmp_path):
    bindir, table = install_fake_ps(tmp_path, real=True)
    w = PsWorld(world, bindir, table, ps_real=True)
    yield w
    w.cleanup()


def absent_proc(w: PsWorld) -> None:
    w.env["A2A_PROC_DIR"] = str(w.tmp / "no-such-proc")


# ---- the rotation through ps ---------------------------------------------------------------------


@pytest.mark.parametrize("proc", ["empty", "absent"])
def test_a_clear_rotation_through_ps_ends_the_old_conversation_and_stops_its_listener(psworld, proc):
    w = psworld
    if proc == "absent":
        absent_proc(w)
    _, reference, _ = w.fire(CONV_A, agy_pid=None)

    code, first_out, err = w.fire(CONV_A)
    assert (code, err) == (0, "") and first_out == reference
    assert w.ends() == []
    assert w.conv_file().read_text() == f"{CONV_A} {CARD}\n"
    listener = w.fake_listener(CONV_A)

    code, second_out, err = w.fire(CONV_B)
    assert (code, err) == (0, "")
    assert second_out == reference, "stdout is byte-identical to the run without cleanup"
    assert w.ends() == [{"card": CARD, "harness_session_id": CONV_A}], "/sessions/end exactly once"
    assert killed_by_term(listener), "the old conversation's real listener process got SIGTERM"
    assert not w.listen_file(CONV_A).exists()
    assert w.conv_file().read_text() == f"{CONV_B} {CARD}\n"
    assert w.paths()[-3:] == ["/sessions/end", "/sessions", "/wake/pending"]
    log = calls(w.table)
    assert log and all(line.split()[0:1] == ["-o"] and line.split()[2] == "-p" for line in log)
    assert {line.split()[1] for line in log} <= {"comm=", "ppid=", "command="}


def test_the_second_event_of_the_same_conversation_runs_no_listener_check(psworld):
    w = psworld
    w.fire(CONV_A)
    n = len(calls(w.table))
    w.fire(CONV_A)  # a re-fire: only the ancestor walk (the pairing key) runs, no command-line lookup
    assert all("command=" not in line for line in calls(w.table)[n:])


def test_a_subagent_event_runs_no_ps_at_all(psworld):
    w = psworld
    w.fire(CONV_SUB, root=CONV_A)
    assert calls(w.table) == [] and not (w.state / "agy-conv").exists()


def test_the_third_conversation_through_ps_ends_only_the_second(psworld):
    w = psworld
    for c in (CONV_A, CONV_B, CONV_SUB):
        w.fire(c)
    assert [e["harness_session_id"] for e in w.ends()] == [CONV_A, CONV_B]


# ---- comm equality on the basename ---------------------------------------------------------------

ACCEPTED = ["agy", "/Applications/x/agy", "/usr/local/bin/agy", "/Applications/My App/agy", "  agy  ", "/opt/agy"]
REJECTED = [
    "agy-foo",
    "xagy",
    "/Applications/x/agy-foo",
    "/Applications/x/xagy",
    "/Applications/agy/foo",
    "agy/",
    "agy extra",
    "AGY",
    "Agy",
    "agy.sh",
    "",
    "   ",
    "\x01\x02garbage\x7f",
    "agy\nagy",  # two lines: an odd answer
    "node\n/x/agy",  # several lines whose LAST line is a valid agy path: still not an answer about one process
    "x\nagy",
    "node",
]


@pytest.mark.parametrize("comm", ACCEPTED)
def test_a_comm_whose_basename_is_agy_is_the_pairing_key(psworld, comm):
    w = psworld
    w.fire(CONV_A, agy_comm=comm)
    assert w.conv_file().read_text() == f"{CONV_A} {CARD}\n"
    w.fire(CONV_B, agy_comm=comm)
    assert w.ends() == [{"card": CARD, "harness_session_id": CONV_A}]


@pytest.mark.parametrize("comm", REJECTED)
def test_any_other_comm_is_not_the_pairing_key(psworld, comm):
    w = psworld
    _, reference, _ = w.fire(CONV_A, agy_pid=None)
    code, out, err = w.fire(CONV_A, agy_comm=comm)
    assert (code, out, err) == (0, reference, "")
    w.fire(CONV_B, agy_comm=comm)
    assert w.ends() == [] and not (w.state / "agy-conv").exists()


def test_a_comm_that_only_contains_agy_deeper_in_the_chain_still_finds_the_real_agy(psworld):
    w = psworld
    w.chain = ["agy-helper", "/x/agy", "tmux"]  # the nearest EXACT agy is the second ancestor
    w.fire(CONV_A)
    assert w.conv_file(910001).read_text() == f"{CONV_A} {CARD}\n"


# ---- odd or failing ps answers mean skip ---------------------------------------------------------

GARBAGE_PPID = ["", "\n", "abc\n", "-1\n", "0\n", "1\n", "12 34\n", "7\n8\n", "99x\n", "\x00\n", "   \n"]


@pytest.mark.parametrize("ppid", GARBAGE_PPID)
def test_an_odd_parent_pid_answer_skips_the_cleanup(psworld, ppid):
    w = psworld
    _, reference, _ = w.fire(CONV_A, agy_pid=None)
    w.chain = ["tmux", "agy"]  # agy is two steps up, but the first ppid answer is garbage
    orig = w.fake_process

    def broken(pid, comm, ppid_):
        orig(pid, comm, ppid_)
        if comm == "sh":
            w.answer(pid, "ppid", ppid)

    w.fake_process = broken  # type: ignore[method-assign]
    code, out, err = w.fire(CONV_A)
    assert (code, out, err) == (0, reference, "")
    assert not (w.state / "agy-conv").exists() and w.ends() == []


def _first_ppid_answer(w: PsWorld, text: str) -> None:
    """The hook's parent (the first process asked about) answers its parent pid with `text`."""
    orig = w.fake_process

    def broken(pid, comm, ppid_):
        orig(pid, comm, ppid_)
        if comm == "sh":
            w.answer(pid, "ppid", text)

    w.fake_process = broken  # type: ignore[method-assign]


def test_a_parent_pid_answer_of_several_tokens_is_a_skip_even_when_the_first_is_agy(psworld):
    """The first token is a real `agy` of the table: only the one-token guard keeps it from being taken."""
    w = psworld
    _, reference, _ = w.fire(CONV_A, agy_pid=None)
    w.chain = ["agy"]  # 910000 is agy
    _first_ppid_answer(w, "910000 5\n")
    code, out, err = w.fire(CONV_A)
    assert (code, out, err) == (0, reference, "")
    assert not (w.state / "agy-conv").exists() and w.ends() == []


def test_a_ten_digit_parent_pid_is_a_skip_even_when_its_comm_is_agy(psworld):
    """A pid of 10 digits is refused before any lookup (the walk takes at most 9 digits)."""
    w = psworld
    _, reference, _ = w.fire(CONV_A, agy_pid=None)
    w.chain = ["tmux"]
    w.answer(1234567890, "comm", "agy\n")
    w.answer(1234567890, "ppid", "0\n")
    _first_ppid_answer(w, "1234567890\n")
    code, out, err = w.fire(CONV_A)
    assert (code, out, err) == (0, reference, "")
    assert not (w.state / "agy-conv").exists() and w.ends() == []
    assert not any(line.split()[-1] == "1234567890" for line in calls(w.table)), "refused before asking ps about it"


def test_pid_zero_and_one_are_never_a_pairing_key(psworld):
    w = psworld
    w.fire(CONV_A, agy_pid=1)
    w.fire(CONV_B, agy_pid=1)
    w.fire(CONV_A, agy_pid=0)
    assert w.ends() == [] and not (w.state / "agy-conv").exists()


@pytest.mark.parametrize("field", ["comm", "ppid"])
def test_a_failing_ps_skips_the_cleanup(psworld, field):
    w = psworld
    _, reference, _ = w.fire(CONV_A, agy_pid=None)
    orig = w.fake_process

    def failing(pid, comm, ppid):
        orig(pid, comm, ppid)
        if comm == "sh":  # the hook's parent: its own answer fails with agy's exact name or a good pid in it
            w.answer(pid, field, "agy\n" if field == "comm" else f"{AGY_X}\n", rc=1)
        if comm == "agy":
            w.answer(pid, "comm", "agy\n", rc=1)

    w.fake_process = failing  # type: ignore[method-assign]
    code, out, err = w.fire(CONV_A)
    assert (code, out, err) == (0, reference, "")
    assert not (w.state / "agy-conv").exists()


def test_a_failing_ps_for_agy_itself_is_not_taken_for_agy(psworld):
    w = psworld
    orig = w.fake_process

    def failing(pid, comm, ppid):
        orig(pid, comm, ppid)
        if comm == "agy":
            w.answer(pid, "comm", "agy\n", rc=3)  # prints the right name but exits non-zero

    w.fake_process = failing  # type: ignore[method-assign]
    w.fire(CONV_A)
    w.fire(CONV_B)
    assert w.ends() == [] and not (w.state / "agy-conv").exists()


def test_a_missing_ps_skips_the_cleanup_and_the_hook_still_registers(psworld, tmp_path):
    w = psworld
    _, reference, _ = w.fire(CONV_A, agy_pid=None)
    sandbox = tmp_path / "psless-bin"
    sandbox.mkdir()
    for tool in TOOLS:
        found = shutil.which(tool)
        if found and not (sandbox / tool).exists():
            (sandbox / tool).symlink_to(found)
    assert not (sandbox / "ps").exists()
    w.env["PATH"] = str(sandbox)  # no ps anywhere on this PATH
    (w.table / "calls.log").unlink()
    w.fire(CONV_A)
    code, out, err = w.fire(CONV_B)
    assert (code, out, err) == (0, reference, "")
    assert w.ends() == [] and not (w.state / "agy-conv").exists()
    assert w.paths().count("/sessions") == 3, "every conversation still registered"
    assert calls(w.table) == [], "ps was not run"


# ---- the ancestor walk is bounded -------------------------------------------------------------


def test_a_parent_cycle_ends_the_walk(psworld):
    w = psworld
    w.fire(CONV_A, agy_pid=None)
    orig = w.fake_process

    def cyclic(pid, comm, ppid):
        orig(pid, comm, ppid)
        if comm == "sh":
            w.answer(pid, "ppid", "910001\n")
            w.answer(910001, "comm", "tmux\n")
            w.answer(910001, "ppid", "910002\n")
            w.answer(910002, "comm", "zsh\n")
            w.answer(910002, "ppid", "910001\n")  # 910001 -> 910002 -> 910001 -> ...

    w.fake_process = cyclic  # type: ignore[method-assign]
    (w.table / "calls.log").unlink()
    t0 = time.monotonic()
    code, _, err = w.fire(CONV_B)
    assert (code, err) == (0, "") and time.monotonic() - t0 < 20
    assert len(calls(w.table)) <= 2 * 33, "at most 32 steps of two ps calls each"
    assert not (w.state / "agy-conv").exists()


def test_the_walk_reaches_32_steps_and_no_further(psworld):
    """`fire`'s parent shell is step 1; 31 more ancestors make 32 steps, the last one checked is the 32nd."""
    w = psworld
    w.chain = ["node"] * 30 + ["agy"]  # sh (step 1), 30 x node (2..31), agy (step 32)
    w.fire(CONV_A)
    assert w.conv_file(910030).read_text() == f"{CONV_A} {CARD}\n"
    w2_chain = ["node"] * 31 + ["agy"]  # agy would be step 33: out of reach
    w.chain = w2_chain
    w.fire(CONV_B)
    assert not w.conv_file(910031).exists()


# ---- the listener is killed only on a verified command line ----------------------------------


def bystander(w: PsWorld) -> subprocess.Popen:
    p = subprocess.Popen(["sleep", "60"], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    w.listeners.append(p)
    return p


def test_the_kill_decision_comes_from_the_ps_command_line(psworld):
    """A harmless `sleep` is signalled only because the (fake) ps says its command line is the old listener's."""
    w = psworld
    w.fire(CONV_A)
    p = bystander(w)
    w.put_listen_file(CONV_A, str(p.pid))
    w.answer(p.pid, "command", f"/bin/dash /plugin/bin/a2a-agy-listen {CONV_A}\n")
    w.fire(CONV_B)
    assert killed_by_term(p)
    assert w.ends() == [{"card": CARD, "harness_session_id": CONV_A}]


@pytest.mark.parametrize(
    "command",
    [
        "less bin/a2a-agy-listen\n",
        f"dash bin/a2a-agy-listen {CONV_SUB}\n",
        f"dash bin/a2a-agy-listen {CONV_A}x\n",
        f"dash bin/a2a-agy-listen x{CONV_A}\n",
        f"dash bin/a2a-agy-listen {CONV_A} extra\n",
        f"dash a2a-agy-listen{CONV_A}\n",
        f"echo a2a-agy-listen {CONV_A} | cat\n",
        "sleep 60\n",
        "\n",
        "",
        "\x00\n",
    ],
    ids=["less", "other-conv", "longer-conv", "prefix-conv", "extra-arg", "no-blank", "pipeline", "sleep", "newline", "empty", "nul"],
)
def test_a_command_line_that_is_not_the_old_listener_is_never_signalled(psworld, command):
    w = psworld
    w.fire(CONV_A)
    p = bystander(w)
    w.put_listen_file(CONV_A, str(p.pid))
    w.answer(p.pid, "command", command)
    w.fire(CONV_B)
    assert p.poll() is None
    assert w.ends() == [{"card": CARD, "harness_session_id": CONV_A}], "the old conversation is still ended"
    assert not w.listen_file(CONV_A).exists()


def test_a_failing_or_missing_command_lookup_signals_nothing(psworld):
    w = psworld
    w.fire(CONV_A)
    p = bystander(w)
    w.put_listen_file(CONV_A, str(p.pid))
    w.answer(p.pid, "command", f"dash bin/a2a-agy-listen {CONV_A}\n", rc=1)  # right text, failing ps
    w.fire(CONV_B)
    assert p.poll() is None

    w.fire(CONV_SUB)  # B is rotated away by a third root event: no answer at all for this pid
    q = bystander(w)
    w.put_listen_file(CONV_B, str(q.pid))
    (w.table / f"{q.pid}.command").unlink(missing_ok=True)
    w.env["FAKE_PS_REAL"] = ""  # no pass-through: the answer for this pid is `exit 1`
    w.fire("33333333-3333-4333-8333-3333333333d4")
    assert q.poll() is None


def test_a_trailing_blank_or_newline_in_the_ps_command_line_is_tolerated(psworld):
    w = psworld
    w.fire(CONV_A)
    p = bystander(w)
    w.put_listen_file(CONV_A, str(p.pid))
    w.answer(p.pid, "command", f"dash a2a-agy-listen {CONV_A}   \n\n")
    w.fire(CONV_B)
    assert killed_by_term(p)


def test_a_dead_pid_is_not_looked_up_at_all(psworld):
    w = psworld
    w.fire(CONV_A)
    dead = subprocess.Popen(["true"])
    dead.wait()
    w.put_listen_file(CONV_A, str(dead.pid))
    n = len(calls(w.table))
    w.fire(CONV_B)
    assert all("command=" not in line for line in calls(w.table)[n:])
    assert len(w.ends()) == 1


# ---- a usable proc directory is the only source ----------------------------------------------


def test_a_usable_proc_directory_is_used_and_ps_is_never_run(world, tmp_path):
    bindir, table = install_fake_ps(tmp_path, real=False)
    world.env["PATH"] = f"{bindir}{os.pathsep}{world.env['PATH']}"
    world.env["FAKE_PS_TABLE"] = str(table)  # an empty table and no pass-through: this ps fails every call
    world.fire(CONV_A)
    listener = world.fake_listener(CONV_A)
    world.fire(CONV_B)
    assert world.ends() == [{"card": CARD, "harness_session_id": CONV_A}]
    assert killed_by_term(listener)
    assert calls(table) == [], "ps was not run: /proc (or A2A_PROC_DIR) had entries"
