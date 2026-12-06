"""Owner-scoped public question view with real private thumbnail choices."""

from django.db import transaction

from travelbook.core.errors import conflict
from travelbook.interview import session
from travelbook.knowledge import services as knowledge
from travelbook.trips import assets, services


@transaction.atomic
def current(user, trip_id, *, revision=None):
    trip = services.get_trip(user, trip_id)
    if revision is None:
        revision = trip.current_revision
    result = session.current(user, trip_id, revision=revision)
    question = result["interaction"]
    if question is not None:
        photos = []
        if question["kind"] == "photo":
            indexed = {
                f"asset:{row.pk}": assets.asset_payload(row)
                for row in assets.active_assets_for_revision(trip, revision=revision)
            }
            if not set(question["photo_ids"]) <= set(indexed):
                raise conflict("A planned photograph is no longer available.")
            for ref in question["photo_ids"]:
                photo = indexed[ref]
                photos.append(
                    {"ref": ref, "thumbnail_url": photo["thumbnail_url"], "name": photo["name"]}
                )
        question["photos"] = photos
    return {
        **result,
        "stories": session.story_status(user, trip_id, revision=revision),
        "memory_review": knowledge.extraction_memories(trip, revision=revision),
        "correction_targets": knowledge.correction_targets(trip, revision=revision),
    }
