"""The catalog lifecycle, with no paid producers or rendering."""

from io import BytesIO
from threading import Barrier
from uuid import uuid4

import pytest
from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.db import DatabaseError, connection, transaction
from django.db.migrations.executor import MigrationExecutor
from PIL import Image

from tests.l1 import delete_trip
from tests.test_jobs_support import in_background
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

pytestmark = pytest.mark.django_db(transaction=True)


@pytest.fixture
def isolated_evidence_boundary(monkeypatch):
    """These database/identity tests use synthetic refs, not semantic facts.

    Keep their independent mutation, concurrency and storage pins at the
    lifecycle boundary. test_materialization_evidence exercises the real
    registered knowledge owner, including rejection of forged inputs.
    """
    monkeypatch.setattr(
        lifecycle,
        "_authenticate_evidence",
        lambda trip, request, origin, supplied_hashes, *, data=None: None,
    )


@pytest.fixture(autouse=True)
def _lifecycle_only(isolated_evidence_boundary):
    pass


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


def production_inputs(request):
    references = {
        request.subject_ref,
        request.scope_ref,
        *request.source_refs,
        *request.dependencies,
        *corpus.payload_refs(request.payload),
    } - {"funnel:trip_context"}
    return {
        "origin": {"V02": "photo_crop", "T01": "text"}.get(request.type, "document"),
        "production_version": "photo-v1",
        "configuration_hash": "d" * 64,
        "evidence_hashes": dict.fromkeys(references, "a" * 64),
    }


def enqueue(trip, request):
    return lifecycle.transition(
        trip,
        request.pk,
        "queued",
        expected_revision=request.revision.number,
        production_inputs=production_inputs(request),
    )


def queue(trip, request):
    lifecycle.transition(trip, request.pk, "approved", expected_revision=request.revision.number)
    return enqueue(trip, request)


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
        "expected_revision": request.revision.number,
        "data": png(),
        **production_inputs(request),
        "provenance_value": {"producer": "host"},
    }
    return lifecycle.complete(trip, request.pk, **(values | changes))


@pytest.mark.parametrize("before", STATES)
@pytest.mark.parametrize("after", STATES)
def test_complete_transition_matrix(trip, before, after):
    assert lifecycle.permits(before, after) == ((before, after) in PERMITTED)
    request = request_of(trip)
    if before == "approved":
        lifecycle.transition(trip, request.pk, "approved", expected_revision=1)
    elif before in ("queued", "ready", "failed"):
        attempt = queue(trip, request)
        if before == "ready":
            finish(trip, request, attempt)
        elif before == "failed":
            lifecycle.transition(
                trip, request.pk, "failed", expected_revision=1, attempt_id=attempt.pk
            )
    elif before == "excluded":
        lifecycle.transition(trip, request.pk, "excluded", expected_revision=1)
    count = request.events.count()
    if (before, after) not in PERMITTED or after == "ready" or before == "excluded":
        with pytest.raises(ApiError):
            lifecycle.transition(trip, request.pk, after, expected_revision=1)
        request.refresh_from_db()
        assert request.status == before
        assert request.events.count() == count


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
    second = enqueue(trip, request)
    with pytest.raises(ApiError):
        finish(trip, request, first)
    component = finish(trip, request, second)
    assert LifecycleEvent.objects.filter(pk=failure.pk, after="failed").exists()
    assert ProductionRecord.objects.get(component=component).attempt_id == second.pk
    lifecycle.transition(trip, request.pk, "excluded", expected_revision=1)
    replacement = lifecycle.replace_excluded(trip.owner, trip.pk, request.pk, expected_revision=1)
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
    evidence = production_inputs(request)["evidence_hashes"]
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
    second = enqueue(trip, request)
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
    assert set(
        ProductionRecord.objects.filter(component=component).values_list("attempt_id", flat=True)
    ) == {first.pk, second.pk}


def test_managed_request_status_cannot_be_set_without_event(trip):
    request = request_of(trip)
    queue(trip, request)
    for status in ("ready", "approved", "excluded"):
        with pytest.raises(DatabaseError), transaction.atomic():
            ComponentRequest.objects.filter(pk=request.pk).update(status=status)
    request.refresh_from_db()
    assert request.status == "queued"


def assert_refused(caught, state, constraint):
    assert caught.value.__cause__.sqlstate == state
    assert caught.value.__cause__.diag.constraint_name == constraint


def test_database_initial_state_and_event_chain(trip):
    request = request_of(trip)
    with pytest.raises(DatabaseError) as caught, transaction.atomic():
        ComponentRequest.objects.filter(pk=request.pk).update(status="approved")
    assert_refused(caught, "23514", "catalog_status_chain")
    with pytest.raises(DatabaseError) as caught, transaction.atomic():
        request_of(trip, status="ready")
    assert_refused(caught, "23514", "catalog_initial_state")
    with pytest.raises(DatabaseError) as caught, transaction.atomic():
        LifecycleEvent.objects.create(
            request=request, before="candidate", after="queued", sequence=1
        )
    assert_refused(caught, "23514", "catalog_event_chain")
    with pytest.raises(DatabaseError) as caught, transaction.atomic():
        LifecycleEvent.objects.create(
            request=request, before="candidate", after="approved", sequence=1
        )
    assert_refused(caught, "23514", "catalog_event_applied")
    assert not request.events.exists()


def test_history_deletion_and_foreign_attempt_refused(trip):
    request = request_of(trip)
    attempt = queue(trip, request)
    other = request_of(trip)
    other_attempt = queue(trip, other)
    # Both attempts are current and the supplied cache key matches the
    # foreign attempt. The only invalid relationship is its request owner.
    staged = Component.objects.create(
        request=other,
        type=other.type,
        role=other.role,
        subject_ref=other.subject_ref,
        origin="document",
        file_key="legacy.png",
        content_hash="a" * 64,
        provenance={},
        review_status="pending",
    )
    with pytest.raises(DatabaseError) as caught, transaction.atomic():
        ProductionRecord.objects.create(
            component=staged,
            attempt=attempt,
            cache_key=attempt.admitted_key,
            production_version="photo-v1",
            configuration_hash="d" * 64,
        )
    assert_refused(caught, "23514", "catalog_production_attempt")
    component = finish(trip, request, attempt)
    record = ProductionRecord.objects.get(component=component)
    assert record.cache_key == attempt.admitted_key
    with pytest.raises(DatabaseError) as caught, transaction.atomic():
        LifecycleEvent.objects.filter(pk=other_attempt.pk).delete()
    assert_refused(caught, "23001", "catalog_event_once")
    with pytest.raises(DatabaseError) as caught, transaction.atomic():
        ProductionRecord.objects.filter(pk=record.pk).delete()
    assert_refused(caught, "23001", "catalog_production_once")
    lifecycle.transition(trip, request.pk, "excluded", expected_revision=1)
    replacement = lifecycle.replace_excluded(trip.owner, trip.pk, request.pk, expected_revision=1)
    with pytest.raises(DatabaseError) as caught, transaction.atomic():
        Replacement.objects.filter(successor=replacement).delete()
    assert_refused(caught, "23001", "catalog_replacement_once")
    delete_trip(trip)
    assert not LifecycleEvent.objects.filter(pk=attempt.pk).exists()
    assert not ProductionRecord.objects.filter(pk=record.pk).exists()


@pytest.mark.parametrize("change", ["corpus", "payload", "configuration", "evidence", "version"])
def test_admitted_identity_refuses_stale_publication(trip, change):
    request = request_of(trip)
    inputs = production_inputs(request)
    alternative = f"asset:{uuid4()}"
    inputs["evidence_hashes"][alternative] = "a" * 64
    lifecycle.transition(trip, request.pk, "approved", expected_revision=1)
    attempt = lifecycle.transition(
        trip, request.pk, "queued", expected_revision=1, production_inputs=inputs
    )
    if change == "corpus":
        with transaction.atomic():
            trips.revision_in_force(trip)
            trip_corpus.changed(trip)
    elif change == "payload":
        ComponentRequest.objects.filter(pk=request.pk).update(payload={"asset_id": alternative})
    elif change == "configuration":
        inputs["configuration_hash"] = "e" * 64
    elif change == "version":
        inputs["production_version"] = "photo-v2"
    else:
        inputs["evidence_hashes"][request.subject_ref] = "b" * 64
    with pytest.raises(ApiError, match="admitted"):
        finish(trip, request, attempt, **inputs)
    request.refresh_from_db()
    assert request.status == "queued"
    assert not Component.objects.filter(request=request).exists()


def test_exact_database_types_and_origins(trip):
    with pytest.raises(DatabaseError) as caught, transaction.atomic():
        request_of(trip, kind="V99")
    assert_refused(caught, "23514", "catalog_request_exact_type")
    request = request_of(trip)
    values = {
        "request": request,
        "type": "V99",
        "role": request.role,
        "subject_ref": request.subject_ref,
        "origin": "document",
        "file_key": "legacy.png",
        "content_hash": "a" * 64,
        "provenance": {},
        "review_status": "pending",
    }
    with pytest.raises(DatabaseError) as caught, transaction.atomic():
        Component.objects.create(**values)
    assert_refused(caught, "23514", "catalog_component_type_origin")
    with pytest.raises(DatabaseError) as caught, transaction.atomic():
        Component.objects.create(**(values | {"type": "V01", "origin": "generated"}))
    assert_refused(caught, "23514", "catalog_component_type_origin")


def test_file_completion_refuses_outer_transaction(trip, private_media):
    request = request_of(trip)
    attempt = queue(trip, request)
    with transaction.atomic():
        with pytest.raises(ApiError, match="outer transaction"):
            finish(trip, request, attempt)
        transaction.set_rollback(True)
    request.refresh_from_db()
    assert request.status == "queued"
    assert not Component.objects.filter(request=request).exists()
    assert not list(private_media.rglob("*.png"))
    assert finish(trip, request, attempt).file_key


def test_concurrent_completion_publishes_one_file(trip, private_media):
    request = request_of(trip)
    attempt = queue(trip, request)
    barrier = Barrier(2)

    def publish():
        barrier.wait(timeout=5)
        return finish(trip, request, attempt)

    threads = [in_background(publish) for _ in range(2)]
    for thread in threads:
        thread.join(10)
        assert not thread.is_alive()
    outcomes = [thread.outcome for thread in threads]
    assert sum(isinstance(outcome, Component) for outcome in outcomes) == 1
    assert sum(isinstance(outcome, ApiError) for outcome in outcomes) == 1
    assert ProductionRecord.objects.filter(component__request=request).count() == 1
    assert len(list(private_media.rglob("*.png"))) == 1


@pytest.mark.parametrize("linked", ["queued", "successor"])
def test_history_and_lineage_freeze_request_ownership(trip, linked):
    predecessor = request_of(trip)
    attempt = queue(trip, predecessor)
    if linked == "successor":
        finish(trip, predecessor, attempt)
        lifecycle.transition(trip, predecessor.pk, "excluded", expected_revision=1)
        request = lifecycle.replace_excluded(
            trip.owner, trip.pk, predecessor.pk, expected_revision=1
        )
        assert not request.events.exists()
        assert not ProductionRecord.objects.filter(component__request=request).exists()
    else:
        request = predecessor
        assert request.events.filter(pk=attempt.pk).exists()
    foreign = trips.create_trip(
        get_user_model().objects.create_user("other-owner"), language="ru", consent=True
    )
    foreign_revision = trips.revision_in_force(foreign)
    original_revision = request.revision
    later_revision = trip.revisions.create(
        number=original_revision.number + 1,
        reason=original_revision.reason,
        limits=original_revision.limits,
    )
    for fields in (
        {"trip_id": foreign.pk},
        {"revision_id": later_revision.pk},
        {"trip_id": foreign.pk, "revision_id": foreign_revision.pk},
    ):
        with pytest.raises(DatabaseError) as caught, transaction.atomic():
            ComponentRequest.objects.filter(pk=request.pk).update(**fields)
        assert_refused(caught, "23001", "catalog_request_ownership")
        request.refresh_from_db()
        assert request.trip_id == trip.pk
        assert request.revision_id == original_revision.pk
    if linked == "successor":
        assert Replacement.objects.filter(predecessor=predecessor, successor=request).exists()
    else:
        assert request.events.filter(pk=attempt.pk).exists()


def test_legacy_queued_recovery_without_fabricated_admission(trip):
    # Exercise an actual row that predates the event-chain enforcement.
    try:
        call_command("migrate", "catalog", "0002_lifecycle", verbosity=0)
        request = request_of(trip, status="queued")
    finally:
        call_command("migrate", "catalog", "0004_lineage_ownership", verbosity=0)
    request.refresh_from_db()
    assert request.status == "queued" and not request.events.exists()
    assert not ProductionRecord.objects.filter(component__request=request).exists()
    with pytest.raises(ApiError):
        lifecycle.transition(trip, request.pk, "failed", expected_revision=1)
    with pytest.raises(ApiError):
        lifecycle.transition(trip, request.pk, "ready", expected_revision=1)
    with pytest.raises(ApiError):
        lifecycle.transition(trip, request.pk, "excluded", expected_revision=1, attempt_id=uuid4())
    assert not request.events.exists()
    event = lifecycle.transition(trip, request.pk, "excluded", expected_revision=1)
    request.refresh_from_db()
    assert request.status == "excluded"
    assert (event.sequence, event.before, event.after) == (1, "queued", "excluded")
    assert event.attempt_id is None and event.admitted_key is None
    assert not ProductionRecord.objects.filter(component__request=request).exists()
    lifecycle.reactivate(trip.owner, trip.pk, request.pk, expected_revision=1)
    request.refresh_from_db()
    assert request.status == "candidate"
    attempt = queue(trip, request)
    assert attempt.admitted_key
    component = finish(trip, request, attempt)
    assert ProductionRecord.objects.get(component=component).attempt_id == attempt.pk
    request.refresh_from_db()
    assert request.status == "ready"
    executor = MigrationExecutor(connection)
    assert executor.migration_plan(executor.loader.graph.leaf_nodes()) == []
