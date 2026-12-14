"""Security invariant (M-6, spec 12.4): `task_approvals` write paths and `release_hold` caller are pinned."""

from __future__ import annotations

import ast
from pathlib import Path

import coordination

SRC = Path(coordination.__file__).resolve().parent


def _modules() -> list[tuple[str, ast.Module]]:
    return [
        (p.relative_to(SRC).as_posix(), ast.parse(p.read_text(encoding="utf-8"), filename=str(p)))
        for p in sorted(SRC.rglob("*.py"))
    ]


def test_approval_store_exists_and_is_the_only_writer_of_task_approvals():
    approval_store = SRC / "approval" / "store.py"
    assert approval_store.is_file(), "coordination/approval/store.py must exist"

    insert_files: set[str] = set()
    update_grant_files: list[str] = []
    clear_ended_files: list[str] = []
    grant_fields = {
        "expires_at", "scope", "bound_handle", "peer_principal", "peer_handle",
        "body_sha256", "covered_messages", "covered_user_messages", "max_followups",
        "approved_at", "approved_by",
    }

    for rel, tree in _modules():
        text = (SRC / rel).read_text(encoding="utf-8")
        if "task_approvals" not in text:
            continue
        for node in ast.walk(tree):
            if isinstance(node, ast.Call):
                f = node.func
                is_insert_fn = (isinstance(f, ast.Attribute) and f.attr == "insert") or (
                    isinstance(f, ast.Name) and (f.id == "insert" or f.id == "pg_insert" or f.id.endswith("_insert"))
                )
                is_method_on_table = isinstance(f, ast.Attribute) and f.attr == "insert" and "task_approvals" in ast.unparse(f.value)
                args_mention_table = any("task_approvals" in ast.unparse(arg) for arg in node.args) or any(
                    "task_approvals" in ast.unparse(kw.value) for kw in node.keywords
                )
                if (is_insert_fn and args_mention_table) or is_method_on_table:
                    insert_files.add(rel)
                call_src = ast.unparse(node)
                if "update(task_approvals)" in call_src:
                    for kw in node.keywords:
                        if kw.arg in grant_fields:
                            update_grant_files.append(f"{rel}:{kw.arg}")
                        if kw.arg == "ended_at" and isinstance(kw.value, ast.Constant) and kw.value.value is None:
                            clear_ended_files.append(rel)

    assert insert_files == {"approval/store.py"}, f"unexpected task_approvals inserts: {sorted(insert_files)}"
    assert update_grant_files == [], f"grant fields must never be updated: {update_grant_files}"
    assert clear_ended_files == [], f"ended_at must never be cleared: {clear_ended_files}"


def test_approval_grant_store_is_called_only_from_review_approve_and_service_approve():
    store_importers: list[str] = []
    insert_callers: list[str] = []
    approve_callers: set[str] = set()
    for rel, tree in _modules():
        for node in ast.walk(tree):
            if (
                isinstance(node, ast.ImportFrom)
                and node.module
                and "approval.store" in node.module
                and any(alias.name != "ApprovalRow" for alias in node.names)
            ):
                store_importers.append(rel)
            if isinstance(node, ast.Call):
                f = node.func
                if (isinstance(f, ast.Attribute) and f.attr == "insert_in") or (
                    isinstance(f, ast.Name) and f.id == "insert_in"
                ):
                    insert_callers.append(rel)
                if isinstance(f, ast.Attribute) and f.attr == "approve":
                    approve_callers.add(rel)
    assert store_importers, "approval.store (ApprovalStore) must be imported by the approve path"
    assert set(store_importers) <= {"admin/review.py", "service/service.py", "approval/__init__.py"}, store_importers
    assert insert_callers == ["service/service.py"], insert_callers
    assert approve_callers == {"admin/review.py", "admin/ops.py"}, sorted(approve_callers)


def test_release_hold_sole_caller_is_review_admin_release():
    hits: list[str] = []
    for rel, tree in _modules():
        for node in ast.walk(tree):
            if isinstance(node, ast.Call):
                f = node.func
                if (isinstance(f, ast.Attribute) and f.attr == "release_hold") or (
                    isinstance(f, ast.Name) and f.id == "release_hold"
                ):
                    hits.append(rel)
    assert hits == ["admin/review.py"]
