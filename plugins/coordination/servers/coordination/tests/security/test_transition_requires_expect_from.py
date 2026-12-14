"""Security invariant (X-1, spec 12.4): `_transition` requires `expect_from` with no default, and only `release_hold` and `approve` transition to `SUBMITTED` by `ADMIN`."""

from __future__ import annotations

import ast
import inspect
from pathlib import Path

import coordination
import pytest
from conftest import run
from coordination.service import CoordinationService
from coordination.service.errors import InvalidTransition
from coordination.service.states import Actor, State
from service_helpers import CARD_A, H_A1, H_A2, local, msg, service_env, to_meta

SRC = Path(coordination.__file__).resolve().parent


def test_transition_requires_expect_from_with_no_default():
    sig = inspect.signature(CoordinationService._transition)
    assert "expect_from" in sig.parameters, "CoordinationService._transition must require expect_from"
    param = sig.parameters["expect_from"]
    assert param.default is inspect.Parameter.empty, "expect_from must have no default"


def test_only_release_hold_and_approve_call_transition_with_submitted_and_admin():
    service_py = SRC / "service" / "service.py"
    tree = ast.parse(service_py.read_text(encoding="utf-8"), filename=str(service_py))

    class Visitor(ast.NodeVisitor):
        def __init__(self) -> None:
            self.stack: list[str] = []
            self.hits: list[tuple[str, ast.Call]] = []

        def visit_ClassDef(self, node: ast.ClassDef) -> None:
            self.stack.append(node.name)
            self.generic_visit(node)
            self.stack.pop()

        def visit_FunctionDef(self, node: ast.FunctionDef) -> None:
            self.stack.append(node.name)
            self.generic_visit(node)
            self.stack.pop()

        def visit_AsyncFunctionDef(self, node: ast.AsyncFunctionDef) -> None:
            self.stack.append(node.name)
            self.generic_visit(node)
            self.stack.pop()

        def visit_Call(self, node: ast.Call) -> None:
            f = node.func
            if isinstance(f, ast.Attribute) and f.attr == "_transition":
                kw = {k.arg: k.value for k in node.keywords if k.arg}
                to_src = ast.unparse(kw["to"]) if "to" in kw else ""
                actor_src = ast.unparse(kw["actor"]) if "actor" in kw else ""
                if "SUBMITTED" in to_src and "ADMIN" in actor_src:
                    self.hits.append((".".join(self.stack), node))
            self.generic_visit(node)

    v = Visitor()
    v.visit(tree)
    callers = {fn for fn, _ in v.hits}
    assert callers == {"CoordinationService.release_hold", "CoordinationService.approve"}, callers

    by_fn = dict(v.hits)
    for fn, call in by_fn.items():
        kw = {k.arg: ast.unparse(k.value) for k in call.keywords if k.arg}
        assert "expect_from" in kw, f"{fn} must pass expect_from explicitly"
        if fn == "CoordinationService.release_hold":
            assert "QUARANTINED" in kw["expect_from"] and "INPUT_REQUIRED" not in kw["expect_from"]
        else:
            assert "INPUT_REQUIRED" in kw["expect_from"] and "QUARANTINED" not in kw["expect_from"]
            assert "index_expect" in kw and "hold" in kw["index_expect"] and "None" in kw["index_expect"]


def test_transition_refuses_when_expect_from_does_not_match_logical_state(pg_db):
    async def go():
        async with service_env(pg_db()) as env:
            await env.add_session(H_A1)
            await env.add_session(H_A2)
            task = await env.service.send_message(
                local(CARD_A, H_A2), CARD_A, msg("question"), metadata=to_meta(H_A1)
            )
            await env.service.respond(local(CARD_A, H_A1), task.id, "input_required", text="need info")
            with pytest.raises(InvalidTransition):
                await env.service._transition(
                    task.id,
                    to=State.SUBMITTED,
                    actor=Actor.ADMIN,
                    who="admin:uid1000",
                    expect_from={State.QUARANTINED},
                    mutate=lambda _t, _w: None,
                )

    run(go())
