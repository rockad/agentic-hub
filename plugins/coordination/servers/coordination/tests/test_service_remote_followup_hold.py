"""M1 (2026-11-29 review, spec 6.4): a remote peer's follow-up puts a released task back on hold, and
`review show` then shows only the messages added since the last release. Service level, real Postgres.
The route-level proof is `tests/security/test_remote_followup_after_release_is_held.py`."""

from __future__ import annotations

import asyncio
from datetime import timedelta

import pytest
import sqlalchemy as sa
from a2a.types import a2a_pb2 as pb
from conftest import run
from release_helpers import release_for_test
from service_helpers import (
    CARD_A,
    CARD_B,
    CARD_C,
    H_A1,
    H_B1,
    local,
    msg,
    remote,
    service_env,
    to_meta,
)
from tdefaults import D

from coordination.admin.review import ReviewAdmin
from coordination.service.errors import (
    CardNotAllowed,
    QuotaExceeded,
    TaskNotFound,
    UnsupportedOperation,
)
from coordination.store.tables import cards

S = pb.TaskState


def _with_task(message: pb.Message, task_id: str) -> pb.Message:
    message.task_id = task_id
    return message


def texts(frame: dict) -> list[str]:
    return [p["text"] for t in frame["tasks"] for m in t["messages"] for p in m["parts"]]


def test_a_remote_followup_after_release_re_holds_and_review_shows_only_the_new_message(config):
    async def go():
        async with service_env(config) as env:
            await env.add_session(H_A1)
            peer, me = remote("p", (CARD_A,)), local(CARD_A, H_A1)
            review = ReviewAdmin(env.service, env.store)
            first = await env.service.send_message(peer, CARD_A, msg("first body"), metadata=to_meta(H_A1))
            shown_first = await review.show({"task_id": first.id})
            await release_for_test(env.service, first.id, "aleksandr")
            await env.service.respond(me, first.id, "working")
            env.clock.advance(hours=1)  # the re-hold must restart the clock, not keep the old expiry
            followed_at, notified_before = env.clock.now(), len(env.notifier.calls)
            held = await env.service.send_message(peer, CARD_A, _with_task(msg("second body", message_id="m-second"), first.id))
            notified_after = len(env.notifier.calls)
            repeat = await env.service.send_message(peer, CARD_A, _with_task(msg("second body", message_id="m-second"), first.id))
            index = await env.store.get_index(first.id)
            shown = await review.show({"task_id": first.id})
            listed = await review.list_held()
            inbox, pending, wake = await env.service.inbox(me), await env.service.pending_count(H_A1), await env.service.has_wake_pending(H_A1)
            with pytest.raises(UnsupportedOperation):  # held again: nothing more grows while it is held
                await env.service.send_message(peer, CARD_A, _with_task(msg("third"), first.id))
            await release_for_test(env.service, first.id, "aleksandr")
            after = await env.service.get_task(me, first.id)
            return (shown_first, held, repeat, index, shown, listed, inbox, pending, wake, after,
                    await env.transitions_of(first.id), await env.audit_rows("hold_entered"), env.notifier.calls,
                    followed_at, notified_before, notified_after, env.settings.quarantine_ttl_h)  # fmt: skip

    (shown_first, held, repeat, index, shown, listed, inbox, pending, wake, after, rows, entered, notified,
     followed_at, notified_before, notified_after, ttl_h) = run(go())
    assert shown_first["already_released"] == 0 and texts(shown_first["frame"]) == ["first body"]
    # held again: reported as INPUT_REQUIRED with the constant hold text, the task has both messages
    assert held.status.state == S.TASK_STATE_INPUT_REQUIRED and len(held.history) == 2
    assert held.status.message.parts[0].text == "Held for human review by the recipient. No action needed."
    assert len(repeat.history) == 2  # a retry of the same message id is idempotent, not an error
    assert index.hold == "quarantine" and index.next_offer_at is None and index.offer_count == 0
    assert index.expires_at == followed_at + timedelta(hours=ttl_h)  # the TTL restarted at the follow-up
    # review show and list: only what was added since the release
    assert shown["already_released"] == 1 and texts(shown["frame"]) == ["second body"]
    assert shown["size_bytes"] == len("second body") and listed["held"][0]["size_bytes"] == len("second body")
    # the recipient side: counted as held, not listed, not pending, not woken
    assert inbox.items == [] and inbox.held_for_review == 1 and pending == 0 and wake is False
    # a second release offers it again, once
    assert after.status.state == S.TASK_STATE_SUBMITTED and len(after.history) == 2
    assert [(f, t) for f, t, _ in rows][-2:] == [("TASK_STATE_WORKING", "QUARANTINED"), ("QUARANTINED", "TASK_STATE_SUBMITTED")]
    assert [r.actor for r in entered] == ["r1234abcd", "r1234abcd"]
    assert notified_after == notified_before  # the re-hold (and the repeat of it) notified nobody
    assert notified == [H_A1, H_A1]  # only the two releases notified


def test_the_per_peer_held_quota_also_bounds_re_holds(config):
    async def go():
        async with service_env(config) as env:
            await env.add_session(H_A1)
            peer, me = remote("p", (CARD_A,)), local(CARD_A, H_A1)
            ids = []
            for i in range(D.held_per_peer_max):
                env.clock.advance(seconds=61)  # stay under the 10 per minute SendMessage rate
                ids.append((await env.service.send_message(peer, CARD_A, msg(f"t{i}"), metadata=to_meta(H_A1))).id)
            await release_for_test(env.service, ids[0], "aleksandr")  # one slot free, then taken again
            env.clock.advance(seconds=61)
            await env.service.send_message(peer, CARD_A, msg("one more"), metadata=to_meta(H_A1))
            env.clock.advance(seconds=61)
            with pytest.raises(QuotaExceeded, match="held-task quota"):  # the re-hold of the released task needs a slot too
                await env.service.send_message(peer, CARD_A, _with_task(msg("follow-up"), ids[0]))
            return await env.service.get_task(me, ids[0])

    still = run(go())
    assert still.status.state == S.TASK_STATE_SUBMITTED and len(still.history) == 1  # nothing was appended


def test_a_local_followup_is_never_held(config):
    async def go():
        async with service_env(config) as env:
            await env.add_session(H_A1)
            sender, me = local(CARD_B, H_B1), local(CARD_A, H_A1)
            task = await env.service.send_message(sender, CARD_A, msg("first"), metadata=to_meta(H_A1))
            await env.service.respond(me, task.id, "working")
            after = await env.service.send_message(sender, CARD_A, _with_task(msg("more"), task.id))
            return after, await env.store.get_index(task.id), await env.service.pending_count(H_A1), await env.audit_rows("hold_entered")

    after, index, pending, entered = run(go())
    assert after.status.state == S.TASK_STATE_WORKING and index.hold is None
    assert pending == 1 and entered == []


@pytest.mark.parametrize("answered", [False, True], ids=["released_but_unanswered_SUBMITTED", "answered_WORKING"])
def test_the_re_hold_restarts_the_hold_ttl_in_both_released_states(config, answered):
    """Minor 5 of the M1 review: `expires_at` is exactly follow-up time + the hold TTL, not just "set"."""

    async def go():
        async with service_env(config) as env:
            await env.add_session(H_A1)
            peer, me = remote("p", (CARD_A,)), local(CARD_A, H_A1)
            first = await env.service.send_message(peer, CARD_A, msg("first"), metadata=to_meta(H_A1))
            await release_for_test(env.service, first.id, "aleksandr")
            if answered:
                await env.service.respond(me, first.id, "working")
            env.clock.advance(hours=5)  # long enough that a kept old expiry (release + submitted TTL) differs
            at = env.clock.now()
            held = await env.service.send_message(peer, CARD_A, _with_task(msg("more"), first.id))
            return held, at, await env.store.get_index(first.id), env.settings.quarantine_ttl_h

    held, at, index, ttl_h = run(go())
    assert held.status.state == S.TASK_STATE_INPUT_REQUIRED and index.hold == "quarantine"
    assert index.expires_at == at + timedelta(hours=ttl_h)


async def _peer_at_the_cap_with_released_tasks(env, peer, released: int, principal: str = "peer:p"):
    """The peer holds D.held_per_peer_max - 1 tasks, and `released` other tasks are released (SUBMITTED)."""
    ids = []
    for i in range(released):
        env.clock.advance(seconds=61)  # stay under the 10 per minute SendMessage rate
        ids.append((await env.service.send_message(peer, CARD_A, msg(f"r{i}"), metadata=to_meta(H_A1))).id)
    for task_id in ids:
        await release_for_test(env.service, task_id, "aleksandr")
    for i in range(D.held_per_peer_max - 1):
        env.clock.advance(seconds=61)
        await env.service.send_message(peer, CARD_A, msg(f"h{i}"), metadata=to_meta(H_A1))
    assert await real_count(env, principal) == D.held_per_peer_max - 1
    return ids


def test_concurrent_re_holds_cannot_push_a_peer_over_the_held_quota(config):
    """Minor 4: the quota is checked inside the write, under a per-peer lock. With one slot free, five
    simultaneous follow-ups to five released tasks win exactly one slot between them."""

    async def go():
        async with service_env(config) as env:
            await env.add_session(H_A1)
            peer = remote("p", (CARD_A,))
            ids = await _peer_at_the_cap_with_released_tasks(env, peer, 5)
            env.clock.advance(seconds=61)
            results = await asyncio.gather(
                *(env.service.send_message(peer, CARD_A, _with_task(msg(f"f{i}"), t)) for i, t in enumerate(ids)),
                return_exceptions=True,
            )
            return results, await env.store.count_held("peer:p")

    results, held = run(go())
    assert held == D.held_per_peer_max
    assert sum(isinstance(r, pb.Task) for r in results) == 1
    assert sum(isinstance(r, QuotaExceeded) for r in results) == 4, results


def test_the_atomic_check_alone_refuses_a_re_hold_over_the_quota(config):
    """Deterministic version of the race: the early-exit count is blinded (it said "room" before another
    writer took the slot), the write still refuses and appends nothing."""

    async def go():
        async with service_env(config) as env:
            await env.add_session(H_A1)
            me, peer = local(CARD_A, H_A1), remote("p", (CARD_A,))
            ids = await _peer_at_the_cap_with_released_tasks(env, peer, 2)
            env.clock.advance(seconds=61)
            await env.service.send_message(peer, CARD_A, _with_task(msg("takes the last slot"), ids[0]))
            assert await env.store.count_held("peer:p") == D.held_per_peer_max
            real = env.store.count_held

            async def blind(principal):  # the stale early read of a lost race
                return 0

            env.store.count_held = blind
            env.clock.advance(seconds=61)
            try:
                with pytest.raises(QuotaExceeded, match="held-task quota"):
                    await env.service.send_message(peer, CARD_A, _with_task(msg("over"), ids[1]))
                env.clock.advance(seconds=61)
                with pytest.raises(QuotaExceeded, match="held-task quota"):  # a new held task: same inside check
                    await env.service.send_message(peer, CARD_A, msg("new"), metadata=to_meta(H_A1))
            finally:
                env.store.count_held = real
            return await env.service.get_task(me, ids[1]), await real("peer:p"), await env.audit_rows("hold_entered")

    still, held, entered = run(go())
    assert still.status.state == S.TASK_STATE_SUBMITTED and len(still.history) == 1  # nothing appended
    assert held == D.held_per_peer_max
    assert len(entered) == 2 + (D.held_per_peer_max - 1) + 1  # two first holds, 19 more, one re-hold: the refused writes left no row


def test_a_peer_whose_card_grant_was_removed_cannot_follow_up_its_old_task(config):
    """Beside the M1 minors: `_follow_up` checks the task's card against `cards_allowed` like a new task does,
    with the same constant refusal, and appends and holds nothing."""

    async def go():
        async with service_env(config) as env:
            await env.add_session(H_A1)
            me = local(CARD_A, H_A1)
            first = await env.service.send_message(remote("p", (CARD_A,)), CARD_A, msg("first"), metadata=to_meta(H_A1))
            await release_for_test(env.service, first.id, "aleksandr")
            revoked = remote("p", (CARD_B,))  # same peer, the grant for CARD_A is gone
            with pytest.raises(CardNotAllowed, match="card not allowed"):
                await env.service.send_message(revoked, CARD_A, _with_task(msg("more"), first.id))
            with pytest.raises(CardNotAllowed, match="card not allowed"):  # whatever tenant the request names
                await env.service.send_message(revoked, CARD_B, _with_task(msg("more"), first.id))
            return await env.service.get_task(me, first.id), await env.store.get_index(first.id), await env.audit_rows("hold_entered")

    after, index, entered = run(go())
    assert after.status.state == S.TASK_STATE_SUBMITTED and len(after.history) == 1
    assert index.hold is None and len(entered) == 1  # only the first hold


# -- the atomic quota under real concurrency (review of PR #143: minors 1, 2 and 4) ----------------------------


async def real_count(env, principal: str) -> int:
    """`count_held` as the class has it, whatever a test did to the instance."""
    return await type(env.store).count_held(env.store, principal)


async def _blind_early_count(env):
    """The early exit in `send_message` reads the count before any of the racing writers commit, so in a real race
    every request passes it. Blinding it makes that certain; only the check inside the write is left."""

    async def stale(_principal):
        return 0

    env.store.count_held = stale


async def _race_round(env, n: int) -> None:
    """One free slot, then 5 follow-ups to released tasks and 4 brand-new sends of one peer at once: exactly one wins."""
    peer = remote(f"race{n}", (CARD_A,), key_id=f"r{n}234abcd")
    ids = await _peer_at_the_cap_with_released_tasks(env, peer, 5, principal=f"peer:race{n}")
    env.clock.advance(seconds=61)
    requests = [env.service.send_message(peer, CARD_A, _with_task(msg(f"f{i}"), t)) for i, t in enumerate(ids)]
    requests += [env.service.send_message(peer, CARD_A, msg(f"new{i}"), metadata=to_meta(H_A1)) for i in range(4)]
    results = await asyncio.gather(*requests, return_exceptions=True)
    winners = [r for r in results if isinstance(r, pb.Task)]
    refused = [r for r in results if isinstance(r, QuotaExceeded)]
    assert len(winners) == 1 and len(refused) == 8, (n, results)
    assert await real_count(env, f"peer:race{n}") == D.held_per_peer_max
    # two first holds per released task are not counted twice: 5 + 19 first holds, plus the one re-hold or new hold
    entered = [r for r in await env.audit_rows("hold_entered") if r.actor == f"r{n}234abcd"]
    assert len(entered) == 5 + (D.held_per_peer_max - 1) + 1, (n, len(entered))


def test_a_mixed_race_for_the_last_slot_has_exactly_one_winner_in_every_round(config):
    """The lock-removal mutant must fail this one: without the advisory lock every writer counts 19 and passes."""

    async def go():
        async with service_env(config) as env:
            await env.add_session(H_A1)
            await _blind_early_count(env)
            for n in range(3):
                await _race_round(env, n)

    run(go())


def test_the_race_still_has_one_winner_when_the_database_defaults_to_repeatable_read(config, pg_server):
    """Review of PR #143, minor 2: under REPEATABLE READ the snapshot is taken by the lock statement itself, so a
    waiting writer counts a stale number. The held-cap transactions pin READ COMMITTED, whatever the default is."""
    database = config.db_url.rsplit("/", 1)[1]
    pg_server.psql("postgres", f"ALTER DATABASE \"{database}\" SET default_transaction_isolation = 'repeatable read'")

    async def go():
        async with service_env(config) as env:  # a new engine: its connections get the new default
            async with env.engine.connect() as conn:
                level = (await conn.execute(sa.text("SHOW transaction_isolation"))).scalar_one()
            assert level == "repeatable read", level  # the setup did what it says
            await env.add_session(H_A1)
            await _blind_early_count(env)
            for n in range(3):
                await _race_round(env, n)

    run(go())


@pytest.mark.parametrize("blind", [False, True], ids=["early_check_live", "early_check_blind_write_check_only"])
def test_the_same_new_message_sent_several_times_at_once_at_the_last_slot_returns_one_task(config, blind):
    """Review of PR #143, minor 1: a retry of a NEW task at the last free slot is the task, not a 429. The cap check
    runs before the insert can meet the primary key, so the refusal branch looks the task up first."""

    async def go():
        async with service_env(config) as env:
            await env.add_session(H_A1)
            peer = remote("p", (CARD_A,))
            for i in range(D.held_per_peer_max - 1):
                env.clock.advance(seconds=61)
                await env.service.send_message(peer, CARD_A, msg(f"h{i}"), metadata=to_meta(H_A1))
            if blind:  # every request reaches the write, so the refusal branch of the insert is the one under test
                await _blind_early_count(env)
            env.clock.advance(seconds=61)
            same = msg("the last slot", message_id="m-last")
            results = await asyncio.gather(*(env.service.send_message(peer, CARD_A, same, metadata=to_meta(H_A1)) for _ in range(3)), return_exceptions=True)
            after = await env.service.send_message(peer, CARD_A, same, metadata=to_meta(H_A1))  # and once more, later
            return results, after, await real_count(env, "peer:p"), len(await env.audit_rows("hold_entered"))

    results, after, held, entered = run(go())
    assert all(isinstance(r, pb.Task) for r in results), results  # no 429 for a repeat
    assert len({t.id for t in results} | {after.id}) == 1
    assert held == D.held_per_peer_max and entered == D.held_per_peer_max  # one slot taken, one hold row for it


def test_a_different_new_message_at_a_full_quota_is_still_refused(config):
    async def go():
        async with service_env(config) as env:
            await env.add_session(H_A1)
            peer = remote("p", (CARD_A,))
            for i in range(D.held_per_peer_max):
                env.clock.advance(seconds=61)
                await env.service.send_message(peer, CARD_A, msg(f"h{i}"), metadata=to_meta(H_A1))
            await _blind_early_count(env)  # reach the write
            env.clock.advance(seconds=61)
            with pytest.raises(QuotaExceeded, match="held-task quota"):
                await env.service.send_message(peer, CARD_A, msg("one too many", message_id="m-over"), metadata=to_meta(H_A1))

    run(go())


def test_a_peer_whose_card_grant_was_removed_cannot_get_list_repeat_or_cancel_its_old_task(config):
    """2026-12-01 revoked card-grant policy: once `cards_allowed` drops `CARD_A`, `get_task`,
    `cancel_task`, `send_message` follow-ups (and idempotent repeats of either) all raise
    `CardNotAllowed`, `list_tasks` hides the task, and unknown/other-principal ids still raise
    `TaskNotFound`."""

    async def go():
        async with service_env(config) as env:
            await env.add_session(H_A1)
            await env.add_session(H_B1)
            me_a, me_b = local(CARD_A, H_A1), local(CARD_B, H_B1)
            both = remote("p", (CARD_A, CARD_B))
            first_msg = msg("first-a", message_id="m-first-a", context_id="ctx-grant-a")
            t_open = await env.service.send_message(both, CARD_A, first_msg, metadata=to_meta(H_A1))
            await release_for_test(env.service, t_open.id, "aleksandr")
            await env.service.respond(me_a, t_open.id, "working", text="secret-working-reply")

            t_done = await env.service.send_message(both, CARD_A, msg("second-a", message_id="m-done-a"), metadata=to_meta(H_A1))
            await release_for_test(env.service, t_done.id, "aleksandr")
            await env.service.respond(me_a, t_done.id, "completed", text="secret-completed-reply")

            t_allowed = await env.service.send_message(both, CARD_B, msg("keep-b", message_id="m-b"), metadata=to_meta(H_B1))
            # A handle-miss stub (`to_card=None`) stays readable while the peer still has other grants.
            t_rej = await env.service.send_message(
                both, CARD_B, msg("miss", message_id="m-miss"), metadata=to_meta("antigravity@box/nope~00000000")
            )
            # Unrelated task of another sender.
            other_task = await env.service.send_message(me_b, CARD_A, msg("other"), metadata=to_meta(H_A1))

            revoked = remote("p", (CARD_B,))  # CARD_A grant removed; CARD_B remains allowed
            for target in (t_open.id, t_done.id):
                with pytest.raises(CardNotAllowed, match="card not allowed"):
                    await env.service.get_task(revoked, target)
                with pytest.raises(CardNotAllowed, match="card not allowed"):
                    await env.service.cancel_task(revoked, target)

            # Initial message_id repeat and follow-up message_id repeat both refuse.
            with pytest.raises(CardNotAllowed, match="card not allowed"):
                await env.service.send_message(revoked, CARD_A, first_msg, metadata=to_meta(H_A1))
            with pytest.raises(CardNotAllowed, match="card not allowed"):
                await env.service.send_message(revoked, CARD_B, _with_task(msg("dup", message_id="m-first-a"), t_open.id))
            with pytest.raises(CardNotAllowed, match="card not allowed"):
                await env.service.send_message(revoked, CARD_B, _with_task(msg("done-fu", message_id="m-done-fu"), t_done.id))

            # Follow-up carrying a revoked or undefined tenant is refused before touching allowed or unknown tasks.
            for bad_tenant in (CARD_A, "nobody@nowhere"):
                for tid in (t_allowed.id, "00000000-0000-0000-0000-000000000000"):
                    with pytest.raises(CardNotAllowed, match="card not allowed"):
                        await env.service.send_message(revoked, bad_tenant, _with_task(msg("bad-tenant"), tid))

            # Unknown or another principal's task still returns TaskNotFound (no oracle).
            for missing_id in ("00000000-0000-0000-0000-000000000000", other_task.id):
                with pytest.raises(TaskNotFound):
                    await env.service.get_task(revoked, missing_id)
                with pytest.raises(TaskNotFound):
                    await env.service.cancel_task(revoked, missing_id)

            listed = await env.service.list_tasks(revoked, pb.ListTasksRequest())
            # Empty cards_allowed hides every card-addressed task (only to_card=None handle-miss stub remains).
            listed_empty = await env.service.list_tasks(remote("p", ()), pb.ListTasksRequest())

            # A card deleted from the registry while still listed in cards_allowed is refused and hidden too.
            with_c = remote("p", (CARD_B, CARD_C))
            c_msg = msg("to-c", message_id="m-to-c")
            t_c = await env.service.send_message(with_c, CARD_C, c_msg)
            async with env.engine.begin() as conn:
                await conn.execute(sa.delete(cards).where(cards.c.card_id == CARD_C))
            with pytest.raises(CardNotAllowed, match="card not allowed"):
                await env.service.get_task(with_c, t_c.id)
            with pytest.raises(CardNotAllowed, match="card not allowed"):
                await env.service.cancel_task(with_c, t_c.id)
            with pytest.raises(CardNotAllowed, match="card not allowed"):
                await env.service.send_message(with_c, CARD_C, c_msg)
            with pytest.raises(CardNotAllowed, match="card not allowed"):
                await env.service.send_message(with_c, CARD_B, _with_task(msg("c-fu"), t_c.id))
            listed_removed_card = await env.service.list_tasks(with_c, pb.ListTasksRequest())

            # Local recipient and handle-miss stub still read normally; revoked tasks were never canceled.
            local_open = await env.service.get_task(me_a, t_open.id)
            local_done = await env.service.get_task(me_a, t_done.id)
            allowed_view = await env.service.get_task(revoked, t_allowed.id)
            rej_view = await env.service.get_task(revoked, t_rej.id)
            return listed, listed_empty, listed_removed_card, t_allowed.id, t_rej.id, local_open, local_done, allowed_view, rej_view

    listed, listed_empty, listed_removed_card, allowed_id, rej_id, local_open, local_done, allowed_view, rej_view = run(go())
    assert {t.id for t in listed.tasks} == {allowed_id, rej_id}
    assert listed.total_size == 2
    assert {t.id for t in listed_empty.tasks} == {rej_id} and listed_empty.total_size == 1
    assert {t.id for t in listed_removed_card.tasks} == {allowed_id, rej_id} and listed_removed_card.total_size == 2
    assert len(allowed_view.history) == 1
    assert local_open.status.state == S.TASK_STATE_WORKING
    assert local_done.status.state == S.TASK_STATE_COMPLETED
    assert rej_view.status.state == S.TASK_STATE_REJECTED
