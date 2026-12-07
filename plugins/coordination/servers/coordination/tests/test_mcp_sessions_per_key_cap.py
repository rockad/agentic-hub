"""S-b of the 2026-11-29 whole-surface review: the `McpSessions` map is bounded globally (4096, least
recently used out), so one local key sending 4096 `initialize` calls evicted every other key's binding.
Recovery is transparent (404, re-initialise, "Not bound"), but two cards could be made to churn.

Now each key holds at most `server.max_mcp_sessions_per_key` sessions; when a key goes over, ITS OWN least
recently used session is dropped, never another key's. The global bound stays as the backstop.
"""

from __future__ import annotations

from auth_helpers import FixedClock
from tdefaults import D

from coordination.config import Config
from coordination.mcp import build_endpoint
from coordination.mcp.sessions import McpSessions

CARD = "claude-code@box"


def test_the_default_cap_is_below_the_global_bound():
    assert 1 <= D.max_mcp_sessions_per_key < D.max_mcp_sessions


def test_one_key_flooding_evicts_only_its_own_oldest_sessions_never_another_keys():
    clock = FixedClock()
    sessions = McpSessions(clock, idle_ttl_s=3600, max_sessions=50, max_per_key=4)
    for i in range(3):
        sessions.create(f"victim{i}", "kvictim", "antigravity@box")
    # the flood: ten times the cap and then some, more than the global bound would have held alone
    for i in range(200):
        clock.advance(seconds=0.1)
        sessions.create(f"flood{i}", "kflood", CARD)
    assert [sessions.get(f"victim{i}") is not None for i in range(3)] == [True, True, True]
    alive = [i for i in range(200) if sessions.get(f"flood{i}") is not None]
    assert alive == [196, 197, 198, 199]  # the newest four of the flooding key
    assert len(sessions) == 3 + 4


def test_a_use_refreshes_a_session_so_the_least_recently_used_of_the_key_goes_first():
    clock = FixedClock()
    sessions = McpSessions(clock, idle_ttl_s=3600, max_sessions=50, max_per_key=3)
    for name in ("a", "b", "c"):
        clock.advance(seconds=1)
        sessions.create(name, "k1", CARD)
    assert sessions.get("a") is not None  # a is now the newest
    sessions.create("d", "k1", CARD)
    assert sessions.get("b") is None  # b was the oldest by use
    assert all(sessions.get(n) is not None for n in ("a", "c", "d"))


def test_the_cap_counts_per_key_not_per_card_and_other_keys_are_unaffected_at_the_bound():
    clock = FixedClock()
    sessions = McpSessions(clock, idle_ttl_s=3600, max_sessions=50, max_per_key=2)
    for i in range(2):
        sessions.create(f"a{i}", "k1", CARD)
        sessions.create(f"b{i}", "k2", CARD)  # same card, another key: its own budget
    assert len(sessions) == 4
    sessions.create("a2", "k1", CARD)
    assert sessions.get("a0") is None and sessions.get("b0") is not None and sessions.get("b1") is not None


def test_the_per_key_cap_must_be_positive():
    import pytest

    with pytest.raises(ValueError):
        McpSessions(FixedClock(), idle_ttl_s=1, max_per_key=0)


def test_the_real_endpoint_is_built_with_the_default_cap(config):
    from conftest import run
    from service_helpers import service_env

    async def go():
        async with service_env(config) as env:
            return build_endpoint(config, env.service, env.engine, env.clock, audit=env.audit_log).sessions.max_per_key

    assert run(go()) == D.max_mcp_sessions_per_key


def test_the_caps_are_the_config_keys_when_not_given():
    from coordination import tunables

    tunables.install(Config.from_data({"server": {"max_mcp_sessions": 32, "max_mcp_sessions_per_key": 2}}))
    sessions = McpSessions(FixedClock(), idle_ttl_s=3600)
    assert sessions.max_per_key == 2
    for i in range(5):
        sessions.create(f"s{i}", "k1", CARD)
    assert len(sessions) == 2 and sessions.get("s4") is not None and sessions.get("s0") is None


def test_the_real_endpoint_is_built_with_the_configured_cap(pg_db):
    from conftest import run
    from service_helpers import service_env

    config = pg_db(max_mcp_sessions_per_key=7, max_mcp_sessions=70)

    async def go():
        async with service_env(config) as env:
            return build_endpoint(config, env.service, env.engine, env.clock, audit=env.audit_log).sessions.max_per_key

    assert run(go()) == 7
