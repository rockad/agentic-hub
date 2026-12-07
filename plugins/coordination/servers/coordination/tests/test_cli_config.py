"""WS-C: `a2a-coord config list|get|set|unset|validate|init|docs` (host commands, never the admin socket)."""

from __future__ import annotations

import io
import json
import stat

import pytest

from coordination import cli
from coordination import configfile as cf


class Term:
    """A terminal the test controls: what `isatty` says and what is typed on /dev/tty."""

    def __init__(self, *, tty: bool = True, typed: str | None = None) -> None:
        self.tty, self.typed, self.prompts = tty, typed, []

    def stdin_isatty(self) -> bool:
        return self.tty

    def stdout_isatty(self) -> bool:
        return self.tty

    def read_confirmation(self, prompt: str) -> str | None:
        self.prompts.append(prompt)
        return self.typed


def run(path, *argv, term=None, environ=None):
    out, err = io.StringIO(), io.StringIO()

    def never_a_socket(_path):
        raise AssertionError("a config command must not open the admin socket")

    code = cli.main(
        ["config", "--file", str(path), *argv],
        environ=environ if environ is not None else {},
        terminal=term or Term(tty=False),
        client_factory=never_a_socket,
        out=out,
        err=err,
    )
    return code, out.getvalue(), err.getvalue()


@pytest.fixture
def path(tmp_path):
    p = tmp_path / "config" / "config.json"
    assert run(p, "init")[0] == 0
    return p


def test_init_writes_a_valid_0600_defaults_file_and_never_overwrites(tmp_path):
    p = tmp_path / "config" / "config.json"
    code, out, _ = run(p, "init")
    assert code == 0 and str(p) in out
    assert stat.S_IMODE(p.stat().st_mode) == 0o600 and stat.S_IMODE(p.parent.stat().st_mode) == 0o700
    assert cf.validate(json.loads(p.read_text())) == []
    before = p.read_text()
    p.write_text(before.replace('"max_pages": 16', '"max_pages": 5'))
    code, _, err = run(p, "init")
    assert code == 1 and "already exists" in err and '"max_pages": 5' in p.read_text()


def test_validate_exit_codes_and_one_line_per_problem(path):
    assert run(path, "validate")[0] == 0
    path.write_text(json.dumps({"server": {"max_pages": 0, "bogus": 1}}))
    code, out, _ = run(path, "validate")
    assert code == 1 and "INVALID server.max_pages" in out and "INVALID server.bogus: unknown key" in out
    path.unlink()
    code, _, err = run(path, "validate")
    assert code == 1 and "is missing" in err and "a2a-coord config init" in err


def test_list_shows_value_source_bounds_and_restart_flags(path):
    assert run(path, "set", "server.max_pages", "8")[0] == 0
    code, out, _ = run(path, "list")
    assert code == 0
    line = next(ln for ln in out.splitlines() if ln.startswith("server.max_pages"))
    assert "8" in line and "section" in line and "1..64" in line and "restart needed" in line
    assert "docker compose restart coordination" in out
    code, out, _ = run(path, "list", "--json", "--harness", "antigravity")
    rows = {r["key"]: r for r in json.loads(out)}
    assert rows["server.max_pages"]["source"] == "section"
    assert rows["harnesses.antigravity.listen_safety_cap_s"]["value"] == 604800
    assert "harnesses.claude-code.card" not in rows
    row = rows["server.log_level"]
    assert row["source"] == "section"
    code, out, _ = run(path, "list", "--json", environ={"A2A_LOG_LEVEL": "debug"})
    assert {r["key"]: r for r in json.loads(out)}["server.log_level"]["source"] == "env"


def test_get_prints_the_effective_value(path):
    assert run(path, "get", "server.max_pages") == (0, "16\n", "")
    assert run(path, "get", "server.exposure_stage")[1] == "s1\n"
    assert run(path, "get", "harnesses.antigravity.listen_max_s")[1] == "0\n"
    code, _, err = run(path, "get", "server.nope")
    assert code == 1 and "unknown key" in err


def test_set_is_schema_checked_and_writes_nothing_when_invalid(path):
    before = path.read_text()
    for key, value, text in [
        ("server.max_pages", "0", "outside 1..64"),
        ("server.max_pages", "lots", "expected a number"),
        ("server.max_pages", "1.5", "whole number"),
        ("server.allow_writes", "maybe", "true or false"),
        ("server.wait_default_s", "52", "must not exceed"),
        ("harnesses.claude-code.listen_max_s", "5", "not a key of claude-code"),
        ("client.nope", "1", "unknown key"),
    ]:
        code, _, err = run(path, "set", key, value)
        assert code == 1 and text in err, (key, value, err)
        assert path.read_text() == before


def test_set_writes_atomically_with_mode_0600_and_marks_a_server_key_restart(path):
    code, out, _ = run(path, "set", "server.session_idle_ttl_h", "24")
    assert code == 0 and "restart needed: docker compose restart coordination" in out
    assert json.loads(path.read_text())["server"]["session_idle_ttl_h"] == 24
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    assert [p.name for p in path.parent.iterdir()] == ["config.json"]
    code, out, _ = run(path, "set", "client.listen_round_s", "300")
    assert code == 0 and "restart needed" not in out
    code, _, _ = run(path, "set", "harnesses.antigravity.listen_round_s", "100")
    assert code == 0 and json.loads(path.read_text())["harnesses"]["antigravity"]["listen_round_s"] == 100


def test_set_accepts_lists_and_null(path):
    assert run(path, "set", "server.allowed_origins", "http://a,http://b", term=Term(typed="set allowed_origins"))[0] == 0
    assert json.loads(path.read_text())["server"]["allowed_origins"] == ["http://a", "http://b"]
    assert run(path, "set", "harnesses.claude-code.card", "claude-code@box")[0] == 0
    assert run(path, "set", "harnesses.claude-code.card", "null")[0] == 0
    assert json.loads(path.read_text())["harnesses"]["claude-code"]["card"] is None


def test_unset_removes_a_key_and_a_missing_key_is_refused(path):
    run(path, "set", "server.max_pages", "8")
    code, out, _ = run(path, "unset", "server.max_pages")
    assert code == 0 and "now 16" in out and "max_pages" not in json.loads(path.read_text())["server"]
    code, _, err = run(path, "unset", "server.max_pages")
    assert code == 1 and "not in the file" in err


SECURITY = [
    ("server.exposure_stage", "s2"),
    ("server.allow_writes", "true"),
    ("server.allowed_hosts", "a:1"),
    ("client.server_url", "https://example.org"),
    ("harnesses.claude-code.key_file", "/tmp/k"),
]


@pytest.mark.parametrize(("key", "value"), SECURITY)
def test_a_security_key_refuses_a_non_terminal_and_writes_nothing(path, key, value):
    before = path.read_text()
    code, _, err = run(path, "set", key, value, term=Term(tty=False, typed="set x"))
    assert code == 1 and "needs a terminal" in err
    assert path.read_text() == before


@pytest.mark.parametrize(("key", "value"), SECURITY)
def test_a_security_key_refuses_a_wrong_phrase_and_takes_the_exact_one(path, key, value):
    before = path.read_text()
    code, _, err = run(path, "set", key, value, term=Term(typed="yes"))
    assert code == 1 and "phrase did not match" in err and path.read_text() == before
    name = key.rsplit(".", 1)[1]
    term = Term(typed=f"set {name}")
    code, out, _ = run(path, "set", key, value, term=term)
    assert code == 0 and f"set {name}" in term.prompts[0] and path.read_text() != before


def test_a_security_key_is_refused_while_an_agent_session_variable_is_set(path):
    before = path.read_text()
    code, _, err = run(path, "set", "server.allow_writes", "true", term=Term(typed="set allow_writes"), environ={"CLAUDE_CODE_SESSION_ATTENDED": "0"})
    assert code == 1 and "agent-session variable" in err and path.read_text() == before


def test_unset_of_a_security_key_needs_the_phrase_too(path):
    run(path, "set", "server.allow_writes", "true", term=Term(typed="set allow_writes"))
    code, _, err = run(path, "unset", "server.allow_writes", term=Term(tty=False))
    assert code == 1 and "needs a terminal" in err
    assert json.loads(path.read_text())["server"]["allow_writes"] is True
    code, _, _ = run(path, "unset", "server.allow_writes", term=Term(typed="unset allow_writes"))
    assert code == 0 and "allow_writes" not in json.loads(path.read_text()).get("server", {})


def test_the_non_security_keys_set_without_a_terminal(path):
    assert run(path, "set", "server.session_idle_ttl_h", "6", term=Term(tty=False))[0] == 0


def test_set_on_a_missing_or_invalid_file_refuses_and_says_how_to_fix_it(tmp_path):
    p = tmp_path / "config.json"
    code, _, err = run(p, "set", "server.max_pages", "8")
    assert code == 1 and "is missing" in err and not p.exists()
    p.write_text("{")
    code, _, err = run(p, "set", "server.max_pages", "8")
    assert code == 1 and "not valid JSON" in err and p.read_text() == "{"


def test_docs_prints_the_generated_tables(path):
    code, out, _ = run(path, "docs", "keys")
    assert code == 0 and out.startswith("<!-- config:begin keys -->") and "`server.max_pages`" in out


def test_the_config_commands_work_without_a_server_or_a_config_file_for_the_socket(tmp_path):
    """`a2a-coord status` needs the admin socket path only (a bootstrap variable); config commands never build a client."""
    code, _, _ = run(tmp_path / "x.json", "validate")
    assert code == 1  # the file is missing; no AssertionError from the client factory
