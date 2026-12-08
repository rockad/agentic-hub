"""The small rules of the wake path (spec 7.4, 7.5, 7.1).

- `anti_loop_blocked`: after three consecutive wakes of a handle that were not confirmed for the
  same pending set, wakes for that set stop until the set changes or one hour passes (spec 7.4).
  It is a pure function of the handle's newest `wakes` rows (each carries its `set_hash`), so it
  has no state of its own and a restart does not forget a stop (user decision 2026-11-20).
- `reoffer_hold_remaining`: a pending set that was woken for and confirmed is not woken for again
  until the re-offer window has run out (B4: the re-armed listener of the woken turn).
- `Announcer`: the `announce` dedupe of `/wake/pending`: true only when the count is above zero
  and changed since the last announcement to the handle, or ten minutes passed (spec 7.5).
- `ParkLimiter`: the `429` of spec 7.1 ("listener polling faster than allowed").

`Announcer` and `ParkLimiter` keep per-process state, lost at a restart. That is safe for each:
the hard bound on wakes is the budget, read from the `wakes` rows; a restart only repeats one
announcement and clears the park counters. [design] for the numbers the spec does not fix (the
limiter's, below).
"""

from __future__ import annotations

import hashlib
from collections import deque
from collections.abc import Sequence
from datetime import datetime, timedelta

from coordination import tunables
from coordination.wake.store import WakeRow

# The tunable rules are `server.*` keys of config.json, read when the object is built or the check runs:
# - spec 7.4: "three consecutive wakes ... for the same pending set" (`wake_antiloop_streak`), then "one hour"
#   (`wake_antiloop_hold_h`);
# - spec 7.5: the same count is announced again after ten minutes (`wake_announce_repeat_s`);
# - [design] a listener may park at most `wake_park_limit` times per `wake_park_window_s` per handle. A healthy
#   session parks once per finished turn or per 900 s round; a faster loop is the runaway the budget is for.
#: Bound on remembered handles, so a flood of registrations cannot grow the maps without limit.
MAX_TRACKED = 4096


def fingerprint(task_ids: frozenset[str]) -> str:
    """A short stable name for a pending set: the hash of its sorted ids. Ids only, no content."""
    h = hashlib.sha256()
    for task_id in sorted(task_ids):
        h.update(task_id.encode())
        h.update(b"\n")
    return h.hexdigest()[:16]


def anti_loop_blocked(
    newest_first: Sequence[WakeRow],
    key: str,
    now: datetime,
    *,
    streak: int | None = None,
    hold: timedelta | None = None,
) -> bool:
    """True while wakes of a handle for the pending set `key` are stopped. `streak` and `hold` are unset by
    the callers: `server.wake_antiloop_streak` and `server.wake_antiloop_hold_h`.

    `newest_first` is the handle's newest `wakes` rows (at least `streak` of them are read). The
    streak is the run of newest rows that are for `key` and unconfirmed, each less than `hold`
    after the one before it. A row for another set, a confirmed row, or a gap of an hour ends the
    run, so a changed set (a new hash) or a confirmation starts a fresh streak. The set is stopped
    when the run has `streak` rows and the newest is less than `hold` old.
    """
    cfg = tunables.get()
    streak = cfg.wake_antiloop_streak if streak is None else streak
    hold = timedelta(hours=cfg.wake_antiloop_hold_h) if hold is None else hold
    if len(newest_first) < streak or now - newest_first[0].at >= hold:
        return False
    run = newest_first[:streak]
    if any(r.set_hash != key or r.confirmed_at is not None for r in run):
        return False
    return all(older.at + hold > newer.at for newer, older in zip(run, run[1:], strict=False))


def reoffer_cap_reached(
    newest_first: Sequence[WakeRow],
    key: str,
    reoffer_max: int,
    changed_at: datetime | None = None,
) -> bool:
    """True when a sent-answer set `key` has already been woken and confirmed at least
    `max(reoffer_max, 1)` times since `changed_at`, bounding sent-answer re-offers."""
    cap = max(reoffer_max, 1)
    confirmed = sum(
        1
        for r in newest_first
        if r.set_hash == key and r.confirmed_at is not None and (changed_at is None or r.at >= changed_at)
    )
    return confirmed >= cap


def reoffer_hold_remaining(
    newest_first: Sequence[WakeRow],
    key: str,
    now: datetime,
    hold: timedelta,
    changed_at: datetime | None = None,
) -> timedelta | None:
    """How long a pending set `key` stays quiet after it was woken for and the session showed up,
    or None when it may be woken for now (B4).

    A wake that was confirmed (the session's hook or `a2a_inbox` reached the server) has delivered
    the set once; waking again for the same set before the re-offer window (`hold`, the
    `server.reoffer_after_s` of a task's first offer) has run out is the double wake of B4: the woken
    turn re-arms a listener at once and the task is still unconfirmed (never listed). So the set is
    held until `hold` after its newest confirmed wake. A wake for another set (a new task) is not
    held, an unconfirmed wake is not a delivery (the 120 s redelivery of spec 7.5 stays), and the
    hold is a pure function of the `wakes` rows and the set's `changed_at`, so it survives a
    restart like the anti-loop stop. `newest_first` is the handle's recent rows; a row older than
    `hold` cannot hold anything.

    `changed_at` is the newest time any task of the set was written. A task id stays the same when
    the same task comes back (a question answered, a second follow-up), so the hash alone cannot
    tell that; a confirmed wake older than `changed_at` was for an earlier state of the set and
    holds nothing. A listing in `a2a_inbox` does not write the task, so the B4 case (nothing
    changed between wake 1 and the re-armed listener) is still held. None means unknown: hold.
    """
    for row in newest_first:
        if now - row.at >= hold:
            break  # rows are newest first: nothing older can hold
        if changed_at is not None and row.at < changed_at:
            break  # the set changed after this wake and after every older one
        if row.set_hash == key and row.confirmed_at is not None:
            return row.at + hold - now
    return None


class Announcer:
    def __init__(self, *, repeat: timedelta | None = None) -> None:
        self._repeat = timedelta(seconds=tunables.get().wake_announce_repeat_s) if repeat is None else repeat
        self._last: dict[str, tuple[int, str, datetime]] = {}

    def check(self, handle: str, pending: int, now: datetime, *, record: bool, token: str = "") -> bool:
        """Should this pending count be announced to `handle` now? With `record`, an announcement
        is remembered (the `announce=1` form); without it the call changes nothing. A count of
        zero clears the memory, so a later non-zero count is announced afresh [design].

        `token` (WS2 of Z25, the sender counter) names the set the count is of: a different token is
        a different set, announced at once even when the count is the same, so a new answer is never
        held back by the dedupe. The default empty token keeps the count-only rule."""
        if pending <= 0:
            if record:
                self._last.pop(handle, None)
            return False
        last = self._last.get(handle)
        fresh = last is None or last[0] != pending or last[1] != token or now - last[2] >= self._repeat
        if fresh and record:
            if last is None and len(self._last) >= MAX_TRACKED:
                self._last.pop(next(iter(self._last)))
            self._last[handle] = (pending, token, now)
        return fresh


class ParkLimiter:
    """At most `limit` parks per `window_s` per handle, by the monotonic clock."""

    def __init__(self, *, limit: int | None = None, window_s: float | None = None) -> None:
        cfg = tunables.get()
        self._limit = cfg.wake_park_limit if limit is None else limit
        self._window = float(cfg.wake_park_window_s) if window_s is None else window_s
        self._seen: dict[str, deque[float]] = {}

    def check(self, handle: str, now_m: float) -> float | None:
        """None if the park may go ahead (and is counted), else the seconds to wait."""
        times = self._seen.get(handle)
        if times is None:
            if len(self._seen) >= MAX_TRACKED:
                self._seen.pop(next(iter(self._seen)))
            times = self._seen[handle] = deque()
        while times and now_m - times[0] >= self._window:
            times.popleft()
        if len(times) >= self._limit:
            return max(self._window - (now_m - times[0]), 1.0)
        times.append(now_m)
        return None
