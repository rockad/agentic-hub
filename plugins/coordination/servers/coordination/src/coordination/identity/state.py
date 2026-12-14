"""Session state register constants, transition table, and derived display helper (Z36, WS1)."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime

from coordination import tunables

IDLE = "idle"
WORKING = "working"
AWAITING_HUMAN = "awaiting_human"
ENDED = "ended"
UNKNOWN = "unknown"

STATES = (IDLE, WORKING, AWAITING_HUMAN, ENDED, UNKNOWN)
STORED_STATES = frozenset({IDLE, WORKING, AWAITING_HUMAN})
HOOK_STATES = frozenset({IDLE, WORKING})


@dataclass(frozen=True)
class StateTransitionRule:
    event: str
    from_states: tuple[str | None, ...]
    to_state: str | None
    guard: str | None = None


#: Spec 4.1 state transition table (compare-and-set in one UPDATE, live sessions only).
TRANSITIONS: tuple[StateTransitionRule, ...] = (
    StateTransitionRule("UserPromptSubmit", (IDLE, WORKING, None), WORKING),
    StateTransitionRule("UserPromptSubmit", (AWAITING_HUMAN,), WORKING, guard="no_bound_input_required"),
    StateTransitionRule("Stop", (WORKING, None), IDLE),
    StateTransitionRule("Stop", (AWAITING_HUMAN,), IDLE, guard="no_bound_input_required"),
    StateTransitionRule("Stop", (IDLE,), None, guard="unchanged"),
    StateTransitionRule("a2a_respond(input_required)", (IDLE, WORKING, AWAITING_HUMAN, None), AWAITING_HUMAN),
    StateTransitionRule("a2a_respond(working)", (IDLE, AWAITING_HUMAN, None), WORKING),
)


def display_state(
    *,
    ended: bool,
    state: str | None,
    state_at: datetime | None,
    now: datetime,
    working_max_s: int | None = None,
) -> str:
    """Derive the displayed session state (`ended`, `idle`, `working`, `awaiting_human`, `unknown`)."""
    if ended:
        return ENDED
    if state is None:
        return UNKNOWN
    if state == WORKING:
        limit = tunables.get().state_working_max_s if working_max_s is None else working_max_s
        if state_at is None or (now - state_at).total_seconds() > limit:
            return UNKNOWN
    if state in STORED_STATES:
        return state
    return UNKNOWN
