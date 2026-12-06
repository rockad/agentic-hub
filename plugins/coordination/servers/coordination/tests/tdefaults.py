"""The schema defaults as a `Config`, for tests that need a tunable's default value at import time.

Every test starts with `coordination.tunables` reset to these defaults (`conftest._reset_tunables`), so the
value a module reads at run time is `D.<key name>` unless the test installed another `Config`.
"""

from __future__ import annotations

from coordination.config import Config

D = Config.from_data({})
