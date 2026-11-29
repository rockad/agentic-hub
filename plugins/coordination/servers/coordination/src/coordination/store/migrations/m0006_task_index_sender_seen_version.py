"""Migration 6: `task_index.sender_seen_version` (WS2 of decision Z25, field-test row B3).

The DDL below is a frozen copy: do not edit it after release, add a new step instead.

The sender update counter ("M of your sent tasks have an answer") must count a task once, and stop
counting it when the sender has looked at it. The column holds the SDK task version
(`task_versions.version`, bumped by every write) the sender last read through `a2a_get` or
`a2a_wait` (or produced itself by cancelling). A sent task in an answered state counts while the
column is NULL or older than the task's version, so a later change of state brings it back, and the
mark is race-free: a version written after the sender's read is always newer than what it marked.

Tasks that already exist when this step runs are marked as seen at their current version, so an
upgrade does not announce every old answer at once. The backfill needs the SDK's `task_versions`
table, which the SDK stream creates first (`migrate_all`); a coordination-only run on an empty
database has none and nothing to backfill.

No index: the counter reads the sender's own rows through `ix_task_index_from_principal`.
"""

from __future__ import annotations

import sqlalchemy as sa

VERSION = 6
NAME = "task_index sender_seen_version"


def upgrade(conn: sa.Connection) -> None:
    conn.execute(sa.text("ALTER TABLE task_index ADD COLUMN sender_seen_version INTEGER"))
    if sa.inspect(conn).has_table("task_versions"):
        conn.execute(
            sa.text(
                "UPDATE task_index SET sender_seen_version = "
                "(SELECT v.version FROM task_versions v WHERE v.task_id = task_index.task_id)"
            )
        )
