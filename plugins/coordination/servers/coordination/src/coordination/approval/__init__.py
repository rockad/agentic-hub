"""Task approvals and scoping module."""

from __future__ import annotations

from coordination.approval.digest import UnapprovableTask, first_message_digest
from coordination.approval.scopes import (
    EDIT_EXCLUSIONS,
    SCOPE_TEXTS,
    SCOPES,
    scope_text,
    valid_scope,
)
from coordination.approval.service import (
    evaluate_live_predicate,
    has_active_key_for_principal,
)
from coordination.approval.store import ApprovalRow, ApprovalStore

__all__ = [
    "EDIT_EXCLUSIONS",
    "SCOPES",
    "SCOPE_TEXTS",
    "ApprovalRow",
    "ApprovalStore",
    "UnapprovableTask",
    "evaluate_live_predicate",
    "first_message_digest",
    "has_active_key_for_principal",
    "scope_text",
    "valid_scope",
]
