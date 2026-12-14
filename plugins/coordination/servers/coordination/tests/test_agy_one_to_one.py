"""WS1 mandatory verification: one-conversation-one-handle mapping for `antigravity@` cards."""

from __future__ import annotations

import pytest
from conftest import run
from coordination.identity.errors import HandleCollision
from mcp_helpers import CARD_AGY, agy_meta, make_env


@pytest.fixture
def env(pg_db):
    return make_env(pg_db)


def test_distinct_agy_conversations_on_shared_mcp_session_get_distinct_handles(env):
    c = env.client()
    c.initialize(env.keys.agy)
    shared_sid = c.session_id

    r1 = c.call(env.keys.agy, "a2a_hello", {"name": "ignored"}, meta=agy_meta("conv-1111-aaaa"))
    assert not r1.is_error
    r2 = c.call(env.keys.agy, "a2a_hello", {"name": "ignored"}, meta=agy_meta("conv-2222-bbbb"))
    assert not r2.is_error

    assert c.session_id == shared_sid
    assert r1.data["handle"] != r2.data["handle"]
    assert len(env.session_rows()) == 2


def test_identical_name_hints_with_distinct_agy_conversations_never_share_a_handle(env):
    c = env.client()
    conv1 = "11111111-aaaa-4222-8333-444455556666"
    conv2 = "22222222-bbbb-4222-8333-444455556666"

    reg1 = c.http.post(
        "/sessions",
        json={"card": CARD_AGY, "harness_session_id": conv1, "name_hint": "same-name"},
        headers={"Authorization": f"Bearer {env.keys.agy}"},
    )
    reg2 = c.http.post(
        "/sessions",
        json={"card": CARD_AGY, "harness_session_id": conv2, "name_hint": "same-name"},
        headers={"Authorization": f"Bearer {env.keys.agy}"},
    )
    assert reg1.status_code == 201 and reg2.status_code == 201
    h1, h2 = reg1.json()["handle"], reg2.json()["handle"]
    assert h1 == f"{CARD_AGY}/same-name~11111111"
    assert h2 == f"{CARD_AGY}/same-name~22222222"
    assert h1 != h2


def test_colliding_sid8_prefix_raises_handle_collision_never_reuses_handle(env):
    c = env.client()
    conv1 = "deadbeef-1111-4222-8333-444455556666"
    conv2 = "deadbeef-9999-4222-8333-444455556666"

    app = env.app()
    identity = app.state.identity
    s1 = run(identity.resolve_conversation(CARD_AGY, env.keys.ids["agy"], conv1))
    assert s1.handle == f"{CARD_AGY}/deadbeef~deadbeef"

    # Second distinct conversation with identical sid8 (outside root grouping) fails closed with HandleCollision (409)
    with pytest.raises(HandleCollision) as exc:
        run(identity.resolve_conversation(CARD_AGY, env.keys.ids["agy"], conv2))
    assert exc.value.status == 409 and exc.value.code == "handle_collision"

    r_http = c.http.post(
        "/sessions",
        json={"card": CARD_AGY, "harness_session_id": conv2},
        headers={"Authorization": f"Bearer {env.keys.agy}"},
    )
    assert r_http.status_code == 409 and r_http.json()["code"] == "handle_collision"


def test_agy_hello_with_handle_argument_ignores_handle_and_never_hijacks(env):
    c = env.client()
    c.initialize(env.keys.agy)
    conv1 = "aaaa1111-0000-4000-8000-000000000001"
    conv2 = "bbbb2222-0000-4000-8000-000000000002"

    r1 = c.call(env.keys.agy, "a2a_hello", {"name": "first"}, meta=agy_meta(conv1))
    assert not r1.is_error
    h1 = r1.data["handle"]

    # conv2 passes handle=h1 in a2a_hello: agy ignores args["handle"] and resolves conv2's own handle
    r2 = c.call(env.keys.agy, "a2a_hello", {"handle": h1}, meta=agy_meta(conv2))
    assert not r2.is_error
    h2 = r2.data["handle"]
    assert h2 != h1

    # conv1 still owns h1 on subsequent calls
    r1_again = c.call(env.keys.agy, "a2a_peers", {}, meta=agy_meta(conv1))
    assert not r1_again.is_error and r1_again.data["self"]["handle"] == h1
