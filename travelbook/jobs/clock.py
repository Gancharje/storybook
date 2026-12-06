"""Time and chance as the job runner reads them.

Every moment the runner writes and every wait it computes comes from here. A
test replaces ``now`` or ``uniform`` (``monkeypatch.setattr``), or gives a
moment of its own to the reconciler (``reconcile(now=...)``): no test waits
for a lease to expire. The modules of this package call ``clock.now()``
through the module and never a name imported from it, so that a replacement
is seen everywhere at once.
"""

from __future__ import annotations

import secrets
from datetime import datetime

from travelbook.core.clock import utc_now


def now() -> datetime:
    """The current moment, aware, in UTC."""
    return utc_now()


def uniform(low: float, high: float) -> float:
    """A number drawn evenly between ``low`` and ``high``: the jitter of a
    wait. It comes from the system's source, so that no two workers that
    start together draw one sequence."""
    return secrets.SystemRandom().uniform(low, high)
