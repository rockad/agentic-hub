"""Migration 9: `sessions.bind_epoch` and `task_approvals.bound_epoch` / `peer_epoch` (#170 point 4).

The DDL below is a frozen copy: do not edit it after release, add a new step instead.

`approved_at` was compared with `rebound_at` and `revived_at`, all three written from the application clock
before the statement ran. A bind that read its clock first and reached the session row after `approve` had locked it
committed an earlier `rebound_at` than the approval's `approved_at`, so the bound session had changed and the
predicate said it had not. A counter written in the bind statement itself, under the row lock, has no such order.

- `sessions.bind_epoch` goes up by one, in the same statement, on every bind by a different `Mcp-Session-Id` and on every
  revive. NOT NULL DEFAULT 0: every existing session starts at 0.
- `task_approvals.bound_epoch` is the epoch of the bound session when the approval was created; `peer_epoch` the epoch
  of the original sender's session (NULL when the approval records no sender handle, or that session has no row).

Approvals that exist at this step have no epoch to compare. There is no backwards-compatibility work before 1.0
(the pre-1.0 standing rule, spec 4.5), so this step ends every still-active one (`end_reason = 'cap'`: the expired-approval reason) instead
of teaching the predicate a second rule. Their tasks stay as they are; a task that needs one asks the administrator
again. `bound_epoch` is filled with -1 for the rows that exist, a value no session has, so even a row this
UPDATE missed would never match; the default is then dropped, the column is NOT NULL for every new row.
"""

from __future__ import annotations

import sqlalchemy as sa

VERSION = 9
NAME = "bind epoch"


def upgrade(conn: sa.Connection) -> None:
    conn.execute(sa.text("ALTER TABLE sessions ADD COLUMN bind_epoch INTEGER NOT NULL DEFAULT 0"))
    conn.execute(sa.text("ALTER TABLE task_approvals ADD COLUMN bound_epoch INTEGER NOT NULL DEFAULT -1"))
    conn.execute(sa.text("ALTER TABLE task_approvals ALTER COLUMN bound_epoch DROP DEFAULT"))
    conn.execute(sa.text("ALTER TABLE task_approvals ADD COLUMN peer_epoch INTEGER"))
    conn.execute(
        sa.text("UPDATE task_approvals SET ended_at = CURRENT_TIMESTAMP, end_reason = 'cap' WHERE ended_at IS NULL")
    )
