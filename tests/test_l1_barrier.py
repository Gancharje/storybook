"""The barrier of L1: every active photo has an accepted analysis, or the trip
does not go on (AC04). 17 of 18 blocks, 199 of 200 blocks, one photo alone
passes; what is run again is only the photos that are not accepted, never one
that is; a duplicate delivery creates no duplicate accepted output (that is
``tests/test_l1_pipeline.py``).

The small tests walk the real road of PR-04: real bytes through the services,
real ``Asset`` rows. Two tests keep the stand-in (``tests.l1.Photos``) for
what the real road is not worth: trips of 18 and 200 photos that only count.

The analyses are written in bulk where only counting matters, and through the
real job where the retry matters.
"""

import copy
import uuid
from datetime import timedelta

import pytest
from django.utils import timezone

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
from travelbook.knowledge import analysis, l1, l1_job, overlay
from travelbook.knowledge.models import Evidence, PhotoAnalysis
from travelbook.trips import services as trips_services

# The retry tests run the handler: outside a transaction, as it demands.
pytestmark = outside


@pytest.fixture
def photos(monkeypatch):
    """The active photos of the test, and the stand-in for the assets service
    -- the scale tests' trips of many photos that only count."""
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


def photos_added(trip, total: int) -> list[dict]:
    """``total`` photos on the real road: real bytes through the services of
    PR-04, in batches of ten, oldest first."""
    files = [Upload(*make_photos.photo(number)) for number in range(1, total + 1)]
    added = []
    for start in range(0, total, 10):
        added.extend(add_photos(trip, *files[start : start + 10]))
    return added


def trip_with(world, trip, photos, total: int, root=None) -> list[dict]:
    """``total`` stand-in photos, oldest first, with no analysis. With ``root``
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
    """The scale of the count: trips of 18 and 200 photos that are only
    counted, through the stand-in for the assets service."""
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


def test_a_photo_nobody_has_got_to_yet_blocks_the_barrier_too(trip):
    added = photos_added(trip, 3)
    store(*rows(trip, added[:2], status="accepted"))
    found = analysis.coverage(trip, versions())
    assert (len(found.accepted), found.failed, found.pending) == (
        2,
        (),
        (the_ref(added[2]),),
    )
    assert found.outstanding == (the_ref(added[2]),)
    with pytest.raises(analysis.AnalysisBlocked) as caught:
        analysis.barrier(trip, versions())
    assert caught.value.details == {
        "total": 3,
        "accepted": 2,
        "failed": [],
        "pending": [the_ref(added[2])],
    }


def test_the_failure_shown_is_the_last_one(trip, monkeypatch):
    """Two attempts on one photo are two transactions in production, each with
    its own moment. Both are made here through the real job, with the clock
    forced a second apart, so that the ordering of the failures is the test's
    and not the wall clock's: the reason shown is the retry's, not the first
    attempt's."""
    [photo] = photos_added(trip, 1)
    asset_ref = photo["ref"]
    revision = trips_services.revision_in_force(trip).number

    clock = {"now": timezone.now()}
    monkeypatch.setattr(timezone, "now", lambda: clock["now"])

    refused_box = for_photo(handoff.example("l1"), asset_ref)
    refused_box["objects"][0]["bbox_xyxy"] = [0.8, 0.2, 0.1, 0.7]  # N01
    with pytest.raises(ApiError):
        l1_job.make_handler(Gateway(refused_box), model_id=MODEL)(
            Task(trip, asset_ref, revision=revision)
        )
    clock["now"] = clock["now"] + timedelta(seconds=1)
    unreadable = copy.deepcopy(for_photo(handoff.example("l1"), asset_ref))
    unreadable["requests"][0]["subject_ref"] = "observation:ghost"
    with pytest.raises(ApiError):
        l1_job.make_handler(Gateway(unreadable), model_id=MODEL)(
            Task(trip, asset_ref, revision=revision, attempts=2)
        )

    kept = PhotoAnalysis.objects.filter(trip=trip, asset_ref=asset_ref).order_by("created_at")
    assert [row.failure["problems"][0]["path"] for row in kept] == [
        "$.objects[0].bbox_xyxy",
        "$.requests[0].subject_ref",
    ]
    assert kept[0].created_at < kept[1].created_at

    [state] = analysis.coverage(trip, versions()).states
    assert state.status == "failed"
    # The reason shown is the retry's, not the first attempt's.
    assert [(problem["path"], problem["code"]) for problem in state.error["problems"]] == [
        ("$.requests[0].subject_ref", "ref")
    ]


def test_an_analysis_or_a_failure_under_other_versions_does_not_count(trip, monkeypatch):
    added = photos_added(trip, 3)
    store(*rows(trip, added[:2], status="accepted"))
    store(*rows(trip, added[2:], status="failed"))
    assert len(analysis.coverage(trip, versions()).accepted) == 2
    # The prompt changed: nothing of the old prompt is in force any more.
    monkeypatch.setattr(l1, "PROMPT_VERSION", "f" * 64)
    found = analysis.coverage(trip, versions())
    assert (found.accepted, found.failed, len(found.pending)) == ((), (), 3)
    assert found.outstanding == tuple(the_ref(photo) for photo in added)


def test_a_photo_the_owner_removed_is_not_counted(trip):
    """Only explicitly removed originals are left out of the count (spec/01)."""
    added = photos_added(trip, 4)
    store(*rows(trip, added, status="accepted"))
    remove_photo(trip, added[2]["asset_id"])
    found = analysis.coverage(trip, versions())
    assert (found.total, found.complete, the_ref(added[2]) in found.accepted) == (
        3,
        True,
        False,
    )


def test_coverage_costs_a_few_queries_whatever_the_number_of_photos(
    trip, django_assert_num_queries
):
    """Whatever the number of photos: what is accepted and the last failure
    per photo, in two queries, and the two answers of the trips services
    about the photos -- four in all, on the real road, never one per photo."""
    added = photos_added(trip, 12)
    store(*rows(trip, added[:11], status="accepted"))
    store(*rows(trip, added[11:], status="failed"))
    with django_assert_num_queries(4):
        found = analysis.coverage(trip, versions())
    assert len(found.accepted) == 11
    assert found.outstanding == (the_ref(added[11]),)


def test_the_barrier_blocks_while_a_photo_is_not_ready_yet(trip, monkeypatch):
    """A photo still being normalised (PR-05's in-between state, simulated
    here at the one seam the analysis reads) is a photo waiting: the barrier
    refuses while it is not ready, whatever the accepted analyses of the
    others, and counts it among the pending."""
    added = photos_added(trip, 2)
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


def test_the_barrier_job_passes_or_refuses_and_names_what_is_missing(trip):
    added = photos_added(trip, 3)
    revision = trips_services.revision_in_force(trip).number
    store(*rows(trip, added[:2], status="accepted"))
    store(*rows(trip, added[2:], status="failed"))
    barrier = l1_job.make_barrier_handler(model_id=MODEL)
    with pytest.raises(analysis.AnalysisBlocked) as caught:
        barrier(Task(trip, the_ref(added[0]), revision=revision))
    assert caught.value.details["failed"] == [the_ref(added[2])]
    assert caught.value.message == "Not every photo has an accepted analysis yet."

    store(*rows(trip, added[2:], status="accepted"))
    assert barrier(Task(trip, the_ref(added[0]), revision=revision)) == {
        "operation": "l1_barrier",
        "total": 3,
        "accepted": 3,
    }


def test_the_barrier_job_made_for_a_revision_that_is_not_in_force_counts_nothing(trip):
    photos_added(trip, 1)
    barrier = l1_job.make_barrier_handler(model_id=MODEL)
    revision = trips_services.revision_in_force(trip).number + 1
    with pytest.raises(ApiError) as caught:
        barrier(Task(trip, P01, revision=revision))
    assert (caught.value.code, caught.value.status) == ("conflict", 409)


def test_a_retry_touches_only_the_failed_assets(trip):
    """AC04: of four photos one failed. The retry runs for that one alone:
    the accepted are not asked of the model again, and then the barrier
    passes."""
    added = photos_added(trip, 4)
    refs = [photo["ref"] for photo in added]
    revision = trips_services.revision_in_force(trip).number

    def answer_for(asset_ref):
        output = for_photo(handoff.example("l1"), asset_ref)
        if asset_ref == refs[2]:
            output["objects"][0]["bbox_xyxy"] = [0.8, 0.2, 0.1, 0.7]  # N01
        return output

    gateway = Gateway(*(answer_for(ref) for ref in refs))
    analyse = l1_job.make_handler(gateway, model_id=MODEL)
    for number, ref in enumerate(refs):
        if number == 2:
            with pytest.raises(ApiError):
                analyse(Task(trip, ref, revision=revision))
        else:
            analyse(Task(trip, ref, revision=revision))
    assert gateway.calls == 4

    before = analysis.coverage(trip, versions())
    assert (len(before.accepted), [state.asset_ref for state in before.failed]) == (
        3,
        [refs[2]],
    )
    assert before.outstanding == (refs[2],)
    with pytest.raises(analysis.AnalysisBlocked):
        analysis.barrier(trip, versions())

    # The retry: what the barrier says is outstanding, and nothing else.
    again = Gateway(for_photo(handoff.example("l1"), refs[2]))
    analyse = l1_job.make_handler(again, model_id=MODEL)
    for asset_ref in before.outstanding:
        analyse(Task(trip, asset_ref, revision=revision, attempts=2))
    assert [prompt.selector for prompt in again.asked] == [refs[2]]

    after = analysis.barrier(trip, versions())
    assert (after.total, len(after.accepted), after.failed, after.pending) == (4, 4, (), ())
    # The first attempt stays on record; the photo now has its accepted analysis.
    kept = list(PhotoAnalysis.objects.filter(trip=trip, asset_ref=refs[2]))
    assert sorted(row.status for row in kept) == ["accepted", "failed"]
    # The records of the retried photo say that it was the second attempt.
    seen = analysis.accepted_in_force(trip, versions())[refs[2]].observations.get()
    provenance = Evidence.objects.get(target_ref=f"observation:{seen.id}").provenance
    assert provenance["attempt"] == "2" and provenance["producer"] == "L1"


def test_a_retry_of_an_accepted_photo_makes_no_call(trip):
    [photo] = photos_added(trip, 1)
    asset_ref = photo["ref"]
    revision = trips_services.revision_in_force(trip).number
    gateway = Gateway(for_photo(handoff.example("l1"), asset_ref))
    analyse = l1_job.make_handler(gateway, model_id=MODEL)
    analyse(Task(trip, asset_ref, revision=revision))
    assert analyse(Task(trip, asset_ref, revision=revision, attempts=2))["reused"] is True
    assert gateway.calls == 1


def test_the_barrier_passes_at_the_count_of_the_photos_that_are_left(trip):
    """Two photos are added through the services with real bytes and one is
    removed. The one that is left is analysed through its ``Asset`` row and
    the barrier passes at its count: a removed photo is not counted
    (spec/01)."""
    added = photos_added(trip, 2)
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


def test_what_is_in_force_for_the_later_roles(trip):
    added = photos_added(trip, 3)
    store(*rows(trip, added[:2], status="accepted"))
    store(*rows(trip, added[2:], status="failed"))
    in_force = analysis.accepted_in_force(trip, versions())
    assert set(in_force) == {the_ref(photo) for photo in added[:2]}
    assert all(kept.status == "accepted" for kept in in_force.values())
    assert in_force[the_ref(added[0])].asset_ref == the_ref(added[0])


def test_the_progress_names_every_photo_with_its_state(trip):
    added = photos_added(trip, 4)
    store(*rows(trip, added[:2], status="accepted"))
    store(*rows(trip, added[2:3], status="failed"))
    assert analysis.progress(trip, versions()) == {
        "total": 4,
        "accepted": 2,
        "failed": 1,
        "pending": 1,
        "complete": False,
        "assets": [
            {"asset_id": the_ref(added[0]), "status": "accepted"},
            {"asset_id": the_ref(added[1]), "status": "accepted"},
            {
                "asset_id": the_ref(added[2]),
                "status": "failed",
                "error": {"code": "invalid_output", "message": "Refused."},
            },
            {"asset_id": the_ref(added[3]), "status": "pending"},
        ],
    }
    store(*rows(trip, added[2:3], status="accepted"))
    assert analysis.progress(trip, versions())["complete"] is False  # one is still pending
    store(*rows(trip, added[3:], status="accepted"))
    assert analysis.progress(trip, versions())["complete"] is True


def test_the_trip_is_reached_through_its_analyses(trip):
    [photo] = photos_added(trip, 1)
    assert analysis.trip_of(trip.id) is None
    store(*rows(trip, [photo], status="failed"))
    assert analysis.trip_of(trip.id).pk == trip.pk
    assert analysis.trip_of(uuid.uuid4()) is None
    assert analysis.trip_of("not-an-id") is None


def test_after_a_b_and_a_the_overlay_names_the_generation_in_force(trip, monkeypatch):
    """A, then B (another prompt version), then A -- all three through
    ``accept``, without a job: the barrier passes, and the overlay of the
    analysis in force names A's candidate. The overlay reads the candidates
    of the generation it is given, the way the barrier and the progress read
    their generation -- not the flags that move around it."""
    added = photos_added(trip, 1)
    asset_ref = added[0]["ref"]
    real_prompt = versions().prompt_version

    def stored():
        return analysis.accept(
            trip,
            for_photo(handoff.example("l1"), asset_ref),
            asset_ref=asset_ref,
            content_hash=added[0]["content_hash"],
            model_call_id=uuid.uuid4(),
            model_id=MODEL,
            prompt_version=versions().prompt_version,
            config_version=versions().config_version,
            input_hash="d" * 64,
        )

    first = stored()
    monkeypatch.setattr(l1, "PROMPT_VERSION", "b" * 64)
    stored()
    monkeypatch.setattr(l1, "PROMPT_VERSION", real_prompt)
    third = stored()
    assert third.reused is True

    assert analysis.barrier(trip, versions()).complete is True
    kept = analysis.accepted_in_force(trip, versions())[asset_ref]
    assert kept.pk == first.analysis.pk
    assert [candidate.label for candidate in overlay.boxes_of(kept)] == ["чашка кофе"]


def test_after_a_then_b_the_overlay_names_the_generation_without_anything_running_again(
    trip, monkeypatch
):
    """A, then B (another prompt version), and then the prompt is restored:
    neither ``accept`` nor the job runs again. The barrier passes -- the
    versions in force select A's generation -- while A's records are still
    inactive (the flags were left with B), and the overlay of A names A's
    candidate all the same: the overlay reads its generation, not the flags.
    Reverting that read to the flags makes this test red."""
    added = photos_added(trip, 1)
    asset_ref = added[0]["ref"]
    real_prompt = versions().prompt_version

    def stored():
        return analysis.accept(
            trip,
            for_photo(handoff.example("l1"), asset_ref),
            asset_ref=asset_ref,
            content_hash=added[0]["content_hash"],
            model_call_id=uuid.uuid4(),
            model_id=MODEL,
            prompt_version=versions().prompt_version,
            config_version=versions().config_version,
            input_hash="d" * 64,
        )

    a_generation = stored()
    monkeypatch.setattr(l1, "PROMPT_VERSION", "b" * 64)
    b_generation = stored()
    monkeypatch.setattr(l1, "PROMPT_VERSION", real_prompt)

    # Nothing runs here: the state is read as B left it.
    assert analysis.barrier(trip, versions()).complete is True
    a1 = PhotoAnalysis.objects.get(pk=a_generation.analysis.pk)
    b1 = PhotoAnalysis.objects.get(pk=b_generation.analysis.pk)
    assert [kept.active for kept in a1.object_candidates.all()] == [False]
    assert [kept.active for kept in b1.object_candidates.all()] == [True]
    kept = analysis.accepted_in_force(trip, versions())[asset_ref]
    assert kept.pk == a1.pk
    assert [candidate.label for candidate in overlay.boxes_of(kept)] == ["чашка кофе"]
