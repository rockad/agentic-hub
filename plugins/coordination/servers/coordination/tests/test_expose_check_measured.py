"""m2 of the 2026-11-29 whole-surface review: three `expose check` items were constants.

`remote_quarantine` was PASS from a constructor default, so it would have stayed PASS with the hold
removed; `rate_limits_and_guess_counter` and `public_listener_loopback` were always FAIL, so nothing
forced the wiring of what they should measure. Now each item reads the real thing and has no input
that can make it PASS by default:

- `remote_quarantine`: a live probe, `CoordinationService.probe_remote_quarantine`, runs the real
  `_admit_remote` for a synthetic remote peer and PASSes only if the answer is QUARANTINED with the hold
  marker. A removed hold, an unreachable card or an error is FAIL.
- `rate_limits_and_guess_counter`: PASS only if a rate limiter AND a guess counter are installed
  (the objects the middleware and the service were built with).
- `public_listener_loopback`: PASS only if the public listener setting is on AND a listener reports a
  loopback bind.

Each test flips the real input and watches the item flip.
"""

from __future__ import annotations

import dataclasses
from datetime import UTC, datetime

import pytest
import sqlalchemy as sa
from auth_helpers import make_config
from conftest import run
from coordination.a2a.cards import CardDefinition, CardRegistry
from coordination.admin.keystore import InMemoryKeyAdminStore
from coordination.admin.status import StatusAdmin
from coordination.service import service as service_module
from coordination.service.service import _Admission
from coordination.service.states import State
from coordination.store.tables import task_index
from service_helpers import CARD_A, service_env
from test_admin_pg import plane

NOW = datetime(2026, 11, 30, 12, 0, tzinfo=UTC)


class Clock:
    def now(self) -> datetime:
        return NOW

    def monotonic(self) -> float:
        return 0.0


class _Conn:
    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return None

    async def execute(self, _stmt):
        return None


class _Engine:
    def connect(self):
        return _Conn()


class Probe:
    """A stand-in for the service's probe, answering by hand."""

    def __init__(self, answer: bool | Exception) -> None:
        self.answer = answer
        self.asked: list[str] = []

    async def probe_remote_quarantine(self, card_id: str) -> bool:
        self.asked.append(card_id)
        if isinstance(self.answer, Exception):
            raise self.answer
        return self.answer


REGISTRY = CardRegistry({CARD_A: CardDefinition(CARD_A)})


def admin(config=None, *, registry=REGISTRY, **inputs) -> StatusAdmin:
    return StatusAdmin(config or make_config(), Clock(), _Engine(), InMemoryKeyAdminStore(), registry, **inputs)  # type: ignore[arg-type]


def items(report: dict) -> dict[str, dict]:
    return {c["item"]: c for c in report["checks"]}


def check(a: StatusAdmin) -> dict[str, dict]:
    return items(run(a.expose_check()))


# nothing passes by default ---------------------------------------------------------------------


def test_with_no_input_none_of_the_three_items_passes():
    got = check(admin())
    for name in ("remote_quarantine", "rate_limits_and_guess_counter", "public_listener_loopback"):
        assert got[name]["status"] == "fail", name


def test_the_old_boolean_arguments_are_gone():
    for name in ("remote_quarantine_enforced", "rate_limits_and_guess_counter_enabled", "public_listener_loopback_bound"):
        with pytest.raises(TypeError):
            admin(**{name: True})


# remote_quarantine ----------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("answer", "status"), [(True, "pass"), (False, "fail"), (RuntimeError("boom"), "fail")]
)
def test_remote_quarantine_follows_the_probe(answer, status):
    probe = Probe(answer)
    got = check(admin(quarantine_probe=probe))["remote_quarantine"]
    assert got["status"] == status and probe.asked == [CARD_A]
    assert "boom" not in got["detail"]


def test_remote_quarantine_fails_when_there_is_no_card_to_probe_or_no_probe():
    probe = Probe(True)
    assert check(admin(quarantine_probe=probe, registry=CardRegistry({})))["remote_quarantine"]["status"] == "fail"
    assert probe.asked == []
    assert check(admin(registry=REGISTRY))["remote_quarantine"]["status"] == "fail"


def test_the_service_probe_runs_the_real_remote_admission_and_writes_nothing(config):
    async def go():
        async with service_env(config) as env:
            before = len(await env.audit_rows())
            # many calls: a synthetic peer each time, so the 10 a minute limiter never starves the probe
            answers = [await env.service.probe_remote_quarantine(CARD_A) for _ in range(30)]
            ghost = await env.service.probe_remote_quarantine("claude-code@nowhere")
            async with env.engine.connect() as conn:
                tasks = (await conn.execute(sa.select(sa.func.count()).select_from(task_index))).scalar_one()
            return answers, ghost, before, len(await env.audit_rows()), tasks

    answers, ghost, rows_before, rows_after, tasks = run(go())
    assert all(answers) and ghost is False
    assert rows_before == rows_after and tasks == 0


def test_the_service_probe_flips_when_the_hold_is_removed(config, monkeypatch):
    async def go():
        async with service_env(config) as env:
            assert await env.service.probe_remote_quarantine(CARD_A) is True

            async def no_hold(self, caller, tenant, to, now):
                return _Admission(State.SUBMITTED, tenant, to, "card")

            monkeypatch.setattr(service_module.CoordinationService, "_admit_remote", no_hold)
            return await env.service.probe_remote_quarantine(CARD_A)

    assert run(go()) is False


# rate_limits_and_guess_counter ----------------------------------------------------------------


def test_rate_limits_need_both_the_limiter_and_the_guess_counter():
    limiter, counter = object(), object()
    both = check(admin(rate_limiter=limiter, guess_counter=counter))["rate_limits_and_guess_counter"]
    assert both["status"] == "pass"
    only_limiter = check(admin(rate_limiter=limiter))["rate_limits_and_guess_counter"]
    only_counter = check(admin(guess_counter=counter))["rate_limits_and_guess_counter"]
    assert only_limiter["status"] == only_counter["status"] == "fail"
    assert "guess counter" in only_limiter["detail"] and "rate limiter" not in only_limiter["detail"].replace("per-key rate limits", "")
    assert "rate limiter" in only_counter["detail"]


# public_listener_loopback ---------------------------------------------------------------------


@pytest.mark.parametrize(
    ("enabled", "bind", "status"),
    [
        (True, "127.0.0.1:8121", "pass"),
        (True, "[::1]:8121", "pass"),
        (True, "[::1]", "pass"),
        (True, "localhost:8121", "pass"),
        (True, "127.5.5.5:8121", "pass"),
        (False, "127.0.0.1:8121", "fail"),  # the setting is off
        (True, "0.0.0.0:8121", "fail"),
        (True, "100.64.0.1:8121", "fail"),
        (True, "[::]:8121", "fail"),
        (True, "[::1", "fail"),
        (True, "[::1]evil", "fail"),
        (True, "[::1]:", "fail"),
        (True, "[::1]:abc", "fail"),
        (True, "[::1]:70000", "fail"),
        (True, "[localhost]:8121", "fail"),
        (True, "example.org:8121", "fail"),
        (True, "not a bind\x1b[31m", "fail"),
        (True, None, "fail"),  # nothing is listening
    ],
)
def test_the_public_listener_item_needs_the_setting_and_a_loopback_bind(enabled, bind, status):
    config = dataclasses.replace(make_config(), public_listener_enabled=enabled)
    got = check(admin(config, public_listener_bind=lambda: bind))["public_listener_loopback"]
    assert got["status"] == status
    assert "\x1b" not in got["detail"]


def test_no_supplier_means_no_listener():
    config = dataclasses.replace(make_config(), public_listener_enabled=True)
    assert check(admin(config))["public_listener_loopback"]["status"] == "fail"


# the real wiring ------------------------------------------------------------------------------


def test_through_build_admin_the_service_is_the_probe_and_the_rest_is_what_was_installed(config, sock_dir, monkeypatch):
    import json

    async def go():
        async with plane(config, sock_dir) as p:
            code, out, err = await p.cli("expose", "check", "--json", tty=False)
            got = items(json.loads(out))
            assert got["remote_quarantine"]["status"] == "pass", got["remote_quarantine"]  # the real hold
            # at stage s1 nothing is installed: both stay FAIL because nothing was wired, not by a constant
            assert got["rate_limits_and_guess_counter"]["status"] == "fail"
            assert got["public_listener_loopback"]["status"] == "fail"
            assert code == 1

            async def no_hold(self, caller, tenant, to, now):
                return _Admission(State.SUBMITTED, tenant, to, "card")

            monkeypatch.setattr(service_module.CoordinationService, "_admit_remote", no_hold)
            code, out, err = await p.cli("expose", "check", "--json", tty=False)
            assert items(json.loads(out))["remote_quarantine"]["status"] == "fail"

    run(go())
