"""Trip-scoped editorial inputs and the fence for reversible source changes."""

from django.db import connection
from django.db.models import F

from travelbook.trips.models import Trip


def generation(trip) -> int:
    """Read the marker and language while the caller owns the trip lock."""
    trip.refresh_from_db(fields=["corpus_generation", "language"])
    return trip.corpus_generation


def changed(trip) -> None:
    """Advance the fence in the owning writer's transaction under the trip lock.

    Append-only sources and new project revisions also change the full digest.
    Writers of reversible material must call this even within a revision.
    The increment is rolled back with the source change, never on a read.
    """
    if not connection.in_atomic_block:
        raise RuntimeError("The corpus fence must be advanced in the writer's transaction.")
    Trip.objects.filter(pk=trip.pk, active=True).update(
        corpus_generation=F("corpus_generation") + 1
    )


def photos(trip) -> list[dict]:
    """The editorial read of photos, without storage keys or private file names."""
    return [
        {
            "ref": f"asset:{row.pk}",
            "revision": row.revision.number,
            "ordinal": row.ordinal,
            "content_hash": row.content_hash,
            "width": row.width,
            "height": row.height,
            "format": row.format,
            "active": row.active,
            "status": row.status,
        }
        for row in trip.assets.select_related("revision").order_by("ordinal", "pk")
    ]


def expected_refs(trip) -> set[str]:
    """All asset IDs, including the removed assets."""
    return {f"asset:{pk}" for pk in trip.assets.values_list("pk", flat=True)}


def exclusions(trip) -> set[str]:
    """The effective explicit editorial exclusions; physical assets stay intact."""
    return set(Trip.objects.values_list("editorial_exclusions", flat=True).get(pk=trip.pk))


def set_exclusions(trip, refs: set[str]) -> None:
    """Called by the revision-changing command while it holds the trip lock."""
    if not connection.in_atomic_block:
        raise RuntimeError("Editorial exclusions must change in the trip transaction.")
    trip.editorial_exclusions = sorted(refs)
    Trip.objects.filter(pk=trip.pk, active=True).update(
        editorial_exclusions=trip.editorial_exclusions
    )
