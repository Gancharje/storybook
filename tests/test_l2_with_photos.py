"""The seam between PR-04 and PR-09, without a stand-in: the grouping reads
the photos a trip really holds through the real service of the trips module
(``trips.services.assets_ready``), the analyses of L1 are made by its real job
on the uploaded rows, and a member of a topic is added by ``add_member`` with
the reference of a real row. Every other test of L2 stands the assets service
in for (``tests.l1.Photos``).
"""

import pytest
from django.db import transaction

from tests import handoff
from tests.l1 import MODEL as L1_MODEL
from tests.l1 import Gateway, Task, codes, for_photo
from tests.l2 import Model, answering, run, runs_the_handler
from tests.l2 import models_in_settings as models_in_settings
from tests.l2 import paid_calls_outside_a_transaction as paid_calls_outside_a_transaction
from tests.test_assets_services import add, remove, upload
from travelbook.core import refs as registry
from travelbook.core.errors import ApiError
from travelbook.core.refs import Ref, Verdict
from travelbook.knowledge import analysis, grouping, l1_job
from travelbook.knowledge.models import Grouping, TopicMembership
from travelbook.trips import services as trips_services


def analysed(trip, accepted, revision):
    """The photos of the answer of the upload, analysed by the real job of
    L1: the local IDs of its outputs as the canonical references of the trip."""
    made = [
        l1_job.make_handler(
            Gateway(for_photo(handoff.example(name), item["ref"])), model_id=L1_MODEL
        )(Task(trip, item["ref"], revision=revision))
        for item, name in zip(accepted, ("l1", "l1_second"), strict=True)
    ]
    return {local: ref for result in made for local, ref in result["local_ids"].items()}


# The grouping, the analyses and the members are made under the model the
# stand-ins run under, as everywhere in the tests of L2.


@runs_the_handler
def test_the_grouping_reads_the_photos_the_trip_really_holds(trip, private_media):
    """Two photos uploaded through the service of PR-04, analysed by the real
    job of L1, grouped by the job of L2: every photo the grouping holds is a
    row the trip stored, named by its reference, and a member is added by that
    reference alone."""
    answer = add(trip.owner, trip, upload("landscape.jpg"), upload("rotated.jpg"))
    assert answer.status == 201
    revision = answer.body["revision"]
    accepted = answer.body["accepted"]
    refs = [item["ref"] for item in accepted]
    assert [f"asset:{photo.id}" for photo in trips_services.assets_ready(trip)] == refs

    known = analysed(trip, accepted, revision)

    result = run(trip, Model(answering()), revision=revision)
    kept = Grouping.objects.get(trip=trip, status="accepted")
    assert [item["asset_id"] for item in kept.snapshot["assets"]] == refs
    assert result["grouping_id"] == str(kept.id) and result["mode"] == "whole"
    [topic] = kept.topics.all()
    # The members are the photos the trip holds, named by their references.
    assert {(member.asset_ref, member.object_ref) for member in topic.memberships.all()} == {
        (refs[0], ""),
        (refs[1], ""),
    }

    # The reference of a real row is resolved by the application itself.
    found = registry.resolve(trip.id, Ref.parse(refs[0]), revision=revision)
    assert found.verdict is Verdict.RESOLVED and found.ok

    # A member is added by the reference of a real row: an object of the trip
    # through the photo it lies in, and the photo itself only once.
    member = grouping.add_member(trip, topic, asset_ref=refs[1], object_ref=known["object:vendor"])
    assert (member.topic, member.asset_ref, member.object_ref) == (
        topic,
        refs[1],
        known["object:vendor"],
    )
    with pytest.raises(ApiError) as caught, transaction.atomic():
        grouping.add_member(trip, topic, asset_ref=refs[0])
    assert ("$.asset_ref", "duplicate") in codes(caught.value.details["problems"])
    assert (
        TopicMembership.objects.filter(topic=topic, asset_ref=refs[0], object_ref="").count() == 1
    )


@runs_the_handler
def test_the_grouping_of_a_real_trip_is_stale_when_a_photo_is_removed(trip, private_media):
    """A photo removed from the trip is no longer one the grouping counts, and
    the grouping is not the one in force until the trip is grouped again."""
    answer = add(trip.owner, trip, upload("landscape.jpg"), upload("rotated.jpg"))
    revision = answer.body["revision"]
    accepted = answer.body["accepted"]
    [_gone, kept_ref] = [item["ref"] for item in accepted]
    analysed(trip, accepted, revision)
    run(trip, Model(answering()), revision=revision)
    versions = grouping.versions_in_force()
    assert grouping.grouping_in_force(trip, versions) is not None

    remove(trip.owner, trip, accepted[0]["asset_id"])
    assert [f"asset:{photo.id}" for photo in trips_services.assets_ready(trip)] == [kept_ref]
    with pytest.raises(grouping.GroupingBlocked) as blocked:
        grouping.barrier(trip, versions)
    assert blocked.value.details == {"reason": "stale", "photos": 1}
    found = grouping.snapshot(trip, analysis.versions_in_force())
    assert [entry["asset_id"] for entry in found.photos] == [kept_ref]  # the barrier of L1 passes
