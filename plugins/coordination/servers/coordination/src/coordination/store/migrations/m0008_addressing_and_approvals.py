"""Migration 8: `sessions` state/binder columns, `alias_registry` and `task_approvals` (Z36, WS1).

The DDL below is a frozen copy: do not edit it after release, add a new step instead.
"""

from __future__ import annotations

import sqlalchemy as sa

VERSION = 8
NAME = "addressing and approvals"


def upgrade(conn: sa.Connection) -> None:
    conn.execute(sa.text("ALTER TABLE sessions ADD COLUMN state VARCHAR(16)"))
    conn.execute(sa.text("ALTER TABLE sessions ADD COLUMN state_at TIMESTAMP WITH TIME ZONE"))
    conn.execute(sa.text("ALTER TABLE sessions ADD COLUMN revived_at TIMESTAMP WITH TIME ZONE"))
    conn.execute(sa.text("ALTER TABLE sessions ADD COLUMN rebound_at TIMESTAMP WITH TIME ZONE"))
    conn.execute(sa.text("ALTER TABLE sessions ADD COLUMN bound_mcp_sid_sha256 VARCHAR(64)"))

    meta = sa.MetaData()
    sa.Table(
        "alias_registry",
        meta,
        sa.Column("alias", sa.String(32), primary_key=True),
        sa.Column("card_id", sa.String(80), nullable=False),
        sa.Column("handle", sa.String(128), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("bound_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("created_by", sa.String(255), nullable=False),
        sa.UniqueConstraint("handle", name="uq_alias_registry_handle"),
    )
    approvals = sa.Table(
        "task_approvals",
        meta,
        sa.Column("task_id", sa.String(36), primary_key=True),
        sa.Column("body_sha256", sa.String(64), nullable=False),
        sa.Column("scope", sa.String(24), nullable=False),
        sa.Column("bound_handle", sa.String(128), nullable=False),
        sa.Column("peer_principal", sa.String(255), nullable=False),
        sa.Column("peer_handle", sa.String(128), nullable=True),
        sa.Column("origin", sa.String(16), nullable=False),
        sa.Column("mode", sa.String(16), nullable=False),
        sa.Column("covered_messages", sa.Integer, nullable=False),
        sa.Column("covered_user_messages", sa.Integer, nullable=False),
        sa.Column("approved_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("max_followups", sa.SmallInteger, nullable=False),
        sa.Column("approved_by", sa.String(255), nullable=False),
        sa.Column("ended_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("end_reason", sa.String(24), nullable=True),
    )
    sa.Index("ix_task_approvals_bound_handle", approvals.c.bound_handle)
    meta.create_all(conn, checkfirst=False)
