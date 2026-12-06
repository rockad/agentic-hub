"""Liveness states (spec 5.5; S1-ID).

- `listening`: a parked `/wake/listen` request exists for the session (the WAKE listener table,
  through the `ListenerView` port).
- `active`: an authenticated call from the session in the last 15 minutes [design, spec 5.5].
- `registered`: known, not ended and no call for 15 minutes. It is not a short state: the sweep (every
  60 s) ends a session only after `server.session_idle_ttl_h` (12 h by default) with no call, whatever its
  state, so an idle session reads `registered` for up to that long. A parked listener refreshes
  `last_seen_at` at least every 30 s (the touch is throttled), so a `listening` session never expires while the listener is parked.
- `ended`: `POST /sessions/end`, an idle expiry (`server.session_idle_ttl_h`, the service layer's
  sweep) or a `410` served to its listener.

An ended session is `ended` whatever a listener table says. Not stored: `listening` lives in
memory, `active` is computed from `last_seen_at`, `ended` is `ended_at`.
"""

from __future__ import annotations

from datetime import datetime

from coordination.service.directory import active_window

LISTENING = "listening"
ACTIVE = "active"
REGISTERED = "registered"
ENDED = "ended"
STATES = (LISTENING, ACTIVE, REGISTERED, ENDED)


def liveness_state(*, ended: bool, last_seen_at: datetime, now: datetime, listening: bool) -> str:
    if ended:
        return ENDED
    if listening:
        return LISTENING
    return ACTIVE if now - last_seen_at <= active_window() else REGISTERED
