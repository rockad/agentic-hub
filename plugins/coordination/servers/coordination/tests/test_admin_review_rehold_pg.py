"""M1 review minors 3 and 7 against a real stored task (real Postgres): what `review` reports after the
service re-held a released task. The database-free cases are in `test_admin_review_rehold.py`."""

from __future__ import annotations

from release_helpers import release_for_test

from conftest import run
from coordination.admin.review import ReviewAdmin
from service_helpers import CARD_A, H_A1, msg, remote, service_env, to_meta


def with_task(message, task_id: str):
    message.task_id = task_id
    return message


def texts(frame: dict) -> list[str]:
    return [p["text"] for t in frame["tasks"] for m in t["messages"] for p in m["parts"]]


def test_review_after_a_re_hold_reports_when_the_hold_began_and_show_all_gives_the_full_history(config):
    """Minors 3 and 7 against a real stored task: `held_at` is the re-hold time (the stored status stamp the
    follow-up wrote), `received_at` stays the first message, and `show --all` has both messages."""

    async def go():
        async with service_env(config) as env:
            await env.add_session(H_A1)
            peer = remote("p", (CARD_A,))
            review = ReviewAdmin(env.service, env.store)
            first = await env.service.send_message(peer, CARD_A, msg("first body"), metadata=to_meta(H_A1))
            first_held = (await review.list_held())["held"][0]
            await release_for_test(env.service, first.id, "aleksandr")
            env.clock.advance(hours=3)
            at = env.clock.now()
            await env.service.send_message(peer, CARD_A, with_task(msg("second body"), first.id))
            return first_held, (await review.list_held())["held"][0], await review.show({"task_id": first.id, "all": True}), at

    first_held, reheld, shown_all, at = run(go())
    assert first_held["already_released"] == 0 and first_held["new_messages"] == 1
    assert reheld["already_released"] == 1 and reheld["new_messages"] == 1
    assert reheld["held_at"] == at.isoformat() and reheld["received_at"] == first_held["received_at"]
    assert reheld["held_at"] != first_held["held_at"]
    assert texts(shown_all["frame"]) == ["first body", "second body"] and shown_all["all"] is True
