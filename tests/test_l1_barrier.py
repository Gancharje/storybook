"""The barrier of L1: every active photo has an accepted analysis, or the trip
does not go on (AC04). 17 of 18 blocks, 199 of 200 blocks, one photo alone
passes; what is run again is only the photos that are not accepted, never one
that is; a duplicate delivery creates no duplicate accepted output (that is
``tests/test_l1_pipeline.py``).

The analyses are written in bulk where only counting matters, and through the
real job where the retry matters.
"""

import copy
import uuid

import pytest

from tests import handoff
from tests.l1 import (
    MODEL,
    P01,
    Gateway,
    Photos,
    Task,
    Upload,
    add_photos,
    for_photo,
    outside,
    remove_photo,
)
from tests.tools import make_photos
from travelbook.core.errors import ApiError
from travelbook.knowledge import analysis, l1, l1_job
from travelbook.knowledge.models import Evidence, PhotoAnalysis
from travelbook.trips import services as trips_services

# The retry tests run the handler: outside a transaction, as it demands.
pytestmark = outside

REFUSED_BOX = "xmin must be smaller than xmax (xmin 0.8, xmax 0.1)"


@pytest.fixture
def photos(monkeypatch):
    """The active photos of the test, and the stand-in for the assets service."""
    book = Photos()
    book.install(monkeypatch)
    return book


def versions() -> l1.Versions:
    return l1.Versions.current(MODEL)


def ref_of(number: int) -> str:
    return f"asset:a{number:03d}"


def the_ref(asset) -> str:
    """The reference of a photo, as the real road names it (``ref``) or as the
    stand-in does (an id)."""
    return asset["ref"] if "ref" in asset else f"asset:{asset['id']}"


def trip_with(world, trip, photos, total: int, root=None) -> list[dict]:
    """``total`` active photos, oldest first, with no analysis. With ``root``
    each has its proxy stored for real."""
    return [photos.add(trip, f"a{number:03d}", root=root) for number in range(total)]


def rows(trip, assets, *, status, **changes) -> list[PhotoAnalysis]:
    revision = trips_services.revision_in_force(trip)
    current = versions()
    return [
        PhotoAnalysis(
            trip=trip,
            revision=revision,
            asset_ref=the_ref(asset),
            content_hash=asset["content_hash"],
            status=status,
            description="Чашка" if status == "accepted" else "",
            model_call_id=uuid.uuid4() if status == "accepted" else None,
            model_id=current.model_id,
            prompt_version=current.prompt_version,
            config_version=current.config_version,
            input_hash="d" * 64 if status == "accepted" else "",
            failure={"code": "invalid_output", "message": "Refused.", "problems": []}
            if status == "failed"
            else None,
            **changes,
        )
        for asset in assets
    ]


def store(*rows_to_store: PhotoAnalysis) -> None:
    PhotoAnalysis.objects.bulk_create(rows_to_store)


def states(found: analysis.Coverage) -> dict[str, str]:
    return {state.asset_ref: state.status for state in found.states}


# --- Counting ------------------------------------------------------------------


@pytest.mark.parametrize(
    ("total", "failed", "complete"),
    [
        (1, 0, True),
        (18, 0, True),
        (18, 1, False),
        (200, 0, True),
        (200, 1, False),
        (0, 0, False),
    ],
    ids=["one photo", "18 of 18", "17 of 18", "200 of 200", "199 of 200", "no photo"],
)
def test_the_barrier_passes_only_when_every_active_photo_is_analysed(
    world, trip, photos, total, failed, complete
):
    assets = trip_with(world, trip, photos, total)
    for asset in assets:
        world.add("asset", asset["id"], trip)
    store(*rows(trip, assets[: total - failed], status="accepted"))
    store(*rows(trip, assets[total - failed :], status="failed"))
    current = versions()

    found = analysis.coverage(trip, current)
    assert (found.total, len(found.accepted), len(found.failed), found.pending) == (
        total,
        total - failed,
        failed,
        (),
    )
    assert found.complete is complete
    assert [state.asset_ref for state in found.states] == [
        ref_of(number) for number in range(total)
    ]
    assert found.outstanding == tuple(ref_of(number) for number in range(total - failed, total))
    if complete:
        assert analysis.barrier(trip, current) == found
        return
    with pytest.raises(analysis.AnalysisBlocked) as caught:
        analysis.barrier(trip, current)
    assert (caught.value.code, caught.value.status, caught.value.retryable) == (
        "analysis_incomplete",
        409,
        False,
    )
    assert caught.value.details == {
        "total": total,
        "accepted": total - failed,
        "failed": [ref_of(number) for number in range(total - failed, total)],
        "pending": [],
    }


def test_a_photo_nobody_has_got_to_yet_blocks_the_barrier_too(world, trip, photos):
    assets = trip_with(world, trip, photos, 18)
    for asset in assets:
        world.add("asset", asset["id"], trip)
    store(*rows(trip, assets[:17], status="accepted"))
    found = analysis.coverage(trip, versions())
    assert (len(found.accepted), found.failed, found.pending) == (17, (), (ref_of(17),))
    assert found.outstanding == (ref_of(17),)
    with pytest.raises(analysis.AnalysisBlocked) as caught:
        analysis.barrier(trip, versions())
    assert caught.value.details == {
        "total": 18,
        "accepted": 17,
        "failed": [],
        "pending": [ref_of(17)],
    }


def test_the_failure_shown_is_the_last_one(trip, private_media):
    """Two attempts on one photo are two transactions in production, each with
    its own moment. Both are made here through the real job: the first
    refusal is replaced, as the reason shown, by the failure of the retry."""
    [photo] = add_photos(trip, Upload("landscape.jpg", make_photos.fixture("landscape.jpg")))
    asset_ref = photo["ref"]
    revision = trips_services.revision_in_force(trip).number

    refused_box = for_photo(handoff.example("l1"), asset_ref)
    refused_box["objects"][0]["bbox_xyxy"] = [0.8, 0.2, 0.1, 0.7]  # N01
    with pytest.raises(ApiError):
        l1_job.make_handler(Gateway(refused_box), model_id=MODEL)(
            Task(trip, asset_ref, revision=revision)
        )
    unreadable = copy.deepcopy(for_photo(handoff.example("l1"), asset_ref))
    unreadable["requests"][0]["subject_ref"] = "observation:ghost"
    with pytest.raises(ApiError):
        l1_job.make_handler(Gateway(unreadable), model_id=MODEL)(
            Task(trip, asset_ref, revision=revision, attempts=2)
        )

    [state] = analysis.coverage(trip, versions()).states
    assert state.status == "failed"
    # The reason shown is the retry's, not the first attempt's.
    assert [(problem["path"], problem["code"]) for problem in state.error["problems"]] == [
        ("$.requests[0].subject_ref", "ref")
    ]


def test_an_analysis_or_a_failure_under_other_versions_does_not_count(
    world, trip, photos, monkeypatch
):
    assets = trip_with(world, trip, photos, 18)
    for asset in assets:
        world.add("asset", asset["id"], trip)
    store(*rows(trip, assets[:17], status="accepted"))
    store(*rows(trip, assets[17:], status="failed"))
    assert len(analysis.coverage(trip, versions()).accepted) == 17
    # The prompt changed: nothing of the old prompt is in force any more.
    monkeypatch.setattr(l1, "PROMPT_VERSION", "f" * 64)
    found = analysis.coverage(trip, versions())
    assert (found.accepted, found.failed, len(found.pending)) == ((), (), 18)
    assert found.outstanding == tuple(ref_of(number) for number in range(18))


def test_a_photo_the_owner_removed_is_not_counted(world, trip, photos):
    """Only explicitly removed originals are left out of the count (spec/01)."""
    assets = trip_with(world, trip, photos, 18)
    for asset in assets:
        world.add("asset", asset["id"], trip)
    store(*rows(trip, assets, status="accepted"))
    photos.remove(trip, assets[3])
    found = analysis.coverage(trip, versions())
    assert (found.total, found.complete, ref_of(3) in found.accepted) == (17, True, False)


def test_coverage_costs_two_queries_whatever_the_number_of_photos(
    world, trip, photos, django_assert_num_queries
):
    """Whatever the number of photos: what is accepted and the last failure
    per photo, in two queries (the photos come from the stand-in here; on the
    real road the readiness adds two constant queries, never one per photo)."""
    assets = trip_with(world, trip, photos, 200)
    store(*rows(trip, assets[:199], status="accepted"))
    store(*rows(trip, assets[199:], status="failed"))
    with django_assert_num_queries(2):
        found = analysis.coverage(trip, versions())
    assert len(found.accepted) == 199


def test_the_barrier_blocks_while_a_photo_is_not_ready_yet(trip, monkeypatch):
    """A photo still being normalised (PR-05's in-between state, simulated
    here at the one seam the analysis reads) is a photo waiting: the barrier
    refuses while it is not ready, whatever the accepted analyses of the
    others, and counts it among the pending."""
    added = add_photos(
        trip,
        Upload("landscape.jpg", make_photos.fixture("landscape.jpg")),
        Upload("portrait.png", make_photos.fixture("portrait.png")),
    )
    store(*rows(trip, added, status="accepted"))
    assert analysis.barrier(trip, versions()).complete is True

    monkeypatch.setattr(
        trips_services, "assets_ready", lambda trip: trips_services.Asset.objects.none()
    )
    with pytest.raises(analysis.AnalysisBlocked) as caught:
        analysis.barrier(trip, versions())
    assert caught.value.details == {
        "total": 2,
        "accepted": 0,
        "failed": [],
        "pending": [photo["ref"] for photo in added],
    }


# --- What is run again -----------------------------------------------------------


def test_the_barrier_job_passes_or_refuses_and_names_what_is_missing(world, trip, photos):
    assets = trip_with(world, trip, photos, 18)
    for asset in assets:
        world.add("asset", asset["id"], trip)
    store(*rows(trip, assets[:17], status="accepted"))
    store(*rows(trip, assets[17:], status="failed"))
    barrier = l1_job.make_barrier_handler(model_id=MODEL)
    with pytest.raises(analysis.AnalysisBlocked) as caught:
        barrier(Task(trip, P01))
    assert caught.value.details["failed"] == [ref_of(17)]
    assert caught.value.message == "Not every photo has an accepted analysis yet."

    store(*rows(trip, assets[17:], status="accepted"))
    assert barrier(Task(trip, P01)) == {
        "operation": "l1_barrier",
        "total": 18,
        "accepted": 18,
    }


def test_the_barrier_job_made_for_a_revision_that_is_not_in_force_counts_nothing(
    world, trip, photos
):
    trip_with(world, trip, photos, 1)
    barrier = l1_job.make_barrier_handler(model_id=MODEL)
    with pytest.raises(ApiError) as caught:
        barrier(Task(trip, P01, revision=2))
    assert (caught.value.code, caught.value.status) == ("conflict", 409)


def test_a_retry_touches_only_the_failed_assets(world, trip, photos, private_media):
    """AC04: of 18 photos one failed. The retry runs for that one alone: the
    17 accepted are not asked of the model again, and then the barrier passes."""
    assets = trip_with(world, trip, photos, 18, root=private_media)
    for asset in assets:
        world.add("asset", asset["id"], trip)

    def answer_for(asset_ref):
        output = for_photo(handoff.example("l1"), asset_ref)
        if asset_ref == ref_of(7):
            output["objects"][0]["bbox_xyxy"] = [0.8, 0.2, 0.1, 0.7]  # N01
        return output

    gateway = Gateway(*(answer_for(ref_of(number)) for number in range(18)))
    analyse = l1_job.make_handler(gateway, model_id=MODEL)
    for number in range(18):
        if number == 7:
            with pytest.raises(ApiError):
                analyse(Task(trip, ref_of(number)))
        else:
            analyse(Task(trip, ref_of(number)))
    assert gateway.calls == 18

    before = analysis.coverage(trip, versions())
    assert (len(before.accepted), [state.asset_ref for state in before.failed]) == (
        17,
        [ref_of(7)],
    )
    assert before.outstanding == (ref_of(7),)
    with pytest.raises(analysis.AnalysisBlocked):
        analysis.barrier(trip, versions())

    # The retry: what the barrier says is outstanding, and nothing else.
    again = Gateway(for_photo(handoff.example("l1"), ref_of(7)))
    analyse = l1_job.make_handler(again, model_id=MODEL)
    for asset_ref in before.outstanding:
        analyse(Task(trip, asset_ref, attempts=2))
    assert [prompt.selector for prompt in again.asked] == [ref_of(7)]

    after = analysis.barrier(trip, versions())
    assert (after.total, len(after.accepted), after.failed, after.pending) == (18, 18, (), ())
    # The first attempt stays on record; the photo now has its accepted analysis.
    kept = list(PhotoAnalysis.objects.filter(trip=trip, asset_ref=ref_of(7)))
    assert sorted(row.status for row in kept) == ["accepted", "failed"]
    # The records of the retried photo say that it was the second attempt.
    seen = analysis.accepted_in_force(trip, versions())[ref_of(7)].observations.get()
    provenance = Evidence.objects.get(target_ref=f"observation:{seen.id}").provenance
    assert provenance["attempt"] == "2" and provenance["producer"] == "L1"


def test_a_retry_of_an_accepted_photo_makes_no_call(world, trip, photos, private_media):
    [asset] = trip_with(world, trip, photos, 1, root=private_media)
    world.add("asset", asset["id"], trip)
    gateway = Gateway(for_photo(handoff.example("l1"), ref_of(0)))
    analyse = l1_job.make_handler(gateway, model_id=MODEL)
    analyse(Task(trip, ref_of(0)))
    assert analyse(Task(trip, ref_of(0), attempts=2))["reused"] is True
    assert gateway.calls == 1


def test_the_barrier_passes_at_the_count_of_the_photos_that_are_left(trip):
    """The real road of PR-04, with nothing stood in for the photos: two are
    added through the services with real bytes and one is removed. The one
    that is left is analysed through its ``Asset`` row -- the real
    ``trips.services.assets_ready`` -- and the barrier passes at its count:
    a removed photo is not counted (spec/01)."""
    added = add_photos(
        trip,
        Upload("landscape.jpg", make_photos.fixture("landscape.jpg")),
        Upload("portrait.png", make_photos.fixture("portrait.png")),
    )
    remove_photo(trip, added[0]["asset_id"])
    remaining = added[1]
    asset_ref = remaining["ref"]
    revision = trips_services.revision_in_force(trip).number

    analyse = l1_job.make_handler(
        Gateway(for_photo(handoff.example("l1"), asset_ref)), model_id=MODEL
    )
    analyse(Task(trip, asset_ref, revision=revision))
    assert l1_job.make_barrier_handler(model_id=MODEL)(
        Task(trip, asset_ref, revision=revision)
    ) == {
        "operation": "l1_barrier",
        "total": 1,
        "accepted": 1,
    }
    assert PhotoAnalysis.objects.filter(trip=trip, status="accepted").count() == 1


# --- What the later roles and the page read ----------------------------------------


def test_what_is_in_force_for_the_later_roles(world, trip, photos):
    assets = trip_with(world, trip, photos, 3)
    for asset in assets:
        world.add("asset", asset["id"], trip)
    store(*rows(trip, assets[:2], status="accepted"))
    store(*rows(trip, assets[2:], status="failed"))
    in_force = analysis.accepted_in_force(trip, versions())
    assert sorted(in_force) == [ref_of(0), ref_of(1)]
    assert all(kept.status == "accepted" for kept in in_force.values())
    assert in_force[ref_of(0)].asset_ref == ref_of(0)


def test_the_progress_names_every_photo_with_its_state(world, trip, photos):
    assets = trip_with(world, trip, photos, 4)
    for asset in assets:
        world.add("asset", asset["id"], trip)
    store(*rows(trip, assets[:2], status="accepted"))
    store(*rows(trip, assets[2:3], status="failed"))
    assert analysis.progress(trip, versions()) == {
        "total": 4,
        "accepted": 2,
        "failed": 1,
        "pending": 1,
        "complete": False,
        "assets": [
            {"asset_id": ref_of(0), "status": "accepted"},
            {"asset_id": ref_of(1), "status": "accepted"},
            {
                "asset_id": ref_of(2),
                "status": "failed",
                "error": {"code": "invalid_output", "message": "Refused."},
            },
            {"asset_id": ref_of(3), "status": "pending"},
        ],
    }
    store(*rows(trip, assets[2:3], status="accepted"))
    assert analysis.progress(trip, versions())["complete"] is False  # one is still pending
    store(*rows(trip, assets[3:], status="accepted"))
    assert analysis.progress(trip, versions())["complete"] is True


def test_the_trip_is_reached_through_its_analyses(world, trip, photos):
    [asset] = trip_with(world, trip, photos, 1)
    world.add("asset", asset["id"], trip)
    assert analysis.trip_of(trip.id) is None
    store(*rows(trip, [asset], status="failed"))
    assert analysis.trip_of(trip.id).pk == trip.pk
    assert analysis.trip_of(uuid.uuid4()) is None
    assert analysis.trip_of("not-an-id") is None
