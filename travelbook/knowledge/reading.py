"""The reads of the corpus of knowledge that the later roles build on (PR-15).

One query for the kind, not one for the record: what a snapshot of a trip
hands to L5 is read once for the claims, once for the memories (their claims
with them), once for the observations and once for the objects of the accepted
analyses -- whatever the trip holds. What is in force follows the rules the
owners keep: a claim that is not retracted, a memory that is active, an
observation or an object that its accepted analysis carries and is active.

Reads only. What each record means is the writers' business
(``knowledge.services``), not repeated here.
"""

from __future__ import annotations

from collections.abc import Iterable

from travelbook.knowledge.models import Claim, Memory, ObjectCandidate, Observation


def claims_in_force(trip):
    """The claims of the trip that stand, in the order they were made."""
    return (
        Claim.objects.filter(trip_id=trip.id)
        .exclude(status=Claim.Status.RETRACTED)
        .order_by("created_at", "pk")
    )


def memories_of(trip):
    """Every memory of the trip, in force or not, each with its claims loaded;
    the reader tells force by ``active``."""
    return list(
        Memory.objects.filter(trip_id=trip.id)
        .prefetch_related("claims")
        .order_by("created_at", "pk")
    )


def observations_of(trip, analyses: Iterable) -> dict[str, list[Observation]]:
    """``{photo reference: its observations}`` of the analyses named, active
    ones only, each list in the order they were made."""
    found: dict[str, list[Observation]] = {}
    for row in (
        Observation.objects.filter(trip_id=trip.id, analysis_id__in=[row.id for row in analyses])
        .filter(active=True)
        .order_by("created_at", "pk")
    ):
        found.setdefault(row.asset_ref, []).append(row)
    return found


def objects_of(trip, analyses: Iterable) -> dict[str, list[ObjectCandidate]]:
    """``{photo reference: its object candidates}`` of the analyses named,
    active ones only, each list in the order they were made."""
    found: dict[str, list[ObjectCandidate]] = {}
    for row in (
        ObjectCandidate.objects.filter(
            trip_id=trip.id, analysis_id__in=[row.id for row in analyses]
        )
        .filter(active=True)
        .order_by("created_at", "pk")
    ):
        found.setdefault(row.asset_ref, []).append(row)
    return found


__all__ = ["claims_in_force", "memories_of", "objects_of", "observations_of"]
