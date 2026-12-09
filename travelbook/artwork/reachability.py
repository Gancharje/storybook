"""The reachability report of the catalog: the slot coverage the fixed
template library reaches, evaluated by ``travelbook.publishing.slot_coverage``
and handed in.

The architecture rules let ``artwork`` import no ``publishing`` module, so
the evaluation cannot fetch the library itself: the caller hands the rows
over, and this module reads nothing and decides nothing -- it wraps the
rows into the report's shape. The statuses travel inside the rows; they
are the coverage module's own definitions (``supported``: the provider
this build has reaches the slot; ``conditional``: a slot exists, its
provider waits; ``unsupported``: no slot takes the type), and the test
compares the report with the coverage report line by line, so the two
cannot drift. The evaluated flag is derived from the rows, never a
constant (review v2, J8 5).
"""

from __future__ import annotations

SUPPORTED = "supported"
CONDITIONAL = "conditional"
UNSUPPORTED = "unsupported"
STATUSES = (SUPPORTED, CONDITIONAL, UNSUPPORTED)


def report(evaluations) -> dict:
    """The reachability of every type of the registry, from the coverage
    rows the caller hands in; the rows are published unchanged, so the
    report and the coverage report can be compared line by line. The
    report is evaluated when every row carries a status the coverage
    definitions name."""
    rows = list(evaluations)
    evaluated = bool(rows) and all(row.get("status") in STATUSES for row in rows)
    return {
        "evaluated": evaluated,
        "status": "evaluated" if evaluated else "not_evaluated",
        "types": rows,
    }


__all__ = ["CONDITIONAL", "STATUSES", "SUPPORTED", "UNSUPPORTED", "report"]
