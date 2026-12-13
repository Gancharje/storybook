"""Authenticated preparation and independent reconstruction, no publication."""

from django.db import connection

from travelbook.artwork.graphics import diagrams, palette, ratings, schematic, svg
from travelbook.catalog import services as catalog
from travelbook.core.errors import ApiError, conflict, unprocessable
from travelbook.knowledge import services as knowledge
from travelbook.trips import services as trips


def prepare(trip, request_id, revision, *, width=100, height=40, displayed=None):
    if connection.in_atomic_block:
        raise conflict("Graphics reconstruction must run outside database locks.")
    # Recover the type from the current persisted request, never from a
    # caller's claimed semantic input. Only approved fallbacks are returned.
    current_revision = trips.revision_in_force(trip, expected_revision=revision)
    request = catalog.request_for_materialization(trip, request_id, current_revision)
    try:
        inputs = knowledge.graphics_preparation_requirements(
            trip, request_id, expected_revision=revision, displayed=displayed
        )
    except ApiError as error:
        if (
            error.code == "component_unavailable"
            and request is not None
            and request.status in ("approved", "queued", "failed", "ready")
            and request.type in ("I05", "I08")
        ):
            return ratings.Graphic(None, {}, diagrams.FALLBACKS[request.type])
        raise
    binding = {"request_id": str(request_id), "revision": revision, "trip_id": str(trip.pk)}
    kind = inputs["type"]
    if kind in ("I01", "I02", "I03"):
        return ratings.render(
            kind,
            inputs["payload"],
            predicate=inputs["predicate"],
            value=inputs["value"],
            confirmed=True,
            width=width,
            height=height,
            evidence_hashes=inputs["evidence_hashes"],
            request_binding=binding,
        )
    binding["request_digest"] = inputs["request_digest"]
    facts = inputs["facts"]
    if kind == "I06":
        try:
            facts = palette.measure(
                trip, inputs["payload"]["asset_ids"], inputs["payload"]["count"]
            )
        except svg.GraphicUnavailable as error:
            raise unprocessable("component_unavailable", "Measured palette unavailable.") from error
    renderer = schematic.render if kind == "V11" else diagrams.render
    result = renderer(
        kind,
        inputs["payload"],
        facts=facts,
        width=width,
        height=height,
        evidence_hashes=inputs["evidence_hashes"],
        request_binding=binding,
    )
    # Detect a changed semantic or displayed input during the bounded render.
    current = knowledge.graphics_preparation_requirements(
        trip, request_id, expected_revision=revision, displayed=displayed
    )
    if current != inputs:
        raise unprocessable("component_unavailable", "Graphic inputs changed during preparation.")
    return result


def reconstruct(trip, request_id, revision, proposal, *, width=100, height=40, displayed=None):
    """Independent second preparation; never trust producer-reported swatches."""
    actual = prepare(trip, request_id, revision, width=width, height=height, displayed=displayed)
    if actual.data is None or actual != proposal:
        raise unprocessable("component_unavailable", "Graphic reconstruction differs.")
    return actual
