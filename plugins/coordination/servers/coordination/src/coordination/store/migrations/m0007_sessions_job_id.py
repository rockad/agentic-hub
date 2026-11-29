"""Migration 7: `sessions.job_id` (Z27, field-test row B15).

The DDL below is a frozen copy: do not edit it after release, add a new step instead.

A Claude Code background job has a short id (the one `claude agents` prints, the basename of the
job's own directory) that stays the same when the job is resumed, while the session id, and with it
the handle suffix, changes. The registration hook sends that id so `a2a_peers` can show it next to
the handle. The column is DISPLAY ONLY: it is never a routing key, never part of a handle and never
read for authentication. It is a nullable short string: NULL is "not a background job, or not told"
(every row written before this step, every attended session, every agy session).

No index: it is read only with the session row.
"""

from __future__ import annotations

import sqlalchemy as sa

VERSION = 7
NAME = "sessions job_id"


def upgrade(conn: sa.Connection) -> None:
    conn.execute(sa.text("ALTER TABLE sessions ADD COLUMN job_id VARCHAR(32)"))
