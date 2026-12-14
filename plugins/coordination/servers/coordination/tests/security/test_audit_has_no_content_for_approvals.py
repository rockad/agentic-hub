"""WS5 security red test (spec 6.6, 12.4 F10): approval and alias audit events hold no content."""

from __future__ import annotations

import pytest
from coordination.audit.events import REQUIRED_DETAIL, AuditError, AuditEvent, validate


def test_approval_and_alias_audit_events_exist_with_required_details():
    expected = {
        "approval_granted": {"task_id", "scope", "mode", "bound_handle", "origin", "first_digest", "expires_at"},
        "approval_ended": {"task_id", "end_reason"},
        "approval_followup": {"task_id", "after_approval_n"},
        "alias_registered": {"alias", "card_id", "handle"},
        "alias_rebound": {"alias", "from_handle", "to_handle"},
        "alias_released": {"alias", "handle"},
    }
    values = {e.value for e in AuditEvent}
    for name, required in expected.items():
        assert name in values, name
        event = AuditEvent(name)
        assert required <= REQUIRED_DETAIL[event], name


def test_approval_audit_rows_refuse_forbidden_content_keys_and_secrets():
    event = AuditEvent("approval_granted")
    valid = {
        "task_id": "00000000-0000-4000-8000-000000000001",
        "scope": "read",
        "mode": "approve",
        "bound_handle": "claude-code@box/one~aaaaaaa1",
        "origin": "local",
        "first_digest": "a" * 64,
        "expires_at": "2026-12-15T12:00:00+00:00",
    }
    assert validate(event, "admin:uid1000", valid["task_id"], valid)["scope"] == "read"

    for bad_key in ("body", "message", "text", "content", "prompt", "secret", "token"):
        with pytest.raises(AuditError):
            validate(event, "admin:uid1000", valid["task_id"], {**valid, bad_key: "leaked"})

    with pytest.raises(AuditError):
        validate(event, "admin:uid1000", valid["task_id"], {**valid, "first_digest": "a2ak_dev_0a1b2c3d_" + "S" * 43})
