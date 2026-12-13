"""Durable local production: real originals, real lifecycle and job acquisition."""

import json
import multiprocessing
import os
from dataclasses import replace
from datetime import timedelta
from hashlib import sha256
from io import BytesIO
from pathlib import Path
from threading import Event

import pytest
from django.conf import settings
from django.core.management import call_command
from django.db import DatabaseError, transaction
from django.utils import timezone
from PIL import Image, ImageDraw

from tests.l2 import paid_calls_outside_a_transaction as paid_calls_outside_a_transaction
from tests.l2 import runs_the_handler
from tests.test_artwork_segmentation import abandon_exchange
from tests.test_artwork_segmentation import approved as approved
from tests.test_catalog_reachability import assert_report_only, by_type, read_without_writes
from tests.test_interview_kit import Book
from tests.test_interview_kit import book as book
from tests.test_interview_kit import models_in_settings as models_in_settings
from tests.test_jobs_support import in_background
from tests.test_l5_manuscript import checkpointed
from tests.test_l5_plan_persistence import prepared as prepared
from tests.test_l5_plan_persistence import ready
from tests.test_materialization_evidence import make, ref
from travelbook.artwork import recovery, segmentation, services, verification
from travelbook.catalog import lifecycle
from travelbook.catalog.models import (
    Component,
    ComponentRequest,
    LifecycleEvent,
    ProductionRecord,
    ProductionVerification,
)
from travelbook.core.errors import ApiError
from travelbook.core.storage import LocalStorage
from travelbook.editorial import manuscripts, plans, snapshot
from travelbook.gateway import runtime, transport
from travelbook.gateway.models import BudgetDecision, BudgetLedger, CallPlace, ModelCall
from travelbook.jobs import runner
from travelbook.jobs import services as jobs
from travelbook.jobs.models import Job
from travelbook.knowledge import services as knowledge
from travelbook.knowledge.models import Evidence, ObjectCandidate
from travelbook.trips import corpus as trip_corpus
from travelbook.trips import services as trips

pytestmark = [pytest.mark.django_db(transaction=True), runs_the_handler]


def claim(trip, request, size=(240, 160), *, version="synthetic", model=None, backend=None):
    payload = services.production_payload(
        trip, request.pk, trip.current_revision, size, model=model, backend=backend
    )
    row = Job.objects.create(
        trip=trip,
        revision=trip.current_revision,
        operation=services.OPERATION,
        input_hash=jobs.input_hash(payload),
        config_version=version,
        payload=payload,
        max_attempts=3,
    )
    job = runner.claim(row.pk, "artwork-test")
    assert job is not None
    return job


def approve(trip, request):
    lifecycle.transition(trip, request.pk, "approved", expected_revision=trip.current_revision)
    request.refresh_from_db()
    return request


@pytest.fixture
def local_job(book):
    asset = book.uploads[0]
    request = approve(
        book.trip, make(book, "V01", "hero", asset, asset, [asset], {"asset_id": asset})
    )
    return claim(book.trip, request)


def request_id(job):
    return job.payload["request_id"]


def record(job):
    return ProductionVerification.objects.get(request_id=request_id(job))


def current(job, *, review=True):
    with transaction.atomic():
        return lifecycle.current_production(
            job.trip,
            "request",
            request_id(job),
            lambda request, origin, data, **kw: knowledge._materialization_evidence(
                job.trip, request, origin, data=data, **kw
            ),
            require_review=review,
        )


def test_durable_verification_and_authenticated_duplicate(local_job):
    job = local_job
    before = Evidence.objects.count()
    generation = trip_corpus.generation(job.trip)
    proposal = services.prepare(job)
    attempt = services.admit(job, proposal)
    saved = record(job)
    assert saved.admitted_key == attempt.admitted_key
    assert saved.request_id == ComponentRequest.objects.get(pk=request_id(job)).pk
    assert saved.revision.number == job.revision
    assert saved.corpus_generation == generation
    assert saved.source_hashes[0]["asset_ref"] == proposal.manifest["sources"][0]["asset_ref"]
    assert saved.output_hash == sha256(proposal.data).hexdigest()
    fields = ProductionVerification.objects.filter(pk=saved.pk).values().get()
    fields.pop("id")
    fields.pop("verified_at")
    with pytest.raises(DatabaseError), transaction.atomic():
        ProductionVerification.objects.create(**fields)
    old_revision = job.trip.revisions.order_by("number").first()
    assert old_revision.pk != saved.revision_id
    with pytest.raises(DatabaseError), transaction.atomic():
        ProductionVerification.objects.create(**(fields | {"revision_id": old_revision.pk}))
    component = services.complete(job, proposal, attempt)
    assert component.review_status == "pending"
    assert component.content_hash == saved.output_hash
    assert current(job)[1]["content_hash"] == component.content_hash
    count = LifecycleEvent.objects.count()
    assert services.produce(job).pk == component.pk
    assert LifecycleEvent.objects.count() == count
    assert ProductionRecord.objects.filter(component=component).count() == 1
    assert ProductionVerification.objects.filter(request_id=request_id(job)).count() == 1
    assert Evidence.objects.count() == before
    assert trip_corpus.generation(job.trip) == generation
    with pytest.raises(DatabaseError), transaction.atomic():
        ProductionVerification.objects.filter(pk=saved.pk).update(output_hash="0" * 64)
    with pytest.raises(DatabaseError), transaction.atomic():
        ProductionVerification.objects.filter(pk=saved.pk).delete()
    changed = claim(job.trip, component.request, (120, 80), version="changed")
    with pytest.raises(ApiError):
        services.produce(changed)
    component.refresh_from_db()
    assert component.content_hash == saved.output_hash
    lifecycle.transition(job.trip, request_id(job), "excluded", expected_revision=job.revision)
    successor = lifecycle.replace_excluded(
        job.trip.owner, job.trip.pk, request_id(job), expected_revision=job.revision
    )
    successor = approve(job.trip, successor)
    replacement = services.produce(claim(job.trip, successor, (120, 80)))
    assert replacement.pk != component.pk and replacement.file_key != component.file_key
    assert Component.objects.get(pk=component.pk).content_hash == saved.output_hash


def test_verifier_reconstructs_not_self_reported_manifest(local_job):
    proposal = services.prepare(local_job)
    forged = replace(proposal, data=b"not the authorized raster")
    with pytest.raises(ApiError):
        services.admit(local_job, forged)
    altered = dict(proposal.manifest)
    altered["representation"] = "invented"
    with pytest.raises(ApiError):
        services.admit(local_job, replace(proposal, manifest=altered))
    assert not ProductionVerification.objects.filter(request_id=request_id(local_job)).exists()
    assert ComponentRequest.objects.get(pk=request_id(local_job)).status == "approved"


@pytest.mark.parametrize("when", ["admission", "completion"])
def test_acquisition_expiry_fences_both_writes(local_job, monkeypatch, when):
    job = local_job
    proposal = services.prepare(job)
    attempt = services.admit(job, proposal) if when == "completion" else None
    # The transaction must hold the actual job lock BEFORE the request lock.
    # Fail the final recheck, after the write, to require rollback.
    monkeypatch.setattr(jobs, "lease_is_ours", lambda job: False)
    with pytest.raises(ApiError):
        if attempt is None:
            services.admit(job, proposal)
        else:
            services.complete(job, proposal, attempt)
    request = ComponentRequest.objects.get(pk=request_id(job))
    assert request.status == ("queued" if attempt else "approved")
    assert not Component.objects.filter(request=request).exists()
    assert ProductionVerification.objects.filter(request=request).count() == bool(attempt)


def test_stale_original_and_corpus_refuse_publication_and_reuse(local_job):
    job = local_job
    proposal = services.prepare(job)
    attempt = services.admit(job, proposal)
    row = job.trip.assets.get(pk=proposal.manifest["sources"][0]["asset_ref"].split(":")[1])
    storage = LocalStorage(settings.MEDIA_ROOT_PRIVATE)
    with storage.open(row.original_key) as original:
        data = original.read()
    path = storage.root / row.original_key
    try:
        path.write_bytes(b"tampered")
        with pytest.raises(ApiError):
            services.complete(job, proposal, attempt)
    finally:
        path.write_bytes(data)
    component = services.complete(job, proposal, attempt)
    with transaction.atomic():
        trips.revision_in_force(job.trip)
        trip_corpus.changed(job.trip)
    with pytest.raises(ApiError):
        services.produce(job)
    assert Component.objects.get(pk=component.pk).content_hash == record(job).output_hash


def test_interrupted_attempt_recovers_same_immutable_verification(local_job):
    job = local_job
    proposal = services.prepare(job)
    first = services.admit(job, proposal)
    saved = record(job)
    assert services.admit(job, services.prepare(job)).pk == first.pk
    lifecycle.transition(
        job.trip, request_id(job), "failed", expected_revision=job.revision, attempt_id=first.pk
    )
    second = services.admit(job, services.prepare(job))
    assert first.pk != second.pk and first.admitted_key == second.admitted_key
    assert record(job).pk == saved.pk
    with pytest.raises(ApiError):
        services.complete(job, proposal, first)
    assert services.complete(job, proposal, second).content_hash == saved.output_hash


def test_crash_orphan_and_historical_file_recovery(local_job, monkeypatch):
    job = local_job
    proposal = services.prepare(job)
    attempt = services.admit(job, proposal)

    def crash(**kwargs):
        raise KeyboardInterrupt("synthetic crash after file creation")

    with monkeypatch.context() as patch:
        patch.setattr(lifecycle.Component.objects, "create", crash)
        with pytest.raises(KeyboardInterrupt):
            services.complete(job, proposal, attempt)
    assert not Component.objects.filter(request_id=request_id(job)).exists()
    directory = Path(settings.MEDIA_ROOT_PRIVATE) / str(job.trip_id) / "art"
    stranded = list(directory.iterdir())
    assert len(stranded) == 1
    component = services.complete(job, proposal, attempt)
    lifecycle.transition(job.trip, request_id(job), "excluded", expected_revision=job.revision)
    # A legacy/historical component remains a live reference to its private file.
    partial = directory / ".part-synthetic"
    partial.write_bytes(b"partial")
    now = timezone.now() + timedelta(days=2)
    assert recovery.reconcile_trip(job.trip, now=now) == 2
    assert not stranded[0].exists() and not partial.exists()
    assert (Path(settings.MEDIA_ROOT_PRIVATE) / component.file_key).is_file()
    assert Component.objects.get(pk=component.pk).file_key == component.file_key


def test_reconciler_serializes_with_publication(local_job, monkeypatch):
    job = local_job
    proposal = services.prepare(job)
    attempt = services.admit(job, proposal)
    saved = Event()
    release = Event()
    real = LocalStorage.save

    def held(storage, *args, **kwargs):
        key = real(storage, *args, **kwargs)
        saved.set()
        assert release.wait(10)
        return key

    monkeypatch.setattr(LocalStorage, "save", held)
    worker = in_background(lambda: services.complete(job, proposal, attempt))
    assert saved.wait(10)
    # A separate thread starts a recovery pass while the file is uncommitted.
    cleaner_trip = trips.recovery_trip(job.trip.pk)
    entered = Event()
    finished = Event()
    real_lock = trips.revision_in_force

    def observed_lock(trip, **kwargs):
        if trip is cleaner_trip:
            entered.set()
        return real_lock(trip, **kwargs)

    monkeypatch.setattr(trips, "revision_in_force", observed_lock)

    def clean():
        try:
            return recovery.reconcile_trip(cleaner_trip, now=timezone.now() + timedelta(days=2))
        finally:
            finished.set()

    cleaner = in_background(clean)
    try:
        assert entered.wait(10)
        assert not finished.wait(0.2)
    finally:
        release.set()
        worker.join(10)
        cleaner.join(10)
    assert not worker.is_alive() and not cleaner.is_alive()
    assert isinstance(worker.outcome, Component), worker.outcome
    assert cleaner.outcome == 0
    assert LocalStorage(settings.MEDIA_ROOT_PRIVATE).exists(worker.outcome.file_key)


def test_populated_migration_round_trip_refuses_missing_new_verification(local_job):
    component = services.produce(local_job)
    before = Component.objects.values().get(pk=component.pk)
    history = ProductionRecord.objects.values().get(component=component)
    try:
        call_command("migrate", "catalog", "0004_lineage_ownership", verbosity=0)
        assert Component.objects.values().get(pk=component.pk) == before
        assert ProductionRecord.objects.values().get(component=component) == history
    finally:
        call_command("migrate", "catalog", "0005_production_verification", verbosity=0)
    assert not ProductionVerification.objects.filter(request=component.request).exists()
    with pytest.raises(ApiError):
        current(local_job)
    with pytest.raises(ApiError):
        services.produce(local_job)


def test_production_preserves_upstream_snapshot_plan_manuscript_without_spend(
    prepared, settings, monkeypatch
):
    calls = []

    def never(*args, **kwargs):
        calls.append("transport")
        pytest.fail("local production invoked a gateway")

    monkeypatch.setattr(runtime, "default_completer", never)
    monkeypatch.setattr(transport.RunwareTransport, "complete", never)
    monkeypatch.setattr(transport.FixtureTransport, "complete", never)
    # Execution mode is part of both editorial identities. Publish the
    # scripted upstream results in the same mode used for local production.
    settings.LLM_MODE = "live"
    trip, kept, _ = prepared
    plan_job, identity, _ = ready(prepared)
    plan = plans.apply_checkpoint(plan_job, identity)
    writing, identity, _ = checkpointed((trip, kept, plan))
    manuscript = manuscripts.publish(writing, identity)
    selected = plan.document["units"][1]["visual_request_refs"][0]
    request = approve(trip, ComponentRequest.objects.get(pk=selected.split(":")[1]))
    job = claim(trip, request)
    assert snapshot.current(trip).pk == kept.pk
    assert plans.current(trip).pk == plan.pk
    assert manuscripts.current(trip).pk == manuscript.pk
    models = (ModelCall, BudgetLedger, CallPlace, BudgetDecision, Evidence)
    before = [list(model.objects.order_by("pk").values()) for model in models]
    assert services.produce(job).content_hash
    assert services.produce(job).content_hash
    assert calls == []
    assert [list(model.objects.order_by("pk").values()) for model in models] == before
    assert snapshot.current(trip).pk == kept.pk
    assert plans.current(trip).pk == plan.pk
    assert manuscripts.current(trip).pk == manuscript.pk


def mask_backend(image, bbox, constraints, weights):
    from travelbook.artwork import photos

    x0, y0, x1, y1 = photos.pixel_box(bbox, image.size)
    with Image.new("L", image.size, 0) as mask:
        ImageDraw.Draw(mask).ellipse((x0, y0, x1 - 1, y1 - 1), fill=255)
        out = BytesIO()
        mask.save(out, "PNG")
        return out.getvalue()


@pytest.fixture
def cutout_job(book, approved, monkeypatch):
    asset = book.uploads[0]
    obj = ObjectCandidate.objects.filter(trip=book.trip, asset_ref=asset).first()
    request = approve(
        book.trip,
        make(
            book,
            "V02",
            "detail",
            ref("object", obj),
            asset,
            [asset],
            {"asset_id": asset, "object_ref": ref("object", obj)},
        ),
    )
    row = book.photos_of()[asset]
    model, backend = approved
    backend = replace(backend, infer=mask_backend)
    job = claim(book.trip, request, (row.width, row.height), model=model, backend=backend)
    # The isolation/real-worker tests cover the actual subprocess. Here drive
    # the durable verifier, including independent reconstruction of the mask.
    monkeypatch.setattr(
        segmentation,
        "_run_isolated",
        lambda image, bbox, constraints, model, backend, *args: backend.infer(
            image, bbox, constraints, b"synthetic"
        ),
    )
    return job, model, backend


def test_cutout_mask_binding_hidden_pixels_and_owner_review(book, cutout_job):
    job, model, backend = cutout_job
    request = ComponentRequest.objects.get(pk=request_id(job))
    obj = ObjectCandidate.objects.get(pk=request.payload["object_ref"].split(":")[1])
    proposal = services.prepare(job, model=model, backend=backend)
    for mask in (None, b"substituted"):
        with pytest.raises(ApiError):
            services.admit(job, replace(proposal, mask_data=mask), model=model, backend=backend)
    attempt = services.admit(job, proposal, model=model, backend=backend)
    component = services.complete(job, proposal, attempt)
    proof = record(job)
    assert proof.mask_hash == sha256(proposal.mask_data).hexdigest()
    assert proof.manifest["bbox"] == [obj.bbox_xmin, obj.bbox_ymin, obj.bbox_xmax, obj.bbox_ymax]
    assert proof.manifest["constraints"]
    assert services.review_mask(book.trip.owner, book.trip.pk, request.pk) == proposal.mask_data
    with pytest.raises(ApiError):
        current(job)
    with (
        LocalStorage(settings.MEDIA_ROOT_PRIVATE).open(component.file_key) as stream,
        Image.open(stream) as image,
    ):
        assert image.mode == "RGBA"
        assert image.getpixel((0, 0)) == (0, 0, 0, 0)
    services.review_cutout(
        book.trip.owner,
        book.trip.pk,
        request.pk,
        expected_revision=job.revision,
        mask_hash=proof.mask_hash,
        accepted=True,
    )
    assert current(job)[1]["content_hash"] == component.content_hash


@pytest.mark.parametrize("changed_input", ["model", "weights"])
def test_cutout_reuse_requires_exact_configuration(cutout_job, changed_input):
    job, model, backend = cutout_job
    component = services.produce(job, model=model, backend=backend)
    assert job.payload["configuration_hash"] == record(job).configuration_hash
    assert services.produce(job, model=model, backend=backend).pk == component.pk
    if changed_input == "model":
        other = replace(model, model_version="2")
    else:
        weights = b"other synthetic weights"
        (model.cache_root / "other.weights").write_bytes(weights)
        other = replace(
            model, weight_name="other.weights", weight_sha256=sha256(weights).hexdigest()
        )
    with pytest.raises(ApiError):
        services.produce(job, model=other, backend=backend)
    request = ComponentRequest.objects.get(pk=request_id(job))
    changed = claim(
        job.trip, request, tuple(job.payload["target_pixels"]), model=other, backend=backend
    )
    assert changed.payload["configuration_hash"] != job.payload["configuration_hash"]
    with pytest.raises(ApiError):
        services.produce(changed, model=other, backend=backend)
    assert Component.objects.get(request=request).pk == component.pk


@pytest.mark.parametrize("failed", [False, True])
def test_interrupted_cutout_recovers_pinned_mask(cutout_job, monkeypatch, failed):
    job, model, backend = cutout_job
    proposal = services.prepare(job, model=model, backend=backend)
    attempt = services.admit(job, proposal, model=model, backend=backend)
    proof = record(job)
    if failed:
        lifecycle.transition(
            job.trip,
            request_id(job),
            "failed",
            expected_revision=job.revision,
            attempt_id=attempt.pk,
        )

    def never(*args, **kwargs):
        pytest.fail("Recovery requested fresh segmentation inference")

    monkeypatch.setattr(segmentation, "_run_isolated", never)
    component = services.produce(job, model=model, backend=backend)
    assert record(job).pk == proof.pk
    assert record(job).mask_data == proposal.mask_data
    assert component.content_hash == proof.output_hash
    assert component.review_status == "pending"


def test_abandoned_segmentation_exchange_recovery(book, settings):
    assert segmentation._isolation_supported()
    directory = segmentation.exchange_parent(settings.MEDIA_ROOT_PRIVATE, book.trip.pk, create=True)
    context = multiprocessing.get_context("spawn")
    ready, release, finished = (context.Event() for _ in range(3))
    parent = context.Process(target=abandon_exchange, args=(directory, ready, release, finished))
    parent.start()
    try:
        assert ready.wait(15)
        parent.join(15)
        assert parent.exitcode == 0
        [exchange] = list(directory.iterdir())
        assert (exchange / "source.png").is_file()
        assert recovery.reconcile_trip(book.trip) == 0
        aged = timezone.now() + timedelta(days=2)
        # The parent is dead, but its child still holds the exchange.
        assert recovery.reconcile_trip(book.trip, now=aged) == 0
        assert (exchange / "source.png").is_file()
        release.set()
        assert finished.wait(15)
        assert recovery.reconcile_trip(book.trip) == 0
        assert recovery.reconcile_trip(book.trip, now=aged, batch=1) == 1
        assert not exchange.exists()
    finally:
        release.set()
        if parent.is_alive():
            parent.kill()
        parent.join(15)
        parent.close()


def test_produced_photo_reachable_but_unconfigured_cutout_unavailable(
    book, local_job, client, monkeypatch
):
    component = services.produce(local_job)
    asset = book.uploads[0]
    obj = ObjectCandidate.objects.filter(trip=book.trip, asset_ref=asset).first()
    cutout = approve(
        book.trip,
        make(
            book,
            "V02",
            "detail",
            ref("object", obj),
            asset,
            [asset],
            {"asset_id": asset, "object_ref": ref("object", obj)},
        ),
    )

    def never(*args, **kwargs):
        pytest.fail("Reachability invoked raster preparation")

    monkeypatch.setattr(verification, "prepare", never)
    monkeypatch.setattr(segmentation, "segment", never)
    client.force_login(book.trip.owner)
    report = read_without_writes(client, book.trip)
    assert_report_only(report)
    types = by_type(report)
    assert types["V01"]["status"] == "supported"
    route = next(r for r in types["V01"]["routes"] if r["origin"] == component.origin)
    assert route["configured"]
    assert ref("request", component.request) in route["evidence_request_refs"]
    assert route["recorded_content"]["with_production_history"] == 1
    assert types["V02"]["current_request_count"] >= 1
    assert types["V02"]["status"] == "unavailable"
    assert not types["V02"]["routes"][0]["configured"]
    assert cutout.status == "approved"


@pytest.mark.parametrize("dependency_kind", ["request", "component"])
def test_dependency_authenticates_new_proof_and_actual_file(book, dependency_kind):
    asset = book.uploads[0]
    parent = approve(
        book.trip, make(book, "V01", "hero", asset, asset, [asset], {"asset_id": asset})
    )
    job = claim(book.trip, parent)
    component = services.produce(job)
    dependency = ref(dependency_kind, parent if dependency_kind == "request" else component)
    downstream = make(
        book, "V01", "hero", asset, asset, [asset], {"asset_id": asset}, dependencies=(dependency,)
    )

    def hashes():
        return knowledge.materialization_evidence(
            book.trip, downstream.pk, "document", expected_revision=job.revision
        )

    assert dependency in hashes()
    storage = LocalStorage(settings.MEDIA_ROOT_PRIVATE)
    storage.delete(component.file_key)
    with pytest.raises(ApiError):
        hashes()


@pytest.mark.parametrize("kind", ["V06", "V07", "V10", "V12"])
def test_other_local_producers_survive_durable_verifier(book, kind, client, monkeypatch):
    asset = book.uploads[0]
    row = book.photos_of()[asset]
    if kind == "V06":
        topic = ref("topic", book.topics[0])
        request = make(
            book,
            kind,
            "header_art",
            topic,
            topic,
            book.uploads,
            {"topic_ref": topic, "asset_ids": book.uploads, "description": "Photos"},
        )
        size = (248, 120)
    elif kind == "V07":
        request = make(book, kind, "hero", asset, asset, [asset], {"asset_id": asset})
        size = (240, 80)
    elif kind == "V10":
        obj = ObjectCandidate.objects.filter(trip=book.trip, asset_ref=asset).first()
        anchor = ref("object", obj)
        request = make(
            book, kind, "detail", anchor, asset, [asset], {"asset_id": asset, "object_ref": anchor}
        )
        size = (80, 80)
    else:
        request = make(
            book, kind, "artifact", asset, asset, [asset], {"asset_id": asset, "object_ref": None}
        )
        for facts in (
            {"kind": "verified_artifact", "rights_confirmed": True},
            {"kind": "verified_artifact_legibility", "minimum_content_pixels": [240, 160]},
        ):
            knowledge.append_evidence(
                book.trip,
                source_ref=asset,
                target_ref=ref("request", request),
                status="verified",
                provenance_value={"producer": "host"},
                original_data={
                    "asset_ref": asset,
                    "object_ref": None,
                    "content_hash": row.content_hash,
                    **facts,
                },
            )
        size = (240, 160)
    job = claim(book.trip, approve(book.trip, request), size)
    component = services.produce(job)
    proof = record(job)
    assert proof.manifest["type"] == kind
    assert (
        proof.manifest["representation"]
        == {"V06": "montage", "V07": "photo", "V10": "detail", "V12": "artifact"}[kind]
    )
    assert current(job)[1]["content_hash"] == component.content_hash

    def never(*args, **kwargs):
        pytest.fail("Reachability invoked raster preparation")

    monkeypatch.setattr(verification, "prepare", never)
    client.force_login(book.trip.owner)
    report = read_without_writes(client, book.trip)
    assert_report_only(report)
    entry = by_type(report)[kind]
    assert entry["status"] == "supported"
    route = next(r for r in entry["routes"] if r["origin"] == component.origin)
    assert route["configured"]
    assert ref("request", component.request) in route["evidence_request_refs"]
    assert route["recorded_content"]["with_production_history"] == 1


def test_generate_synthetic_production_examples(trip, approved, tmp_path, monkeypatch):
    """Export only bytes that passed the actual durable local production path."""
    names = ("landscape.jpg", "portrait.png", "rotated.webp")
    book = Book(trip).begin(None, *names)
    jpeg, png, webp = book.uploads
    rows = book.photos_of()
    fixture_dir = Path(__file__).parent / "fixtures" / "photos"
    aliases = dict(zip(book.uploads, names, strict=True))
    obj = ObjectCandidate.objects.filter(trip=trip, asset_ref=jpeg).first()
    anchor = ref("object", obj)
    topic = ref("topic", book.topics[0])

    def request(kind, role, subject, scope, sources, payload):
        return approve(trip, make(book, kind, role, subject, scope, sources, payload))

    cases = []
    for label, asset in (("jpeg", jpeg), ("png", png), ("webp", webp)):
        hero = request("V01", "hero", asset, asset, [asset], {"asset_id": asset})
        cases.append((f"v01-{label}", hero, (240, 160)))
    cutout = request(
        "V02", "detail", anchor, jpeg, [jpeg], {"asset_id": jpeg, "object_ref": anchor}
    )
    cases.append(("v02", cutout, (rows[jpeg].width, rows[jpeg].height)))
    montage = request(
        "V06",
        "header_art",
        topic,
        topic,
        book.uploads,
        {"topic_ref": topic, "asset_ids": book.uploads, "description": "Synthetic photos"},
    )
    cases.append(("v06", montage, (368, 248)))
    strip = request("V07", "hero", webp, webp, [webp], {"asset_id": webp})
    cases.append(("v07", strip, (240, 80)))
    detail = request(
        "V10", "detail", anchor, jpeg, [jpeg], {"asset_id": jpeg, "object_ref": anchor}
    )
    cases.append(("v10", detail, (80, 80)))
    artifact = request(
        "V12", "artifact", jpeg, jpeg, [jpeg], {"asset_id": jpeg, "object_ref": None}
    )
    for facts in (
        {"kind": "verified_artifact", "rights_confirmed": True},
        {"kind": "verified_artifact_legibility", "minimum_content_pixels": [240, 160]},
    ):
        knowledge.append_evidence(
            trip,
            source_ref=jpeg,
            target_ref=ref("request", artifact),
            status="verified",
            provenance_value={"producer": "host"},
            original_data={
                "asset_ref": jpeg,
                "object_ref": None,
                "content_hash": rows[jpeg].content_hash,
                **facts,
            },
        )
    cases.append(("v12", artifact, (240, 160)))

    # The V02 demonstration uses the same synthetic mask stand-in as the
    # durable verifier tests. It is not a real model or isolation certificate.
    model, backend = approved
    backend = replace(backend, infer=mask_backend)
    monkeypatch.setattr(
        segmentation,
        "_run_isolated",
        lambda image, bbox, constraints, model, backend, *args: backend.infer(
            image, bbox, constraints, b"synthetic"
        ),
    )

    def never(*args, **kwargs):
        pytest.fail("The synthetic examples invoked a gateway")

    monkeypatch.setattr(runtime, "default_completer", never)
    monkeypatch.setattr(transport.RunwareTransport, "complete", never)
    monkeypatch.setattr(transport.FixtureTransport, "complete", never)
    models = (ModelCall, BudgetLedger, CallPlace, BudgetDecision, Evidence)
    before = [list(table.objects.order_by("pk").values()) for table in models]
    generation = trip_corpus.generation(trip)
    storage = LocalStorage(settings.MEDIA_ROOT_PRIVATE)
    source_formats = {}
    for asset, name in aliases.items():
        row = rows[asset]
        with storage.open(row.original_key) as original:
            data = original.read()
        assert data == (fixture_dir / name).read_bytes()
        assert sha256(data).hexdigest() == row.content_hash
        with Image.open(BytesIO(data)) as original:
            source_formats[asset] = original.format
    assert set(source_formats.values()) == {"JPEG", "PNG", "WEBP"}

    # Private inputs/weights stay in pytest's private temporary storage
    # (weights must be outside the checkout). Only synthetic export is opt-in.
    directory = tmp_path / "pr-20-examples"
    if os.environ.get("TRAVELBOOK_EXPORT_PR20_EXAMPLES") == "1":
        directory = Path(__file__).resolve().parents[1] / "var" / "pr-20-examples"
    directory.mkdir(parents=True, exist_ok=True)
    representations = {
        "V01": "photo",
        "V02": "cutout",
        "V06": "montage",
        "V07": "photo",
        "V10": "detail",
        "V12": "artifact",
    }
    exported = set()
    for label, row, size in cases:
        options = {"model": model, "backend": backend} if row.type == "V02" else {}
        job = claim(trip, row, size, **options)
        component = services.produce(job, **options)
        proof = record(job)
        with storage.open(component.file_key) as output:
            data = output.read()
        assert sha256(data).hexdigest() == component.content_hash == proof.output_hash
        assert proof.configuration_hash == job.payload["configuration_hash"]
        assert proof.corpus_generation == generation
        assert current(job, review=False)[1]["content_hash"] == proof.output_hash
        manifest = proof.manifest
        assert manifest["type"] == row.type
        assert manifest["representation"] == representations[row.type]
        assert manifest["target_pixels"] == list(size)
        assert proof.source_hashes == manifest["sources"]
        expected = row.payload["asset_ids"] if row.type == "V06" else [row.payload["asset_id"]]
        assert [source["asset_ref"] for source in manifest["sources"]] == expected
        with Image.open(BytesIO(data)) as rendered:
            assert rendered.format == "PNG"
            assert rendered.size == size
            assert rendered.mode == ("RGBA" if row.type == "V02" else "RGB")
            assert not rendered.getexif()

        sources, cells = [], []
        for source, cell in zip(manifest["sources"], manifest["cells"], strict=True):
            asset = source["asset_ref"]
            original = rows[asset]
            assert cell["source_ref"] == asset
            assert source["original_hash"] == cell["original_hash"] == original.content_hash
            with storage.open(original.proxy_key) as proxy:
                assert (
                    source["proxy_hash"] == cell["proxy_hash"] == sha256(proxy.read()).hexdigest()
                )
            assert source["oriented_size"] == cell["source_dimensions"]
            sources.append(
                {
                    "fixture": f"tests/fixtures/photos/{aliases[asset]}",
                    "format": source_formats[asset],
                    "original_hash": source["original_hash"],
                    "proxy_hash": source["proxy_hash"],
                    "oriented_size": source["oriented_size"],
                }
            )
            cells.append(
                {key: value for key, value in cell.items() if key != "source_ref"}
                | {"source_fixture": aliases[asset]}
            )
        basename = f"synthetic-{label}"
        output_name = f"{basename}.png"
        sanitized = {
            "label": "SYNTHETIC TEST ONLY",
            "output": output_name,
            "output_hash": proof.output_hash,
            "configuration_hash": proof.configuration_hash,
            "production_version": proof.production_version,
            "verifier_version": proof.verifier_version,
            "type": row.type,
            "origin": component.origin,
            "representation": manifest["representation"],
            "target_pixels": manifest["target_pixels"],
            "geometry": manifest["geometry"],
            "constraints": manifest["constraints"],
            "bbox": manifest["bbox"],
            "anchor": "synthetic-object" if manifest["anchor_ref"] else None,
            "requested_anchor": "synthetic-object" if manifest["requested_anchor"] else None,
            "sources": sources,
            "cells": cells,
            "review_status": component.review_status,
        }
        if row.type == "V12":
            permissions = manifest["permissions"]
            assert permissions["content_hash"] == rows[jpeg].content_hash
            sanitized["permissions"] = {
                "original_hash": permissions["content_hash"],
                "minimum_content_pixels": permissions["minimum_content_pixels"],
                "evidence_hash": permissions["evidence_hash"],
                "synthetic_rights_confirmed": True,
            }
        if row.type == "V02":
            assert component.review_status == "pending"
            mask = services.review_mask(trip.owner, trip.pk, row.pk)
            assert sha256(mask).hexdigest() == proof.mask_hash == manifest["mask_hash"]
            assert mask == bytes(proof.mask_data)
            mask_name = f"{basename}-mask.png"
            (directory / mask_name).write_bytes(mask)
            assert sha256((directory / mask_name).read_bytes()).hexdigest() == proof.mask_hash
            exported.add(mask_name)
            sanitized.update(
                {
                    "mask": mask_name,
                    "mask_hash": proof.mask_hash,
                    "source_pixel_hash": manifest["source_pixel_hash"],
                    "model": manifest["model"],
                    "review_required": True,
                    "inference": "synthetic mask stand-in; isolated worker bypassed for example",
                }
            )
        # No private paths, database references, owner IDs or raw evidence.
        encoded = json.dumps(sanitized, indent=2, sort_keys=True) + "\n"
        assert all(asset not in encoded for asset in aliases)
        assert all(value not in encoded for value in (str(trip.pk), str(row.pk), anchor))
        (directory / output_name).write_bytes(data)
        manifest_name = f"{basename}.json"
        (directory / manifest_name).write_text(encoded, encoding="utf-8", newline="\n")
        saved = json.loads((directory / manifest_name).read_text(encoding="utf-8"))
        assert saved == sanitized
        assert (
            sha256((directory / saved["output"]).read_bytes()).hexdigest() == saved["output_hash"]
        )
        exported.update((output_name, manifest_name))

    assert len(exported) == 17
    assert exported <= {path.name for path in directory.iterdir()}
    assert [list(table.objects.order_by("pk").values()) for table in models] == before
    assert trip_corpus.generation(trip) == generation
