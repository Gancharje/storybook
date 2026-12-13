"""Authenticated preparation, without publication or lifecycle mutation."""

from travelbook.artwork.graphics import ratings
from travelbook.knowledge import services as knowledge


def prepare(trip, request_id, revision, *, width=100, height=40):
    inputs = knowledge.rating_preparation_requirements(trip, request_id, expected_revision=revision)
    return ratings.render(
        inputs["type"],
        inputs["payload"],
        predicate=inputs["predicate"],
        value=inputs["value"],
        confirmed=True,
        width=width,
        height=height,
        evidence_hashes=inputs["evidence_hashes"],
        request_binding={
            "request_id": str(request_id),
            "revision": revision,
            "trip_id": str(trip.pk),
        },
    )
