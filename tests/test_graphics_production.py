"""Durable SVG production and populated migration reversal."""

from dataclasses import replace
from datetime import timedelta
from pathlib import Path

import pytest
from django.conf import settings
from django.core.management import call_command
from django.db import DatabaseError, transaction
from django.utils import timezone

from tests.test_artwork_production import (
    approve,
    current,
    record,
    request_id,
)
from tests.test_artwork_production import (
    claim as acquire,
)
from tests.test_catalog_reachability import assert_report_only, by_type, read_without_writes
from tests.test_l5_manuscript import checkpointed
from tests.test_l5_plan_persistence import prepared as prepared
from tests.test_l5_plan_persistence import ready
from tests.test_materialization_evidence import (
    book as book,
)
from tests.test_materialization_evidence import (
    claim,
    make,
    ref,
    runs_the_handler,
)
from tests.test_materialization_evidence import (
    facts as facts,
)
from tests.test_materialization_evidence import (
    models_in_settings as models_in_settings,
)
from tests.test_materialization_evidence import (
    paid_calls_outside_a_transaction as paid_calls_outside_a_transaction,
)
from travelbook.artwork import recovery, services
from travelbook.artwork.graphics import preparation
from travelbook.catalog import lifecycle, verified
from travelbook.catalog.models import Component, ProductionRecord, ProductionVerification
from travelbook.core.errors import ApiError
from travelbook.core.storage import LocalStorage
from travelbook.editorial import manuscripts, plans, snapshot
from travelbook.gateway import runtime, transport
from travelbook.gateway.models import BudgetDecision, BudgetLedger, CallPlace, ModelCall
from travelbook.jobs import services as jobs
from travelbook.knowledge import services as knowledge
from travelbook.knowledge.models import Evidence
from travelbook.trips import corpus as trip_corpus

pytestmark = [pytest.mark.django_db(transaction=True), runs_the_handler]


def rating(book, answer, scope):
    fact = claim(book, answer, scope, scope, "rating", "Good")
    return approve(
        book.trip,
        make(
            book,
            "I01",
            "rating",
            scope,
            scope,
            [answer],
            {
                "claim_ref": ref("claim", fact),
                "label": "Good",
                "numeric_value": None,
                "scale_min": None,
                "scale_max": None,
                "unit": None,
            },
        ),
    )


@pytest.fixture
def graphic_job(facts):
    book, answer, scope = facts
    return acquire(book.trip, rating(book, answer, scope), (1200, 720))


def test_graphic_durable_publication_reuse_and_dependency(facts, graphic_job):
    book, answer, scope = facts
    job = graphic_job
    before = Evidence.objects.count(), trip_corpus.generation(book.trip)
    proposal = services.prepare(job)
    assert proposal.origin == "diagram" and proposal.data.startswith(b"<svg")
    assert proposal.production_version.startswith("local-pr21-svg-")
    with pytest.raises(ApiError):
        services.admit(job, replace(proposal, data=b"substituted"))
    attempt = services.admit(job, proposal)
    component = services.complete(job, proposal, attempt)
    assert component.file_key.endswith(".svg")
    assert record(job).output_hash == component.content_hash
    assert record(job).source_hashes == []
    assert current(job)[1]["content_hash"] == component.content_hash
    assert services.produce(job).pk == component.pk
    with pytest.raises(ApiError):
        changed = acquire(book.trip, component.request, (1100, 720), version="changed")
        services.produce(changed)
    assert ProductionRecord.objects.filter(component=component).count() == 1
    assert (Evidence.objects.count(), trip_corpus.generation(book.trip)) == before
    downstream = make(
        book,
        "T05",
        "impression",
        scope,
        scope,
        [answer],
        {"text": "Good", "source_refs": [answer]},
        dependencies=(ref("component", component),),
    )

    def hashes():
        return knowledge.materialization_evidence(
            book.trip, downstream.pk, "text", expected_revision=job.revision
        )

    assert ref("component", component) in hashes()
    LocalStorage(settings.MEDIA_ROOT_PRIVATE).delete(component.file_key)
    with pytest.raises(ApiError):
        hashes()
    with pytest.raises(ApiError):
        services.produce(job)


def test_graphic_expired_completion_and_recovery(graphic_job, monkeypatch):
    job = graphic_job
    proposal = services.prepare(job)
    attempt = services.admit(job, proposal)
    with monkeypatch.context() as patch:
        patch.setattr(jobs, "lease_is_ours", lambda job: False)
        with pytest.raises(ApiError):
            services.complete(job, proposal, attempt)
    assert not Component.objects.filter(request_id=request_id(job)).exists()
    directory = Path(settings.MEDIA_ROOT_PRIVATE) / str(job.trip_id) / "art"
    stranded = list(directory.glob("*.svg"))
    assert len(stranded) == 1
    partial = directory / ".part-svg-test"
    partial.write_bytes(b"partial")
    assert recovery.reconcile_trip(job.trip) == 0
    component = services.complete(job, proposal, attempt)
    assert recovery.reconcile_trip(job.trip, now=timezone.now() + timedelta(days=2)) == 2
    assert not stranded[0].exists() and not partial.exists()
    assert (Path(settings.MEDIA_ROOT_PRIVATE) / component.file_key).is_file()


def test_populated_0006_reversal_keeps_pr20_and_refuses_pr21(facts, graphic_job):
    book, _, _ = facts
    asset = book.uploads[0]
    photo = approve(
        book.trip, make(book, "V01", "hero", asset, asset, [asset], {"asset_id": asset})
    )
    photo_job = acquire(book.trip, photo)
    photo_component = services.produce(photo_job)
    graphic_component = services.produce(graphic_job)
    old = ProductionVerification.objects.values().get(request=photo)
    history = ProductionRecord.objects.values().get(component=graphic_component)
    try:
        call_command("migrate", "catalog", "0005_production_verification", verbosity=0)
        assert ProductionVerification.objects.values().get(request=photo) == old
        assert not ProductionVerification.objects.filter(request=graphic_component.request).exists()
        assert ProductionRecord.objects.values().get(component=graphic_component) == history
        assert current(photo_job)[1]["content_hash"] == photo_component.content_hash
        with pytest.raises(ApiError):
            current(graphic_job)
    finally:
        call_command("migrate", "catalog", verbosity=0)
    assert ProductionVerification.objects.values().get(request=photo) == old
    assert current(photo_job)[1]["content_hash"] == photo_component.content_hash
    with pytest.raises(ApiError):
        services.produce(graphic_job)


def test_graphic_sql_guard_binds_type_specific_payload(graphic_job):
    job = graphic_job
    proposal = services.prepare(job)
    # Enter the real queued state without an existing proof. The malformed
    # insert cannot fail on the unique key or an immutable-history guard.
    with transaction.atomic():
        request = lifecycle._locked(job.trip, request_id(job), job.revision)
        key = lifecycle._identity(
            job.trip,
            request,
            proposal.origin,
            proposal.production_version,
            proposal.configuration_hash,
            proposal.evidence_hashes,
        )
        lifecycle._move(job.trip, request, "queued", admitted_key=key)
        fields = verified.values(request, key, proposal)
        with (
            pytest.raises(DatabaseError, match="graphic verification binding differs"),
            transaction.atomic(),
        ):
            ProductionVerification.objects.create(**(fields | {"manifest": {}}))
        assert not ProductionVerification.objects.filter(request=request).exists()
        assert ProductionVerification.objects.create(**fields).admitted_key == key


def test_graphic_reachability_is_observational(graphic_job, client, monkeypatch):
    component = services.produce(graphic_job)

    def never(*args, **kwargs):
        pytest.fail("Reachability rendered graphics")

    monkeypatch.setattr(preparation, "prepare", never)
    client.force_login(graphic_job.trip.owner)
    report = read_without_writes(client, graphic_job.trip)
    assert_report_only(report)
    types = by_type(report)
    assert types["I01"]["status"] == "supported"
    assert types["I01"]["routes"][0]["recorded_content"]["with_production_history"] == 1
    assert ref("request", component.request) in types["I01"]["routes"][0]["evidence_request_refs"]
    assert types["D05"]["conditions"]["template_owned"]
    assert types["D05"]["conditions"]["proof_only_renderer"]
    assert types["D05"]["status"] == "unavailable"
    assert types["V02"]["status"] == "unavailable"
    assert not types["I04"]["routes"][0]["configured"]


def test_graphic_production_preserves_upstream_without_spend(facts, request, settings, monkeypatch):
    book, answer, scope = facts
    graphic = rating(book, answer, scope)

    def never(*args, **kwargs):
        pytest.fail("Local graphics invoked a gateway")

    monkeypatch.setattr(runtime, "default_completer", never)
    monkeypatch.setattr(transport.RunwareTransport, "complete", never)
    monkeypatch.setattr(transport.FixtureTransport, "complete", never)
    settings.LLM_MODE = "live"
    prepared = request.getfixturevalue("prepared")
    trip, kept, _ = prepared
    plan_job, identity, _ = ready(prepared)
    plan = plans.apply_checkpoint(plan_job, identity)
    writing, identity, _ = checkpointed((trip, kept, plan))
    manuscript = manuscripts.publish(writing, identity)
    models = (ModelCall, BudgetLedger, CallPlace, BudgetDecision, Evidence)
    before = [list(model.objects.order_by("pk").values()) for model in models]
    job = acquire(trip, graphic, (1200, 720))
    assert services.produce(job).content_hash
    assert services.produce(job).content_hash
    assert [list(model.objects.order_by("pk").values()) for model in models] == before
    assert snapshot.current(trip).pk == kept.pk
    assert plans.current(trip).pk == plan.pk
    assert manuscripts.current(trip).pk == manuscript.pk


def test_graphic_reuse_does_not_render(graphic_job, monkeypatch):
    component = services.produce(graphic_job)

    def never(*args, **kwargs):
        pytest.fail("Authenticated reuse rendered the graphic again")

    monkeypatch.setattr(preparation, "prepare", never)
    assert services.produce(graphic_job).pk == component.pk


def test_palette_durable_source_order_and_proxy_authentication(book, monkeypatch):
    scope = ref("topic", book.topics[0])
    assets = book.uploads
    request = approve(
        book.trip,
        make(book, "I06", "palette", scope, scope, assets, {"asset_ids": assets, "count": 3}),
    )
    job = acquire(book.trip, request, (1200, 360))
    component = services.produce(job)
    proof = record(job)
    assert [source["asset_ref"] for source in proof.source_hashes] == assets
    assert proof.source_hashes == proof.manifest["graphic"]["renderer_options"]["facts"]["sources"]

    def never(*args, **kwargs):
        pytest.fail("Palette reuse quantized or rendered again")

    monkeypatch.setattr(preparation, "prepare", never)
    assert services.produce(job).pk == component.pk
    row = book.photos_of()[assets[0]]
    (Path(settings.MEDIA_ROOT_PRIVATE) / row.proxy_key).write_bytes(b"substituted")
    with pytest.raises(ApiError):
        current(job)
