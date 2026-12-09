"""The reachability report of the catalog: the slot coverage the fixed
template library reaches, evaluated by ``travelbook.publishing.slot_coverage``
and handed in.

The architecture rules let ``artwork`` import no ``publishing`` module, so
the evaluation cannot fetch the library itself: the caller hands the rows
over, and this module reads nothing and decides nothing -- it wraps the
rows into the report's shape and says plainly that they were evaluated.
The statuses travel inside the rows; they are the coverage module's own
definitions (``supported``: the provider this build has reaches the slot;
``conditional``: a slot exists, its provider waits; ``unsupported``: no
slot takes the type), and the test compares the report with the coverage
report line by line, so the two cannot drift.
"""

from __future__ import annotations

SUPPORTED = "supported"
CONDITIONAL = "conditional"
UNSUPPORTED = "unsupported"
STATUSES = (SUPPORTED, CONDITIONAL, UNSUPPORTED)


def report(evaluations) -> dict:
    """The reachability of every type of the registry, from the coverage
    rows the caller hands in; the rows are published unchanged, so the
    report and the coverage report can be compared line by line."""
    return {"evaluated": True, "status": "evaluated", "types": list(evaluations)}


__all__ = ["CONDITIONAL", "STATUSES", "SUPPORTED", "UNSUPPORTED", "report"]
