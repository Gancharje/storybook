"""The reachability report of the catalog: a stub that says so.

"Registry-to-template reachability report must list exact supported/conditional
types" (spec/04). Whether a type can reach a page depends on the fixed
template library and on the profile of the provider, and the library does not
exist before PR-23. So nothing is evaluated here, and this report says so for
every one of the 39 types.

There is no argument and no branch by which it says that a type is
supported, reachable or ready. PR-25 gives the report the library and the
profile and writes the evaluation; until then a reader of this report knows
exactly one thing -- that it does not know.
"""

from __future__ import annotations

from travelbook.catalog import registry

NOT_EVALUATED = "not_evaluated"
REASON = "Reachability is not evaluated: there is no fixed template library yet."


def report() -> dict:
    """The reachability of every type of the registry: not evaluated."""
    return {
        "evaluated": False,
        "status": NOT_EVALUATED,
        "reason": REASON,
        "types": [
            {"type": component_type, "status": NOT_EVALUATED}
            for component_type in registry.entries()
        ],
    }


__all__ = ["NOT_EVALUATED", "REASON", "report"]
