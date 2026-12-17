"""Security invariant (D-H, spec 6.3): `/a2a/v1` has no alias oracle, and `service/` / `a2a/` never import `alias_registry`."""

from __future__ import annotations

import ast
import re
from pathlib import Path

import pytest
from a2a_helpers import CARD_CLAUDE, H_CLAUDE, make_a2a_env
from conftest import run
from mcp_helpers import H_CLAUDE2

import coordination
from coordination.identity import AliasRegistry

SRC = Path(coordination.__file__).resolve().parent

_UUID = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")
_TIME = re.compile(r"\d{4}-\d{2}-\d{2}T[\d:.]+(?:Z|[+-]\d{2}:\d{2})?")


def _normal(text: str) -> str:
    text = re.sub(r'"id":\s*\d+', '"id":<N>', text)
    text = re.sub(r'"messageId":\s*"[mr]-\d+"', '"messageId":"<M>"', text)
    return _TIME.sub("<T>", _UUID.sub("<ID>", text))


def _rpc_send(wire, token, to_value, n):
    params = {
        "tenant": CARD_CLAUDE,
        "configuration": {"returnImmediately": True},
        "message": {
            "messageId": f"m-{n}",
            "role": "ROLE_USER",
            "parts": [{"text": "hello"}],
            "metadata": {"coord": {"to": to_value}},
        },
    }
    return wire.rpc(token, "SendMessage", params)


def _rest_send(wire, token, to_value, n):
    body = {
        "configuration": {"returnImmediately": True},
        "message": {
            "messageId": f"r-{n}",
            "role": "ROLE_USER",
            "parts": [{"text": "hello"}],
            "metadata": {"coord": {"to": to_value}},
        },
    }
    return wire.rest(token, "POST", f"/{CARD_CLAUDE}/message:send", json_body=body)


@pytest.fixture
def env(pg_db):
    e = make_a2a_env(pg_db)
    e.base.add_session(H_CLAUDE)
    e.base.add_session(H_CLAUDE2)
    return e


@pytest.mark.parametrize(("binding", "send"), [("jsonrpc", _rpc_send), ("rest", _rest_send)])
def test_a2a_v1_alias_in_coord_to_returns_byte_identical_invalid_params_with_no_oracle(
    env, monkeypatch, binding, send
):
    aliases = AliasRegistry(env.engine, env.base.clock, audit=env.base.audit_log)
    run(aliases.set_alias("live-alias", H_CLAUDE, actor="admin:uid1000"))
    run(aliases.set_alias("released-alias", H_CLAUDE2, actor="admin:uid1000"))
    run(aliases.release_alias("released-alias", actor="admin:uid1000"))

    calls: list[str] = []
    orig_resolve = AliasRegistry.resolve

    async def spy_resolve(self, alias: str):
        calls.append(alias)
        return await orig_resolve(self, alias)

    monkeypatch.setattr(AliasRegistry, "resolve", spy_resolve)

    wire = env.wire()
    for token in (env.keys.peer, env.keys.agy):
        answers = []
        for idx, candidate in enumerate(("live-alias", "never-registered", "released-alias")):
            r = send(wire, token, candidate, idx)
            assert candidate not in r.text
            answers.append((r.status_code, r.headers["content-type"].split(";")[0], _normal(r.text)))
        assert len(set(answers)) == 1, (binding, answers)
        if binding == "jsonrpc":
            assert r.json()["error"]["code"] == -32602
        else:
            assert answers[0][0] == 400 and "INVALID_PARAMS" in answers[0][2]
    assert calls == []


def _scan_forbidden_imports(tree: ast.AST) -> list[str]:
    hits: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                if "coordination.identity.aliases" in alias.name or "alias_registry" in alias.name:
                    hits.append(alias.name)
        elif isinstance(node, ast.ImportFrom):
            mod = node.module or ""
            names = [a.name for a in node.names]
            if "coordination.identity.aliases" in mod or "alias_registry" in names or "AliasRegistry" in names:
                hits.append(f"{mod}:{','.join(names)}")
        elif isinstance(node, ast.Name) and node.id in {"alias_registry", "AliasRegistry"}:
            hits.append(node.id)
        elif isinstance(node, ast.Attribute) and node.attr == "alias_registry":
            hits.append("alias_registry")
    return hits


def test_service_and_a2a_never_import_alias_registry():
    # Positive control: scanner catches forbidden import/name
    assert _scan_forbidden_imports(ast.parse("from coordination.store.tables import alias_registry"))
    assert _scan_forbidden_imports(ast.parse("from coordination.identity.aliases import AliasRegistry"))

    checked = 0
    offenders: list[tuple[str, list[str]]] = []
    for subdir in ("service", "a2a"):
        for path in sorted((SRC / subdir).rglob("*.py")):
            checked += 1
            tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
            hits = _scan_forbidden_imports(tree)
            if hits:
                offenders.append((str(path.relative_to(SRC)), hits))
    assert checked >= 10
    assert offenders == [], f"forbidden alias_registry usage found: {offenders}"


def test_mcp_local_harness_unknown_alias_and_unknown_handle_are_identical(pg_db):
    env = make_a2a_env(pg_db)
    env.base.add_session(H_CLAUDE)
    c = env.base.client()
    c.initialize(env.keys.claude)
    assert not c.call(env.keys.claude, "a2a_hello", {"handle": H_CLAUDE}).is_error

    by_alias = c.call(env.keys.claude, "a2a_send", {"to": "missing-alias", "text": "hello"})
    by_handle = c.call(env.keys.claude, "a2a_send", {"to": f"{CARD_CLAUDE}/nobody~00000000", "text": "hello"})
    assert by_alias.is_error and by_handle.is_error
    assert by_alias.data == by_handle.data
    assert by_alias.text == by_handle.text
