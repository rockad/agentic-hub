""""Offered until confirmed" arithmetic (spec 6.3).

`next_offer_at` after the n-th offer is `last_offered_at + server.reoffer_after_s * 3^(n-1)`. After
`server.reoffer_max` offers a task stops causing wakes; it stays in the inbox and the pending count.
The count stops at the cap and the window length stays at its last value, so a task offered
beyond the cap neither grows its window without bound nor loses its card-queue fallback.

Only a listing that is a real (re-)offer counts: see `offer_due`.
"""

from __future__ import annotations

from datetime import datetime, timedelta


def offer_delay(n: int, reoffer_after_s: int) -> timedelta:
    """The wait after the n-th offer (n counts from 1): `reoffer_after_s * 3^(n-1)` seconds."""
    if n < 1:
        raise ValueError("offers are counted from 1")
    return timedelta(seconds=reoffer_after_s * 3 ** (n - 1))


def next_offer_at(last_offered_at: datetime, n: int, reoffer_after_s: int) -> datetime:
    return last_offered_at + offer_delay(n, reoffer_after_s)


def after_offer(
    offer_count: int, now: datetime, reoffer_after_s: int, reoffer_max: int
) -> tuple[int, datetime]:
    """The (offer_count, next_offer_at) a task has once it is offered at `now`."""
    n = min(offer_count + 1, reoffer_max)
    return n, next_offer_at(now, n, reoffer_after_s)


def offer_due(offer_count: int, next_offer_at: datetime | None, now: datetime) -> bool:
    """True when listing the task at `now` is a real (re-)offer and so advances the count.

    A task never offered (`offer_count` 0) is offered by its first listing, whatever `next_offer_at`
    says (a routed task's `next_offer_at` is the end of its first window, set at admission). After
    that a listing is an offer only once the window has run out (`now >= next_offer_at`); a read
    inside the window is idempotent, so a few `a2a_inbox` calls cannot use up `server.reoffer_max`
    and silence the wakes of a task nobody answered (B11).
    """
    return offer_count <= 0 or next_offer_at is None or now >= next_offer_at


def on_listing(
    offer_count: int,
    next_offer_at_: datetime | None,
    now: datetime,
    reoffer_after_s: int,
    reoffer_max: int,
) -> tuple[int, datetime] | None:
    """What listing a task in `a2a_inbox` at `now` records: the new (offer_count, next_offer_at)
    when the listing is a real (re-)offer (`offer_due`), else None (a read; nothing changes)."""
    if not offer_due(offer_count, next_offer_at_, now):
        return None
    return after_offer(offer_count, now, reoffer_after_s, reoffer_max)


def wakes_stopped(offer_count: int, reoffer_max: int) -> bool:
    """True once the task has been offered `server.reoffer_max` times: no further wakes for it."""
    return offer_count >= reoffer_max
