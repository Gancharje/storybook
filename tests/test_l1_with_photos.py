"""The seam between PR-04 and PR-08, without a stand-in: the analysis of L1
reads the photos of a trip through the real service of the trips module
(``trips.services.assets_ready``), as the two modules agreed before either
existed. The other tests of L1 stand that service in for; this one uploads.
"""

import pytest

from tests.test_assets_services import add, remove, upload
from travelbook.core.errors import ApiError
from travelbook.knowledge import analysis
from travelbook.trips import services


def test_the_analysis_counts_the_photos_a_trip_really_holds(trip, private_media):
    answer = add(trip.owner, trip, upload("landscape.jpg"), upload("rotated.jpg"))
    assert answer.status == 201
    photos = analysis.active_assets(trip)
    # The photos ready for the analysis are the ones the trip stored, oldest first.
    assert [analysis.asset_ref_of(photo) for photo in photos] == [
        f"asset:{photo.id}" for photo in services.assets_ready(trip)
    ]

    versions = analysis.versions_in_force()
    found = analysis.coverage(trip, versions)
    assert (found.total, list(found.pending)) == (2, [analysis.asset_ref_of(p) for p in photos])
    with pytest.raises(analysis.AnalysisBlocked) as blocked:
        analysis.barrier(trip, versions)
    assert blocked.value.details["total"] == 2

    # A photo the person removes is no longer one the analysis waits for.
    gone = answer.body["accepted"][0]["asset_id"]
    remove(trip.owner, trip, gone)
    left = analysis.active_assets(trip)
    assert len(left) == 1
    assert analysis.coverage(trip, versions).total == 1
    with pytest.raises(ApiError) as refused:
        analysis.active_asset(trip, f"asset:{gone}")
    assert refused.value.status == 409
