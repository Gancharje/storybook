"""The catalog lifecycle, with no paid producers or rendering."""

from io import BytesIO
from uuid import uuid4

import pytest
from django.contrib.auth import get_user_model
from django.db import DatabaseError, transaction
from PIL import Image

from travelbook.catalog import corpus, lifecycle, services
from travelbook.catalog.models import (
    Component,
    ComponentRequest,
    LifecycleEvent,
    ProductionRecord,
    Replacement,
)
from travelbook.core.errors import ApiError
from travelbook.core.storage import LocalStorage
from travelbook.trips import corpus as trip_corpus
from travelbook.trips import services as trips

pytestmark = pytest.mark.django_db

STATES = ("candidate", "approved", "queued", "ready", "failed", "excluded")
PERMITTED = {
    ("candidate", "approved"),
    ("candidate", "excluded"),
    ("approved", "queued"),
    ("approved", "excluded"),
    ("queued", "ready"),
    ("queued", "failed"),
    ("queued", "excluded"),
    ("ready", "excluded"),
    ("failed", "queued"),
    ("failed", "excluded"),
    ("excluded", "candidate"),
}


def request_of(trip, *, kind="V01", status="candidate", **changes):
    asset = f"asset:{uuid4()}"
    values = {
        "trip": trip,
        "revision": trips.revision_in_force(trip),
        "producer": "host",
        "type": kind,
        "role": "hero",
        "subject_ref": asset,
        "scope_ref": "funnel:trip_context",
        "source_refs": [asset],
        "payload": {"asset_id": asset},
        "description": "Original",
        "visual_constraints": [],
        "priority": "normal",
        "dependencies": [],
        "status": status,
        "spec_version": "v1",
    }
    return ComponentRequest.objects.create(**(values | changes))


def queue(trip, request):
    lifecycle.transition(trip, request.pk, "approved", expected_revision=1)
    return lifecycle.transition(trip, request.pk, "queued", expected_revision=1)


def png(*, alpha=False):
    image = Image.new("RGBA" if alpha else "RGB", (4, 3), "red")
    if alpha:
        image.putpixel((0, 0), (0, 0, 0, 0))
    buffer = BytesIO()
    image.save(buffer, format="PNG")
    return buffer.getvalue()


def finish(trip, request, attempt, **changes):
    values = {
        "attempt_id": attempt.pk,
        "expected_revision": 1,
        "origin": "document",
        "data": png(),
        "production_version": "photo-v1",
        "configuration_hash": "d" * 64,
        "evidence_hashes": {request.subject_ref: "a" * 64},
        "provenance_value": {"producer": "host"},
    }
    return lifecycle.complete(trip, request.pk, **(values | changes))


@pytest.mark.parametrize("before", STATES)
@pytest.mark.parametrize("after", STATES)
def test_complete_transition_matrix(trip, before, after):
    assert lifecycle.permits(before, after) == ((before, after) in PERMITTED)
    request = request_of(trip, status=before)
    # Ready is exclusively the actual-content completion path. Reactivation
    # requires the owner, and failure requires the current queued attempt.
    if (before, after) not in PERMITTED or after == "ready" or before == "excluded":
        with pytest.raises(ApiError):
            lifecycle.transition(trip, request.pk, after, expected_revision=1)
        request.refresh_from_db()
        assert request.status == before
        assert not LifecycleEvent.objects.filter(request=request).exists()


def test_trip_revision_and_authorized_reactivation(trip):
    request = request_of(trip)
    foreign = trips.create_trip(
        get_user_model().objects.create_user("other-owner"), language="ru", consent=True
    )
    with pytest.raises(ApiError):
        lifecycle.transition(foreign, request.pk, "approved", expected_revision=1)
    with pytest.raises(ApiError):
        lifecycle.transition(trip, request.pk, "approved", expected_revision=2)
    lifecycle.transition(trip, request.pk, "excluded", expected_revision=1)
    with pytest.raises(ApiError):
        lifecycle.reactivate(foreign.owner, trip.pk, request.pk, expected_revision=1)
    lifecycle.reactivate(trip.owner, trip.pk, request.pk, expected_revision=1)
    request.refresh_from_db()
    assert request.status == "candidate"


def test_failed_attempt_retry_and_replacement_preserve_history(trip):
    request = request_of(trip)
    first = queue(trip, request)
    failure = lifecycle.transition(
        trip, request.pk, "failed", expected_revision=1, attempt_id=first.pk
    )
    second = lifecycle.transition(trip, request.pk, "queued", expected_revision=1)
    with pytest.raises(ApiError):
        finish(trip, request, first)
    component = finish(trip, request, second)
    assert LifecycleEvent.objects.filter(pk=failure.pk, after="failed").exists()
    assert ProductionRecord.objects.get(component=component).attempt_id == second.pk
    lifecycle.transition(trip, request.pk, "excluded", expected_revision=1)
    replacement = lifecycle.replace_excluded(
        trip.owner, trip.pk, request.pk, expected_revision=1
    )
    assert Replacement.objects.get(successor=replacement).predecessor_id == request.pk
    next_component = finish(trip, replacement, queue(trip, replacement))
    component.refresh_from_db()
    assert next_component.pk != component.pk and next_component.file_key != component.file_key
    assert component.request_id == request.pk
    assert component.content_hash == next_component.content_hash
    with pytest.raises(DatabaseError), transaction.atomic():
        Component.objects.filter(pk=component.pk).update(content_hash="b" * 64)
    with pytest.raises(DatabaseError), transaction.atomic():
        LifecycleEvent.objects.filter(pk=failure.pk).update(after="ready")


def test_ready_requires_actual_decoded_content_not_review(trip, private_media):
    request = request_of(trip)
    attempt = queue(trip, request)
    for invalid in (
        {"data": b"not an image"},
        {"origin": "generated"},
        {"provenance_value": {}},
        {"production_version": ""},
        {"configuration_hash": "invalid"},
        {"evidence_hashes": {}},
    ):
        with pytest.raises((ApiError, ValueError)):
            finish(trip, request, attempt, **invalid)
        request.refresh_from_db()
        assert request.status == "queued"
        assert not Component.objects.filter(request=request).exists()
    component = finish(trip, request, attempt)
    request.refresh_from_db()
    assert request.status == "ready"
    assert component.review_status == "pending"
    assert component.geometry == {"width": 4, "height": 3, "alpha": False}
    assert component.file_key.startswith(f"{trip.pk}/art/")
    with LocalStorage(private_media).open(component.file_key) as stored:
        assert stored.read() == png()
    record = ProductionRecord.objects.get(component=component)
    assert len(record.cache_key) == 64 and record.production_version == "photo-v1"
    with pytest.raises(DatabaseError), transaction.atomic():
        ProductionRecord.objects.filter(pk=record.pk).update(cache_key="a" * 64)
    with pytest.raises(ApiError):
        finish(trip, request, attempt)


def test_cutout_requires_measured_alpha(trip):
    request = request_of(trip, kind="V02", role="detail")
    obj = f"object:{uuid4()}"
    request.payload = {**request.payload, "object_ref": obj}
    request.save(update_fields=["payload"])
    attempt = queue(trip, request)
    evidence = {request.subject_ref: "a" * 64, obj: "b" * 64}
    with pytest.raises(ApiError):
        finish(trip, request, attempt, origin="photo_crop", evidence_hashes=evidence)
    assert finish(
        trip, request, attempt, origin="photo_crop", data=png(alpha=True), evidence_hashes=evidence
    ).geometry["alpha"]


def test_corpus_semantic_not_operational_invalidation(trip):
    request = request_of(trip)
    before = corpus.requests(trip)
    generation = trip_corpus.generation(trip)
    first = queue(trip, request)
    lifecycle.transition(trip, request.pk, "failed", expected_revision=1, attempt_id=first.pk)
    second = lifecycle.transition(trip, request.pk, "queued", expected_revision=1)
    finish(trip, request, second)
    assert corpus.requests(trip) == before
    assert trip_corpus.generation(trip) == generation
    lifecycle.transition(trip, request.pk, "excluded", expected_revision=1)
    assert corpus.requests(trip)[0]["_issue"] == "excluded"
    assert trip_corpus.generation(trip) == generation + 1
    lifecycle.reactivate(trip.owner, trip.pk, request.pk, expected_revision=1)
    assert corpus.requests(trip) == before
    assert trip_corpus.generation(trip) == generation + 2
    pending = request_of(trip)
    before = corpus.requests(trip)
    dependency = f"claim:{uuid4()}"
    ComponentRequest.objects.filter(pk=pending.pk).update(dependencies=[dependency])
    after = corpus.requests(trip)
    assert after != before
    changed = next(row for row in after if row["ref"] == f"request:{pending.pk}")
    assert dependency in changed["_requires"]


def test_legacy_text_can_be_read_but_not_certified_by_status_alone(trip):
    request = request_of(trip, kind="T01", role="title")
    request.payload = {"text": "A title", "source_refs": request.source_refs}
    request.save(update_fields=["payload"])
    component = services.add_text(request, "A title", provenance_value={"producer": "host"})
    assert not ProductionRecord.objects.filter(component=component).exists()
    attempt = queue(trip, request)
    with pytest.raises(ApiError):
        finish(trip, request, attempt, origin="text", data="Different title")
    assert finish(trip, request, attempt, origin="text", data="A title").pk == component.pk
    assert ProductionRecord.objects.filter(component=component).exists()


def test_reactivation_revalidates_same_content_without_rewriting_history(trip):
    request = request_of(trip)
    first = queue(trip, request)
    component = finish(trip, request, first)
    before = Component.objects.values().get(pk=component.pk)
    lifecycle.transition(trip, request.pk, "excluded", expected_revision=1)
    lifecycle.reactivate(trip.owner, trip.pk, request.pk, expected_revision=1)
    second = queue(trip, request)
    with pytest.raises(ApiError):
        finish(trip, request, second, data=png(alpha=True))
    assert finish(trip, request, second).pk == component.pk
    assert Component.objects.values().get(pk=component.pk) == before
    assert set(ProductionRecord.objects.filter(component=component).values_list(
        "attempt_id", flat=True
    )) == {first.pk, second.pk}


def test_managed_request_status_cannot_be_set_without_event(trip):
    request = request_of(trip)
    queue(trip, request)
    for status in ("ready", "approved", "excluded"):
        with pytest.raises(DatabaseError), transaction.atomic():
            ComponentRequest.objects.filter(pk=request.pk).update(status=status)
    request.refresh_from_db()
    assert request.status == "queued"
