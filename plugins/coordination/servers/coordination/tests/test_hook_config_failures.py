"""WS-C: every hook of the plugin when config.json cannot be used (docs/specs/config.md section 5).

One matrix: eight runners (the hooks that read config.json) times the ways a config.json can fail. Whatever the
reason, a hook

- exits 0 (`a2a-mcp-headers` exits 1: it has no output of its own to give, and Claude Code drops the entry);
- prints nothing, or prints the ONE constant line in the shape of its own channel, the same text in every hook;
- writes exactly ONE log line (hooks.log, listen.log or agy-listen.log) that names the hook, the reason, the
  config file path and the fix;
- never prints, logs or sends a byte of the file: a marker string put into the file's values and keys must not
  appear in stdout, stderr or any file of the state directory;
- sends no request to the server (the stub records nothing).

The cases:

- a missing file;
- bad JSON, a value of the wrong type, a value out of bounds, an unknown key, an unknown section, and the
  constraint `listen_max_s <= listen_safety_cap_s`;
- an untrusted file: group-writable, other-writable, and not owned by the user (skip-free: a root-owned system
  file when the test does not run as root, a file given to `nobody` when it does);
- `jq` hidden from PATH (every other tool of the PATH stays).

Four controls prove the matrix is not vacuous: the same environment with a valid trusted file reaches the stub.
"""


from __future__ import annotations

import json
import os
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

import agy_hook_helpers as agy
import hook_helpers as hh
import pytest
from hook_config import CONSTANT_LINE, foreign_file, path_without, write_raw
from hook_helpers import hook_json

pytestmark = pytest.mark.hooks

MARK = "SECRET-MARK-9137"

NOTE_MISSING = "config.json is missing"
NOTE_INVALID = "config.json is invalid"
NOTE_UNTRUSTED = "config.json is not trusted: not your own file, or group or other can write it"
NOTE_JQ = "jq is not installed (the hooks need it)"


def _json_line(event: str) -> Callable[[str], str]:
    def shape(line: str) -> str:
        return json.dumps({"hookSpecificOutput": {"hookEventName": event, "additionalContext": line}}) + "\n"

    return shape


def _agy_line(line: str) -> str:
    return '{"injectSteps":[{"systemMessage":{"systemMessage":"' + line + '"}}]}\n'


@dataclass(frozen=True)
class Hook:
    """One runner: how it is started, what it prints when the config cannot be used, where it logs."""

    id: str
    script: str
    harness: str  # the harness block the hook reads: claude-code or antigravity
    args: tuple[str, ...]
    stdin: str
    shape: Callable[[str], str] | None  # the stdout for the constant line; None: nothing is printed
    log_file: str
    log_tag: str  # the text that names the hook in its log line
    code: int = 0

    def printed(self, line: str) -> str:
        return self.shape(line) if self.shape else ""


HOOKS = [
    Hook(
        "register-start", "a2a-register", "claude-code", ("start",), hook_json("SessionStart", source="startup"),
        _json_line("SessionStart"), "hooks.log", "hook=a2a-register",
    ),
    Hook(
        "register-ensure", "a2a-register", "claude-code", ("ensure",), hook_json("UserPromptSubmit", prompt="hello"),
        None, "hooks.log", "hook=a2a-register",
    ),
    Hook(
        "register-ensure-stop", "a2a-register", "claude-code", ("ensure",), hook_json("Stop"),
        None, "hooks.log", "hook=a2a-register",
    ),
    Hook(
        "register-end", "a2a-register", "claude-code", ("end",), hook_json("SessionEnd"),
        None, "hooks.log", "hook=a2a-register",
    ),
    Hook(
        "pending", "a2a-pending", "claude-code", (), hook_json("UserPromptSubmit", prompt="hello"),
        _json_line("UserPromptSubmit"), "hooks.log", "hook=a2a-pending",
    ),
    Hook(
        "state-working", "a2a-state", "claude-code", ("working",), hook_json("UserPromptSubmit", prompt="hello"),
        None, "hooks.log", "hook=a2a-state",
    ),
    Hook(
        "state-idle", "a2a-state", "claude-code", ("idle",), hook_json("Stop"),
        None, "hooks.log", "hook=a2a-state",
    ),
    Hook("listen", "a2a-listen", "claude-code", (), hook_json("Stop"), None, "listen.log", "sid=3f2a9c1d"),
    Hook(
        "agy-session", "a2a-agy-session", "antigravity", (), agy.hook_input(event="SessionStart"),
        _agy_line, "hooks.log", "hook=a2a-agy-session",
    ),
    Hook(
        "agy-pending", "a2a-agy-pending", "antigravity", (), agy.hook_input(),
        _agy_line, "hooks.log", "hook=a2a-agy-pending",
    ),
    Hook(
        "agy-listen", "a2a-agy-listen", "antigravity", (agy.CONV,), "",
        lambda line: line + "\n", "agy-listen.log", f"conv={agy.CONV}",
    ),
    Hook(
        "mcp-headers", "a2a-mcp-headers", "claude-code", (), "", None, "hooks.log", "hook=a2a-mcp-headers", code=1
    ),
]
PRINTING = [h for h in HOOKS if h.shape is not None]


# ---- the failing files ---------------------------------------------------------------------------
# Each document carries MARK in a key or a value, so a hook that echoed any part of the file would show it.

VALID_ANTIGRAVITY = {"listen_max_s": 900, "listen_safety_cap_s": 100, "key_file": f"/{MARK}.key"}

INVALID: dict[str, str] = {
    "bad-json": '{"client": {"server_url": "http://127.0.0.1:1", "' + MARK + '": ',
    "bad-type": json.dumps({"client": {"listen_round_s": MARK}}),
    "out-of-bounds": json.dumps({"client": {"listen_round_s": 99999}, "harnesses": {"claude-code": {"card": MARK}}}),
    "unknown-key": json.dumps({"client": {MARK: 1}}),
    "unknown-section": json.dumps({MARK: {"server_url": "http://127.0.0.1:1"}}),
    "constraint": json.dumps({"harnesses": {"antigravity": VALID_ANTIGRAVITY}}),
    "not-an-object": json.dumps([MARK]),
    "empty-file": "",
}

UNTRUSTED_MODES = {"group-writable": 0o664, "group-writable-only": 0o620, "other-writable": 0o666, "other-writable-only": 0o602}


# ---- the environment of one run -----------------------------------------------------------------


@dataclass
class Run:
    hook: Hook
    cfg: Path
    state: Path
    env: dict[str, str]
    tmp: Path

    def go(self) -> object:
        return hh.run_script(hh.plugin_file(f"bin/{self.hook.script}"), self.hook.args, stdin=self.hook.stdin, env=self.env)

    def logs(self) -> dict[str, str]:
        """Every file of the state directory, by name: the log lines and nothing else are expected there."""
        if not self.state.is_dir():
            return {}
        return {p.name: p.read_text(errors="replace") for p in sorted(self.state.iterdir()) if p.is_file()}


def make_run(hook: Hook, tmp: Path, stub_url: str, key_file: Path) -> Run:
    env = hh.base_env(tmp, stub_url, key_file, harness_name=hook.harness)
    if hook.harness == "antigravity":
        env.pop("CLAUDE_CODE_SESSION_ATTENDED", None)
    return Run(hook, Path(env["A2A_CONFIG_FILE"]), tmp / "state", env, tmp)


@pytest.fixture
def key_file(tmp_path):
    (tmp_path / "home").mkdir(exist_ok=True)
    return hh.make_key_file(tmp_path)[0]


def check(run: Run, res, stub, *, note: str) -> None:
    """The contract of a hook that cannot use config.json."""
    hook = run.hook
    assert res.returncode == hook.code, (res.returncode, res.stdout, res.stderr)
    assert res.stdout == hook.printed(CONSTANT_LINE), res.stdout
    assert res.stderr == "", res.stderr
    logs = run.logs()
    lines = [line for text in logs.values() for line in text.splitlines()]
    assert list(logs) == [hook.log_file], f"the only file the hook may write is {hook.log_file}: {list(logs)}"
    assert len(lines) == 1, lines
    (line,) = lines
    for needle in (hook.log_tag, note, str(run.cfg), "bin/a2a-doctor", "hook skipped"):
        assert needle in line, (needle, line)
    assert MARK not in res.stdout + res.stderr + line
    assert stub.requests() == [], "a hook without a usable config.json sends no request"


# ---- the cases ---------------------------------------------------------------------------------


@pytest.mark.parametrize("hook", HOOKS, ids=lambda h: h.id)
def test_a_missing_config_json(hook, stub, tmp_path, key_file):
    run = make_run(hook, tmp_path, stub.url, key_file)
    run.cfg.unlink()
    check(run, run.go(), stub, note=NOTE_MISSING)


@pytest.mark.parametrize("hook", HOOKS, ids=lambda h: h.id)
@pytest.mark.parametrize("case", INVALID, ids=list(INVALID))
def test_an_invalid_config_json(hook, case, stub, tmp_path, key_file):
    run = make_run(hook, tmp_path, stub.url, key_file)
    write_raw(run.cfg, INVALID[case])
    check(run, run.go(), stub, note=NOTE_INVALID)


@pytest.mark.parametrize("hook", HOOKS, ids=lambda h: h.id)
@pytest.mark.parametrize("mode", UNTRUSTED_MODES.values(), ids=list(UNTRUSTED_MODES))
def test_a_config_json_that_group_or_other_can_write_is_not_trusted(hook, mode, stub, tmp_path, key_file):
    """The file is valid JSON and a valid document: only the mode refuses it."""
    run = make_run(hook, tmp_path, stub.url, key_file)
    run.cfg.chmod(mode)
    check(run, run.go(), stub, note=NOTE_UNTRUSTED)


@pytest.mark.parametrize("hook", HOOKS, ids=lambda h: h.id)
def test_a_config_json_the_user_does_not_own_is_not_trusted(hook, stub, tmp_path, key_file):
    run = make_run(hook, tmp_path, stub.url, key_file)
    other = foreign_file(tmp_path)
    run.env["A2A_CONFIG_FILE"] = str(other)
    run.cfg = other
    assert not other.stat().st_mode & 0o022, "only the owner check can refuse this file"
    assert other.stat().st_uid != os.geteuid()
    check(run, run.go(), stub, note=NOTE_UNTRUSTED)


@pytest.mark.parametrize("hook", HOOKS, ids=lambda h: h.id)
def test_without_jq_on_the_path(hook, stub, tmp_path, key_file):
    """A valid, trusted file and a PATH that has every tool but jq: the hooks cannot read it and say so."""
    run = make_run(hook, tmp_path, stub.url, key_file)
    run.env["PATH"] = path_without(tmp_path / "nojq", "jq")
    check(run, run.go(), stub, note=NOTE_JQ)


# ---- the line is the same text everywhere --------------------------------------------------------


def _line_of(hook: Hook, out: str) -> str:
    """The text a printing hook put in its own channel."""
    if hook.id == "agy-listen":
        return out.rstrip("\n")
    doc = json.loads(out)
    if "injectSteps" in doc:
        return doc["injectSteps"][0]["systemMessage"]["systemMessage"]
    return doc["hookSpecificOutput"]["additionalContext"]


def test_every_printing_hook_prints_the_same_line_for_every_reason(stub, tmp_path, key_file):
    seen: dict[str, set[str]] = {}
    for n, hook in enumerate(PRINTING):
        for reason in ("missing", "bad-json", "group-writable", "jq"):
            home = tmp_path / f"{n}-{reason}"
            home.mkdir()
            run = make_run(hook, home, stub.url, key_file)
            if reason == "missing":
                run.cfg.unlink()
            elif reason == "bad-json":
                write_raw(run.cfg, "{")
            elif reason == "group-writable":
                run.cfg.chmod(0o660)
            else:
                run.env["PATH"] = path_without(home / "nojq", "jq")
            res = run.go()
            seen.setdefault(hook.id, set()).add(_line_of(hook, res.stdout))
    assert {text for texts in seen.values() for text in texts} == {CONSTANT_LINE}
    assert set(seen) == {h.id for h in PRINTING}


def test_the_constant_line_names_no_reason_no_path_and_no_value():
    """The model sees this line; the reason, the file and the fix are in the log."""
    assert CONSTANT_LINE == "[a2a] config.json is missing or invalid: run bin/a2a-doctor"
    assert "/" not in CONSTANT_LINE.replace("bin/a2a-doctor", "")
    assert MARK not in CONSTANT_LINE


# ---- controls: the same environment with a good file does reach the stub -------------------------


@pytest.mark.parametrize("hook_id", ["register-start", "pending", "state-working", "state-idle", "agy-pending", "agy-session"])
def test_control_a_valid_trusted_file_reaches_the_server(hook_id, stub, tmp_path, key_file):
    hook = next(h for h in HOOKS if h.id == hook_id)
    run = make_run(hook, tmp_path, stub.url, key_file)
    res = run.go()
    assert res.returncode == 0
    assert stub.requests(), "with a valid config.json the hook calls the server"
    assert CONSTANT_LINE not in res.stdout
    assert not (run.state / "hooks.log").exists() or "config.json" not in (run.state / "hooks.log").read_text()


def test_control_the_mcp_headers_helper_prints_the_header_with_a_valid_file(stub, tmp_path, key_file):
    hook = next(h for h in HOOKS if h.id == "mcp-headers")
    run = make_run(hook, tmp_path, stub.url, key_file)
    res = run.go()
    assert res.returncode == 0 and "Authorization" in res.stdout
    assert CONSTANT_LINE not in res.stdout and res.stderr == ""
