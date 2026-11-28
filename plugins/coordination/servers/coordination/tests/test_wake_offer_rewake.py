"""B4 and B11 without a database: reads are idempotent for `offer_count`, and a re-armed listener is
not released again for a pending set that was already woken for and confirmed, until the re-offer
window has run out.

`WakeService.try_wake` runs for real here, over in-memory stand-ins for its two collaborators: a
wake store that keeps the `wakes` rows (with the real confirm rule), and a task service whose
wake snapshot applies the same rule as `CoordTaskStore.count_pending` (new, or due again under the
offer cap) over a dict of tasks, and whose `inbox` applies `offers.on_listing`, the function the
real `CoordinationService.inbox` uses. The Postgres-backed versions are in `test_service_flow.py`
and `test_wake.py`.
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

from coordination.service import offers
from coordination.service.types import WakeSnapshot
from coordination.wake.rules import ANTI_LOOP_STREAK, anti_loop_blocked, reoffer_hold_remaining
from coordination.wake.service import CONFIRM_WINDOW, WakeService
from coordination.wake.store import BUDGET_WINDOW, WakeRow
from coordination.wake.table import ListenerTable

T0 = datetime(2026, 11, 29, 12, 0, 0, tzinfo=UTC)
HANDLE = "claude-code@box/pm~aaaaaaa1"
BASE = 600  # A2A_REOFFER_AFTER_S
MAX = 5  # A2A_REOFFER_MAX


class FakeClock:
    def __init__(self) -> None:
        self.t = T0

    def now(self) -> datetime:
        return self.t

    def monotonic(self) -> float:
        return (self.t - T0).total_seconds()

    def advance(self, seconds: float) -> None:
        self.t += timedelta(seconds=seconds)


class FakeWakeStore:
    """The `wakes` rows of one handle, with `WakeStore`'s read and confirm semantics."""

    def __init__(self) -> None:
        self.rows: list[WakeRow] = []

    async def recent(self, handle: str, since: datetime) -> list[WakeRow]:
        return [r for r in self._newest() if r.at > since]

    async def latest(self, handle: str, n: int) -> list[WakeRow]:
        return self._newest()[:n]

    async def insert(self, handle: str, at: datetime, pending_n: int, set_hash: str) -> int:
        self.rows.append(WakeRow(len(self.rows) + 1, at, pending_n, None, set_hash))
        return len(self.rows)

    async def confirm(self, handle: str, now: datetime, window: timedelta) -> int:
        n = 0
        for i, r in enumerate(self.rows):
            if r.confirmed_at is None and r.at >= now - window:
                self.rows[i] = WakeRow(r.wake_id, r.at, r.pending_n, now, r.set_hash)
                n += 1
        return n

    def _newest(self) -> list[WakeRow]:
        return sorted(self.rows, key=lambda r: (r.at, r.wake_id), reverse=True)


@dataclass
class FakeTask:
    offer_count: int = 0
    next_offer_at: datetime | None = None
    changed_at: datetime = T0  # the task's status timestamp: moves on every write, not on a listing
    state: str = "submitted"  # submitted | input | working
    unread: int = 0


@dataclass
class FakeTasks:
    """Own tasks of one handle, with the index columns and the status timestamp the wake rule reads."""

    clock: FakeClock
    tasks: dict[str, FakeTask] = field(default_factory=dict)

    def send(self, task_id: str) -> None:
        # a routed task: not offered yet, `next_offer_at` is the end of its first window (service.py)
        now = self.clock.now()
        self.tasks[task_id] = FakeTask(0, now + timedelta(seconds=BASE), now)

    def ask(self, task_id: str) -> None:
        """The agent listed the task and asked the originator a question (INPUT_REQUIRED)."""
        t = self.tasks[task_id]
        t.state, t.changed_at = "input", self.clock.now()

    def answer(self, task_id: str) -> None:
        """The originator answered: back to SUBMITTED, offered again (`_follow_up`)."""
        now = self.clock.now()
        self.tasks[task_id] = FakeTask(0, now + timedelta(seconds=BASE), now)

    def accept(self, task_id: str) -> None:
        t = self.tasks[task_id]
        t.state, t.unread, t.changed_at = "working", 0, self.clock.now()

    def follow_up(self, task_id: str) -> None:
        t = self.tasks[task_id]
        t.unread, t.changed_at = t.unread + 1, self.clock.now()

    def read_followups(self, task_id: str) -> None:
        """The agent handled the follow-ups (a write to the task clears the unread count)."""
        t = self.tasks[task_id]
        t.unread, t.changed_at = 0, self.clock.now()

    async def wake_snapshot(self, handle: str) -> WakeSnapshot:
        now = self.clock.now()
        ids = {
            tid
            for tid, t in self.tasks.items()
            if (t.state == "working" and t.unread > 0)
            or (
                t.state == "submitted"
                and (t.offer_count == 0 or ((t.next_offer_at is None or t.next_offer_at <= now) and t.offer_count < MAX))
            )
        }
        changed = max((self.tasks[i].changed_at for i in ids), default=None)
        return WakeSnapshot(frozenset(ids), len(self.tasks), changed)

    def inbox(self) -> None:
        """`a2a_inbox`: list every task, recording an offer as `CoordinationService.inbox` does.
        A listing changes the index row only, never the task's status timestamp."""
        now = self.clock.now()
        for t in self.tasks.values():
            if t.state != "submitted":
                continue
            offered = offers.on_listing(t.offer_count, t.next_offer_at, now, BASE, MAX)
            if offered is not None:
                t.offer_count, t.next_offer_at = offered


class Env:
    def __init__(self) -> None:
        self.clock = FakeClock()
        self.store = FakeWakeStore()
        self.tasks = FakeTasks(self.clock)
        self.table = ListenerTable()
        config = SimpleNamespace(wake_budget_per_h=20, reoffer_after_s=BASE)
        self.wake = WakeService(config, self.clock, self.store, None, self.table, audit=None)  # type: ignore[arg-type]
        self.wake.bind(self.tasks)  # type: ignore[arg-type]

    async def round(self) -> bool:
        """A listener (re)arms and one wake decision is made. True if the listener was released."""
        entry = self.table.park(HANDLE, "claude-code@box", "key")
        await self.wake.try_wake(entry)
        released = entry.done
        self.table.remove(entry)
        return released

    async def woken_turn(self) -> None:
        """The woken turn's hook calls `/wake/pending`, which confirms the wake (spec 7.5)."""
        await self.wake.confirm(HANDLE)


def run(coro):
    return asyncio.run(coro)


# -- B11: a read is idempotent for offer_count -----------------------------------------------------------


def test_three_reads_of_one_task_leave_offer_count_at_one():
    clock = FakeClock()
    tasks = FakeTasks(clock)
    tasks.send("t1")
    seen = []
    for _ in range(3):
        tasks.inbox()
        seen.append(tasks.tasks["t1"].offer_count)
        clock.advance(5)
    assert seen == [1, 1, 1]


def test_a_read_after_the_window_is_the_next_offer_and_the_window_grows():
    clock = FakeClock()
    tasks = FakeTasks(clock)
    tasks.send("t1")
    tasks.inbox()
    first = tasks.tasks["t1"].next_offer_at
    assert first == T0 + timedelta(seconds=BASE)
    clock.advance(BASE - 1)
    tasks.inbox()
    assert tasks.tasks["t1"].offer_count == 1  # one second early: still a read
    clock.advance(1)
    tasks.inbox()
    t = tasks.tasks["t1"]
    assert t.offer_count == 2 and t.next_offer_at == clock.now() + timedelta(seconds=BASE * 3)


def test_offer_due_rule():
    assert offers.offer_due(0, T0 + timedelta(days=1), T0)  # never offered: the first listing is the offer
    assert offers.offer_due(2, None, T0)
    assert offers.offer_due(2, T0, T0)  # the boundary is due
    assert not offers.offer_due(2, T0 + timedelta(seconds=1), T0)
    assert offers.on_listing(2, T0 + timedelta(seconds=1), T0, BASE, MAX) is None


def test_reads_cannot_exhaust_the_cap_but_real_reoffers_do():
    """(d) The stale rule still stops wakes once real re-offers reach `reoffer_max`."""

    async def go():
        env = Env()
        env.tasks.send("t1")
        for _ in range(10):  # a burst of reads: one offer, not ten
            env.tasks.inbox()
        assert env.tasks.tasks["t1"].offer_count == 1
        assert not offers.wakes_stopped(env.tasks.tasks["t1"].offer_count, MAX)
        woke = []
        for _ in range(MAX - 1):  # four more real re-offers, each one window later
            env.clock.advance((env.tasks.tasks["t1"].next_offer_at - env.clock.now()).total_seconds())
            woke.append(await env.round())
            await env.woken_turn()
            env.tasks.inbox()
        assert woke == [True] * (MAX - 1)
        t = env.tasks.tasks["t1"]
        assert t.offer_count == MAX and offers.wakes_stopped(t.offer_count, MAX)
        env.clock.advance(t.next_offer_at.timestamp() - env.clock.now().timestamp() + 1)
        assert not await env.round()  # past the cap: no more wakes for the task
        return env

    env = run(go())
    assert len(env.store.rows) == MAX - 1


# -- B4: a re-armed listener is not released again inside the window -----------------------------------


def test_a_rearmed_listener_is_not_released_again_until_the_window_has_run_out():
    """(b) and (c): two rounds 20 s apart with a fake clock, then the round after the window."""

    async def go():
        env = Env()
        env.tasks.send("t1")
        first = await env.round()
        await env.woken_turn()  # the woken turn's hook confirms the wake; nobody has called a2a_inbox yet
        outcomes = [first]
        for _ in range(2):
            env.clock.advance(20)
            outcomes.append(await env.round())
        rows_inside = len(env.store.rows)
        env.clock.advance(BASE - 40)  # now = wake + BASE: the window has run out
        outcomes.append(await env.round())
        return outcomes, rows_inside, len(env.store.rows)

    outcomes, rows_inside, rows_after = run(go())
    assert outcomes == [True, False, False, True]
    assert rows_inside == 1 and rows_after == 2


def test_the_hold_hint_tells_the_parked_listener_when_to_look_again():
    async def go():
        env = Env()
        env.tasks.send("t1")
        await env.round()
        await env.woken_turn()
        env.clock.advance(20)
        entry = env.table.park(HANDLE, "claude-code@box", "key")
        return await env.wake.try_wake(entry)

    assert run(go()) == BASE - 20


def test_a_new_task_for_the_same_handle_still_wakes_at_once():
    """(e) A new task changes the pending set, so it is not held."""

    async def go():
        env = Env()
        env.tasks.send("t1")
        await env.round()
        await env.woken_turn()
        env.clock.advance(20)
        assert not await env.round()  # t1 alone: held
        env.tasks.send("t2")
        env.clock.advance(1)
        woke = await env.round()
        await env.woken_turn()
        env.clock.advance(20)
        again = await env.round()  # {t1, t2} was woken for and confirmed: held
        return woke, again, len(env.store.rows)

    assert run(go()) == (True, False, 2)


def test_a_set_that_shrinks_back_is_still_held_by_its_earlier_wake():
    async def go():
        env = Env()
        env.tasks.send("t1")
        await env.round()  # {t1}
        await env.woken_turn()
        env.clock.advance(10)
        env.tasks.send("t2")
        await env.round()  # {t1, t2}
        await env.woken_turn()
        env.clock.advance(10)
        del env.tasks.tasks["t2"]  # t2 was answered: the set is {t1} again, woken for 20 s ago
        return await env.round(), len(env.store.rows)

    assert run(go()) == (False, 2)


def test_an_unconfirmed_wake_is_redelivered_after_120_s():
    """The hold is for a wake the session showed up for; spec 7.5's 120 s redelivery stays."""

    async def go():
        env = Env()
        env.tasks.send("t1")
        await env.round()  # never confirmed
        env.clock.advance(60)
        inside = await env.round()  # in flight: no second 200
        env.clock.advance(CONFIRM_WINDOW.total_seconds())
        after = await env.round()  # counts as lost: the next listener is woken at once
        return inside, after

    assert run(go()) == (False, True)


def test_a_confirmed_wake_ends_the_anti_loop_streak_and_three_unconfirmed_ones_stop_it():
    """(f) Confirmation (`a2a_inbox`, `a2a_wait`, `a2a_hello`, `/wake/pending`) ends the streak."""

    async def unconfirmed(n: int, confirm_last: bool) -> tuple[Env, bool]:
        env = Env()
        env.tasks.send("t1")
        for i in range(n):
            assert await env.round()
            if confirm_last and i == n - 1:
                await env.woken_turn()
            else:
                env.clock.advance(CONFIRM_WINDOW.total_seconds() + 1)
        return env, await env.round()

    env, fourth = run(unconfirmed(ANTI_LOOP_STREAK, confirm_last=False))
    assert fourth is False  # three unconfirmed wakes for the same set: stopped
    assert anti_loop_blocked(env.store._newest(), env.store.rows[0].set_hash, env.clock.now())

    env, after_confirm = run(unconfirmed(ANTI_LOOP_STREAK, confirm_last=True))
    assert not anti_loop_blocked(env.store._newest(), env.store.rows[0].set_hash, env.clock.now())
    assert after_confirm is False  # held by the window now, not by the anti-loop stop

    async def after_window():
        e, _ = await unconfirmed(ANTI_LOOP_STREAK, confirm_last=True)
        e.clock.advance(BASE)
        return await e.round()

    assert run(after_window()) is True


# -- the hold must not delay a task that came back ----------------------------------------------------------


def test_a_question_answered_after_a_confirmed_wake_wakes_at_once():
    """Scenario A: the same task id comes back (INPUT_REQUIRED, then answered), so the set hash is
    the same as the wake 60 s ago; the set changed after that wake, so nothing is held."""

    async def go():
        env = Env()
        env.tasks.send("t1")
        first = await env.round()
        await env.woken_turn()
        env.clock.advance(5)
        env.tasks.inbox()  # the woken turn lists the task ...
        env.tasks.ask("t1")  # ... and asks the originator a question
        env.clock.advance(55)  # t = 60: the originator answers
        env.tasks.answer("t1")
        env.clock.advance(1)
        answered = await env.round()
        await env.woken_turn()
        env.clock.advance(20)
        again = await env.round()  # nothing changed since this wake: B4's hold applies
        return first, answered, again, len(env.store.rows)

    assert run(go()) == (True, True, False, 2)


def test_a_second_follow_up_after_a_confirmed_wake_wakes_at_once():
    """Scenario B: a WORKING task, the first unread follow-up woke the session and was confirmed,
    the agent handled it, and a second follow-up two minutes later is on the same task id."""

    async def go():
        env = Env()
        env.tasks.send("t1")
        env.tasks.accept("t1")
        env.clock.advance(1)
        env.tasks.follow_up("t1")
        first = await env.round()
        await env.woken_turn()
        env.clock.advance(20)
        held = await env.round()  # the same unread follow-up, nothing changed: B4's hold applies
        env.clock.advance(20)
        env.tasks.read_followups("t1")
        env.clock.advance(80)  # t = 120
        env.tasks.follow_up("t1")
        second = await env.round()
        return first, held, second, len(env.store.rows)

    assert run(go()) == (True, False, True, 2)


def test_changed_at_is_what_separates_a_task_that_came_back_from_one_waiting_to_be_listed():
    hold = timedelta(seconds=BASE)
    now = T0 + timedelta(seconds=60)
    rows = [row(T0, "k", True)]
    assert reoffer_hold_remaining(rows, "k", now, hold, changed_at=T0) == timedelta(seconds=BASE - 60)  # no change
    assert reoffer_hold_remaining(rows, "k", now, hold, changed_at=T0 + timedelta(seconds=30)) is None  # came back
    assert reoffer_hold_remaining(rows, "k", now, hold, changed_at=None) == timedelta(seconds=BASE - 60)  # unknown
    newer_other = [row(T0 + timedelta(seconds=40), "other", True), *rows]
    assert reoffer_hold_remaining(newer_other, "k", now, hold, changed_at=T0 + timedelta(seconds=30)) is None


# -- the rule itself --------------------------------------------------------------------------------------


def row(at: datetime, key: str, confirmed: bool) -> WakeRow:
    return WakeRow(1, at, 1, at + timedelta(seconds=2) if confirmed else None, key)


def test_reoffer_hold_remaining():
    hold = timedelta(seconds=BASE)
    now = T0 + timedelta(seconds=20)
    assert reoffer_hold_remaining([row(T0, "k", True)], "k", now, hold) == timedelta(seconds=BASE - 20)
    assert reoffer_hold_remaining([row(T0, "k", False)], "k", now, hold) is None  # not delivered
    assert reoffer_hold_remaining([row(T0, "other", True)], "k", now, hold) is None  # another set
    assert reoffer_hold_remaining([row(T0, "k", True)], "k", T0 + hold, hold) is None  # window over
    assert reoffer_hold_remaining([], "k", now, hold) is None
    older_first = [row(T0 + timedelta(seconds=10), "other", True), row(T0, "k", True)]
    assert reoffer_hold_remaining(older_first, "k", now, hold) == timedelta(seconds=BASE - 20)


def test_the_hold_never_looks_further_back_than_the_rows_the_budget_reads():
    assert BUDGET_WINDOW >= timedelta(seconds=BASE)
