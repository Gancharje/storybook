"""PR-08: explicit synthetic handoff replay, real storage, queue and evidence."""

import json
from uuid import uuid4

import pytest

from tests.handoff import example, substitute
from tests.test_photo_intake import submit, upload
from travelbook.catalog.models import ComponentRequest
from travelbook.core.refs import Ref
from travelbook.gateway.models import ModelCall
from travelbook.gateway.services import FixtureCompleter
from travelbook.jobs import services as jobs
from travelbook.jobs.interface import JobFailure
from travelbook.knowledge import visual
from travelbook.knowledge.models import Evidence, ObjectCandidate, Observation, PhotoAnalysis
from travelbook.trips import assets

pytestmark = pytest.mark.django_db


def photo_ref(row):
    return str(Ref("asset", str(row.pk)))


def setup_photos(trip, count):
    for start in range(0, count, 8):
        submit(
            trip,
            [upload() for _ in range(min(count - start, 8))],
            key=f"visual-{start}",
        )
    return assets.active_assets_for_revision(trip, revision=1)


def test_one_analysis_with_actual_proxy_and_canonical_evidence(trip, monkeypatch):
    photo = setup_photos(trip, 1)[0]
    ref = photo_ref(photo)
    response = substitute(example("l1"), {"asset:p01": ref})
    fixture = FixtureCompleter(trip.id, {("l1", ref): response})
    monkeypatch.setattr(jobs, "_dispatch", lambda _id: None)
    job = visual.enqueue_all(trip, revision=1, config_version="offline-fixture")[0]
    again = visual.enqueue_all(trip, revision=1, config_version="offline-fixture")[0]
    assert job.id == again.id

    def complete(request, **kwargs):
        assert len(request.images) == 1
        context = json.loads(request.user)
        assert context["asset_id"] == ref
        assert context["dimensions_px"] == [40, 30]
        assert context["metadata"] == {}
        assert "V03" in context["component_payloads"]
        assert "No guessed country" in request.system
        return fixture(request, **kwargs)

    claimed = jobs.claim(job.id)
    prepared = visual.prepare(claimed, completer=complete)
    assert PhotoAnalysis.objects.count() == 0
    assert jobs.complete(job.id, claimed.lease_token, prepared)
    result = PhotoAnalysis.objects.get()
    candidate = ObjectCandidate.objects.get()
    observation = Observation.objects.get()
    assert result.asset_ref == ref
    assert result.description == response["description"]
    assert result.local_refs["object:cup"] == f"object:{candidate.pk}"
    assert result.local_refs["observation:ob1"] == f"observation:{observation.pk}"
    assert candidate.bbox_xmin == 0.2
    assert len(result.request_refs) == 2
    v01 = ComponentRequest.objects.get(type="V01")
    v03 = ComponentRequest.objects.get(type="V03")
    assert v01.producer == "host" and v01.payload == {"asset_id": ref}
    assert v03.payload["subject_ref"] == f"object:{candidate.pk}"
    assert v03.source_refs == [ref]
    call = ModelCall.objects.get(pk=result.model_call_id)
    assert call.mode == "offline" and call.job_id == job.pk
    for evidence in Evidence.objects.all():
        assert evidence.source_ref == ref
        assert evidence.provenance["model_call"] == str(call.pk)
        assert evidence.provenance["model_id"] == "synthetic-fixture"
    assert Evidence.objects.count() == 2
    assert visual.coverage(trip, revision=1)["ready"]
    assert not jobs.complete(job.id, claimed.lease_token, prepared)
    assert PhotoAnalysis.objects.count() == 1


@pytest.mark.parametrize("damage", ["box", "photo", "object", "local_id", "role"])
def test_invalid_response_cannot_write_partial_evidence(trip, damage):
    photo = setup_photos(trip, 1)[0]
    ref = photo_ref(photo)
    response = substitute(example("l1"), {"asset:p01": ref})
    if damage == "box":
        response["objects"][0]["bbox_xyxy"] = [0.8, 0.2, 0.1, 0.7]
    elif damage == "photo":
        response["asset_id"] = "asset:other"
    elif damage == "object":
        response["requests"][0]["payload"]["subject_ref"] = "object:other"
    elif damage == "local_id":
        response["objects"][0]["local_id"] = response["observations"][0]["local_id"]
    else:
        response["requests"][0]["role"] = "speech"
    fixture = FixtureCompleter(trip.id, {("l1", ref): response})
    job = visual.enqueue_all(trip, revision=1, config_version="offline-fixture")[0]
    claimed = jobs.claim(job.pk)
    with pytest.raises(JobFailure, match="invalid_contract"):
        visual.prepare(claimed, completer=fixture)
    assert ModelCall.objects.get().status == "failed"
    assert PhotoAnalysis.objects.count() == 0
    assert Observation.objects.count() == 0
    assert ObjectCandidate.objects.count() == 0
    assert ComponentRequest.objects.count() == 0
    assert not visual.coverage(trip, revision=1)["ready"]


def test_removed_photo_cannot_commit_late_analysis(trip):
    photo = setup_photos(trip, 1)[0]
    ref = photo_ref(photo)
    fixture = FixtureCompleter(
        trip.id, {("l1", ref): substitute(example("l1"), {"asset:p01": ref})}
    )
    job = visual.enqueue_all(trip, revision=1, config_version="offline-fixture")[0]
    claimed = jobs.claim(job.pk)
    prepared = visual.prepare(claimed, completer=fixture)
    assets.remove_asset(trip.owner, trip.id, photo.pk, revision=1, key="remove-visual")
    assert not jobs.complete(job.pk, claimed.lease_token, prepared)
    assert PhotoAnalysis.objects.count() == 0
    assert Observation.objects.count() == 0


@pytest.mark.parametrize("count", [18, 200])
def test_exact_coverage_blocks_missing_last_photo(trip, count):
    """Structural coverage stress; the rows are synthetic, not actual inference."""
    photos = setup_photos(trip, count)
    stamp = trip.revisions.get(number=1)

    def accepted(photo):
        return PhotoAnalysis(
            trip=trip,
            revision=stamp,
            asset_ref=photo_ref(photo),
            description="Synthetic structural coverage record",
            model_call_id=uuid4(),
            input_hash="a" * 64,
            local_refs={},
            request_refs=[],
        )

    PhotoAnalysis.objects.bulk_create([accepted(photo) for photo in photos[:-1]])
    result = visual.coverage(trip, revision=1)
    assert result["total"] == count
    assert result["accepted"] == count - 1
    assert result["missing"] == [photo_ref(photos[-1])]
    assert not result["ready"]
    PhotoAnalysis.objects.bulk_create([accepted(photos[-1])])
    assert visual.coverage(trip, revision=1) == {
        "total": count,
        "accepted": count,
        "missing": [],
        "extra": [],
        "ready": True,
    }
