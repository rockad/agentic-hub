"""S3-SEC d2 (Opus whole-surface review S6): the agy key is read from the `a2a-coord` entry only.

Before: `a2a-agy-session`, `a2a-agy-pending` and `a2a-agy-listen` took the FIRST `a2ak_` token anywhere in
`~/.gemini/config/mcp_config.json`, so a stale or foreign key in an earlier server entry won silently and
was sent to the coordination server. Now `a2a_agy_key` (bin/a2a-lib.sh) walks the JSON (awk, no jq) and
takes only the token in `mcpServers` > `a2a-coord` > `headers` > `Authorization`:

- another server's `a2ak_`-looking token, however early, is never taken;
- two entries (`a2a` and `a2a-coord`): the `a2a-coord` one; no `a2a-coord` entry or no header there: no key;
- the same entry twice with different tokens is ambiguous: no key;
- a text that does not parse to a closed JSON object: no key;
- a bare key file (`keys/antigravity.key`) keeps its first-token rule.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
from pathlib import Path

import agy_hook_helpers as agy
import pytest
from conftest import PLUGIN_DIR

pytestmark = pytest.mark.hooks

LIB = PLUGIN_DIR / "bin" / "a2a-lib.sh"
GOOD = "a2ak_test_aaaa1111_goodsecretgoodsecretgoodsecret"
DECOY = "a2ak_test_bbbb2222_decoysecretdecoysecretdecoysec"
DRIVER = '. "$1"\nif a2a_agy_key "$2"; then echo "rc=0"; else echo "rc=1"; fi\necho "key=<$A2A_AGY_KEY>"\n'


@pytest.fixture(autouse=True)
def _need():
    if not LIB.is_file():
        pytest.skip(f"{LIB} is not present")
    if shutil.which("dash") is None or shutil.which("awk") is None:
        pytest.skip("dash and awk are needed")


def read_key(path: Path) -> tuple[str, str]:
    r = subprocess.run(
        [shutil.which("dash") or "dash", "-c", DRIVER, "dash", str(LIB), str(path)],
        capture_output=True, text=True, env={"PATH": os.environ.get("PATH", "/usr/bin:/bin")}, timeout=30, check=False,
    )
    assert r.stderr == ""
    rc, key = r.stdout.splitlines()
    return rc, key[len("key=<") : -1]


def entry(token: str | None, **extra: object) -> dict[str, object]:
    e: dict[str, object] = {"type": "http", "url": "http://127.0.0.1:8120/mcp", **extra}
    if token is not None:
        e["headers"] = {"Authorization": f"Bearer {token}"}
    return e


def config(tmp_path: Path, servers: dict[str, object], *, indent: int | None = None) -> Path:
    path = tmp_path / "mcp_config.json"
    path.write_text(json.dumps({"mcpServers": servers}, indent=indent))
    return path


@pytest.mark.parametrize("indent", [None, 2])
def test_another_servers_token_listed_first_is_not_taken(tmp_path, indent):
    path = config(tmp_path, {"stale": entry(DECOY), "a2a-coord": entry(GOOD)}, indent=indent)
    assert read_key(path) == ("rc=0", GOOD)


def test_a_token_in_an_earlier_field_of_the_same_file_is_not_taken(tmp_path):
    path = tmp_path / "mcp_config.json"
    path.write_text(json.dumps({"note": f"old key {DECOY}", "mcpServers": {"a2a-coord": entry(GOOD)}}))
    assert read_key(path) == ("rc=0", GOOD)


def test_two_server_entries_use_the_a2a_coord_one(tmp_path):
    path = config(tmp_path, {"a2a": entry(DECOY), "a2a-coord": entry(GOOD), "a2a-old": entry(DECOY)})
    assert read_key(path) == ("rc=0", GOOD)


def test_no_a2a_coord_entry_means_no_key_even_with_another_token_present(tmp_path):
    assert read_key(config(tmp_path, {"a2a": entry(DECOY), "other": entry(DECOY)})) == ("rc=1", "")


def test_an_a2a_coord_entry_without_an_authorization_header_means_no_key(tmp_path):
    assert read_key(config(tmp_path, {"a2a-coord": entry(None), "other": entry(DECOY)})) == ("rc=1", "")


def test_a_token_in_the_entrys_url_or_another_field_is_not_the_header_key(tmp_path):
    path = config(tmp_path, {"a2a-coord": entry(None, url=f"http://127.0.0.1:8120/mcp?k={DECOY}", env={"K": DECOY}), "other": entry(DECOY)})
    assert read_key(path) == ("rc=1", "")


def test_an_a2a_coord_key_nested_in_another_server_is_not_the_entry(tmp_path):
    path = config(tmp_path, {"other": {"env": {"a2a-coord": {"headers": {"Authorization": f"Bearer {DECOY}"}}}}})
    assert read_key(path) == ("rc=1", "")


def test_a_header_without_a_token_in_the_entry_gives_no_key_and_does_not_fall_through(tmp_path):
    path = config(tmp_path, {"a2a-coord": entry("something-else"), "other": entry(DECOY)})
    assert read_key(path) == ("rc=1", "")


def test_the_same_entry_twice_with_different_tokens_is_ambiguous(tmp_path):
    path = tmp_path / "mcp_config.json"
    one = json.dumps(entry(GOOD))
    two = json.dumps(entry(DECOY))
    path.write_text('{"mcpServers": {"a2a-coord": %s, "a2a-coord": %s}}' % (one, two))
    assert read_key(path) == ("rc=1", "")


def test_the_same_entry_twice_with_the_same_token_is_not_ambiguous(tmp_path):
    path = tmp_path / "mcp_config.json"
    one = json.dumps(entry(GOOD))
    path.write_text('{"mcpServers": {"a2a-coord": %s, "a2a-coord": %s}}' % (one, one))
    assert read_key(path) == ("rc=0", GOOD)


def test_braces_quotes_and_brackets_inside_other_values_do_not_move_the_walk(tmp_path):
    nasty = {"command": "sh", "args": ["-c", 'echo "}}]" {{ [ \\" } ', '{"a2a-coord": {"headers": {"Authorization": "Bearer %s"}}}' % DECOY]}
    path = config(tmp_path, {"nasty": nasty, "a2a-coord": entry(GOOD)})
    assert read_key(path) == ("rc=0", GOOD)


@pytest.mark.parametrize("cut", [20, 60, 90])
def test_a_truncated_file_gives_no_key(tmp_path, cut):
    text = json.dumps({"mcpServers": {"a2a-coord": entry(GOOD)}})
    path = tmp_path / "mcp_config.json"
    path.write_text(text[: len(text) - cut])
    assert read_key(path) == ("rc=1", "")


def test_a_file_with_an_extra_closing_brace_gives_no_key(tmp_path):
    path = tmp_path / "mcp_config.json"
    path.write_text(json.dumps({"mcpServers": {"a2a-coord": entry(GOOD)}}) + "}")
    assert read_key(path) == ("rc=1", "")


def test_a_header_key_of_another_case_is_not_the_authorization_header(tmp_path):
    e = {"url": "http://127.0.0.1:8120/mcp", "headers": {"authorization": f"Bearer {GOOD}"}}
    assert read_key(config(tmp_path, {"a2a-coord": e})) == ("rc=1", "")


@pytest.mark.parametrize("prefix", [b"\xef\xbb\xbf", b"\xef\xbb\xbf  ", b"  \xef\xbb\xbf"])
def test_a_utf8_bom_before_json_still_walks_the_a2a_coord_entry_only(tmp_path, prefix):
    path = tmp_path / "mcp_config.json"
    body = json.dumps({"mcpServers": {"stale": entry(DECOY), "a2a-coord": entry(GOOD)}}).encode("utf-8")
    path.write_bytes(prefix + body)
    assert read_key(path) == ("rc=0", GOOD)


def test_a_bare_key_file_keeps_the_first_token_rule(tmp_path):
    path = tmp_path / "antigravity.key"
    path.write_text(GOOD + "\n")
    assert read_key(path) == ("rc=0", GOOD)
    path.write_text(f"  \n{GOOD}\n{DECOY}\n")
    assert read_key(path) == ("rc=0", GOOD)


def test_missing_and_empty_files_give_no_key(tmp_path):
    assert read_key(tmp_path / "absent") == ("rc=1", "")
    empty = tmp_path / "empty"
    empty.write_text("")
    assert read_key(empty) == ("rc=1", "")


def test_without_awk_a_json_file_gives_no_key_and_a_bare_file_still_works(tmp_path):
    empty = tmp_path / "nobin"
    empty.mkdir()
    for tool in ("head", "tr", "grep"):
        (empty / tool).symlink_to(shutil.which(tool))
    path = config(tmp_path, {"a2a-coord": entry(GOOD)})
    env = {"PATH": str(empty)}
    r = subprocess.run([shutil.which("dash") or "dash", "-c", DRIVER, "dash", str(LIB), str(path)], capture_output=True, text=True, env=env, check=False)
    assert r.stdout.splitlines() == ["rc=1", "key=<>"]
    bare = tmp_path / "bare.key"
    bare.write_text(GOOD + "\n")
    r = subprocess.run([shutil.which("dash") or "dash", "-c", DRIVER, "dash", str(LIB), str(bare)], capture_output=True, text=True, env=env, check=False)
    assert r.stdout.splitlines() == ["rc=0", f"key=<{GOOD}>"]


# ---- end to end: the key that is sent is the a2a-coord one --------------------------------------


@pytest.mark.parametrize("name", [agy.PENDING, agy.SESSION])
def test_the_hooks_send_the_a2a_coord_key_and_never_the_decoy(tmp_path, name):
    stub = agy.start_stub()
    try:
        path = config(tmp_path, {"stale": entry(DECOY), "a2a-coord": entry(GOOD)})
        env = agy.hook_env(tmp_path, url=stub.url, key_file=path)
        stub.pending = agy.Reply(200, agy.announce_body(2))
        event = "SessionStart" if name == agy.SESSION else "PreInvocation"
        agy.run_hook(name, agy.hook_input(event=event), env)
        assert stub.seen, "the hook made no request"
        for s in stub.seen:
            assert s.headers["authorization"] == f"Bearer {GOOD}"
    finally:
        stub.server.shutdown()
        stub.server.server_close()


@pytest.mark.parametrize("name", [agy.PENDING, agy.SESSION])
def test_the_hooks_make_no_request_when_only_another_server_holds_a_key(tmp_path, name):
    stub = agy.start_stub()
    try:
        path = config(tmp_path, {"stale": entry(DECOY), "a2a-coord": entry(None)})
        env = agy.hook_env(tmp_path, url=stub.url, key_file=path)
        event = "SessionStart" if name == agy.SESSION else "PreInvocation"
        r = agy.run_hook(name, agy.hook_input(event=event), env)
        assert r.code == 0 and r.out in ("", "{}\n")
        assert stub.seen == []
    finally:
        stub.server.shutdown()
        stub.server.server_close()


def test_the_default_key_file_is_resolved_the_same_way(tmp_path):
    """The one-release fallback `~/.gemini/config/mcp_config.json` goes through the same reader."""
    stub = agy.start_stub()
    try:
        cfg = tmp_path / ".gemini" / "config"
        cfg.mkdir(parents=True)
        config_path = cfg / "mcp_config.json"
        config_path.write_text(json.dumps({"mcpServers": {"first": entry(DECOY), "a2a-coord": entry(GOOD)}}))
        config_path.chmod(0o600)
        env = agy.hook_env(tmp_path, url=stub.url, key_file=None)
        stub.pending = agy.Reply(200, agy.announce_body(1))
        agy.run_hook(agy.PENDING, agy.hook_input(), env)
        assert stub.calls("/wake/pending")[0].headers["authorization"] == f"Bearer {GOOD}"
    finally:
        stub.server.shutdown()
        stub.server.server_close()
