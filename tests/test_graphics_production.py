"""Durable SVG production and populated migration reversal."""

import json
import os
import re
from copy import deepcopy
from dataclasses import replace
from datetime import timedelta
from hashlib import sha256
from io import BytesIO
from pathlib import Path

import pytest
from django.conf import settings
from django.core.management import call_command
from django.db import DatabaseError, transaction
from django.utils import timezone
from PIL import Image

from tests.test_artwork_production import (
    approve,
    current,
    record,
    request_id,
)
from tests.test_artwork_production import (
    claim as acquire,
)
from tests.test_catalog_lifecycle import png
from tests.test_catalog_reachability import assert_report_only, by_type, read_without_writes
from tests.test_interview_kit import Book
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
    verified_measurement,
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
from travelbook.artwork.graphics import decorations, identity, preparation, svg
from travelbook.catalog import lifecycle, verified
from travelbook.catalog.models import Component, ProductionRecord, ProductionVerification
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


@pytest.fixture
def callout_request(facts):
    book, answer, scope = facts
    asset = book.uploads[0]
    obj = ObjectCandidate.objects.filter(trip=book.trip, asset_ref=asset).first()
    subject = ref("object", obj)
    detail = claim(book, answer, subject, scope, "detail", "Detail")
    return approve(
        book.trip,
        make(
            book,
            "I05",
            "callout",
            subject,
            scope,
            [answer],
            {"subject_ref": subject, "claim_ref": ref("claim", detail), "text": "Detail"},
        ),
    )


@pytest.fixture
def callout_job(facts, callout_request):
    book, _, _ = facts
    asset = book.uploads[0]
    photo = approve(
        book.trip, make(book, "V01", "hero", asset, asset, [asset], {"asset_id": asset})
    )
    row = book.photos_of()[asset]
    component = services.produce(acquire(book.trip, photo, (row.width, row.height)))
    history = ProductionRecord.objects.get(component=component)
    # Exact output aspect, at most 80 mm on either edge, leaving space for
    # the fixed caption strip and a second valid offset placement.
    scale = 80000 // max(row.width, row.height)
    assert scale > 0
    rect = [0, 0, row.width * scale, row.height * scale]
    displayed = {
        "component_ref": ref("component", component),
        "cache_key": history.cache_key,
        "content_hash": component.content_hash,
        "rect_um": rect,
        "clip_um": rect,
    }
    target = (1200, 1200)
    payload = services.production_payload(
        book.trip, callout_request.pk, book.trip.current_revision, target, displayed=displayed
    )
    row = Job.objects.create(
        trip=book.trip,
        revision=book.trip.current_revision,
        operation=services.OPERATION,
        input_hash=jobs.input_hash(payload),
        config_version="synthetic",
        payload=payload,
        max_attempts=3,
    )
    job = runner.claim(row.pk, "artwork-test")
    assert job is not None
    return job


@pytest.fixture
def palette_job(book):
    scope = ref("topic", book.topics[0])
    assets = book.uploads
    assert len(assets) >= 2
    request = approve(
        book.trip,
        make(book, "I06", "palette", scope, scope, assets, {"asset_ids": assets, "count": 3}),
    )
    return acquire(book.trip, request, (1200, 360))


@pytest.fixture
def schematic_job(facts):
    book, answer, scope = facts
    one = claim(book, answer, scope, scope, "place", "One")
    two = claim(book, answer, scope, scope, "place", "Two")
    payload = {
        "schematic": True,
        "nodes": [
            {"id": "a", "label": "One", "source_refs": [ref("claim", one)]},
            {"id": "b", "label": "Two", "source_refs": [ref("claim", two)]},
        ],
        "edges": [{"a": "a", "b": "b", "relation": "route", "source_refs": [answer]}],
    }
    request = approve(book.trip, make(book, "V11", "map", scope, scope, [answer], payload))
    knowledge.append_evidence(
        book.trip,
        source_ref=answer,
        target_ref=ref("request", request),
        original_text="A first measurement, then a second measurement.",
        original_data={
            "kind": "schematic_relation",
            "a": ref("claim", one),
            "b": ref("claim", two),
            "relation": "route",
        },
        status=Evidence.Status.VERIFIED,
        provenance_value={"producer": "host"},
    )
    return acquire(book.trip, request, (1654, 945))


@pytest.mark.parametrize(
    ("fixture", "message", "constraint"),
    [
        ("callout_job", "displayed anchor binding differs", "catalog_graphics_binding"),
        ("palette_job", "palette original binding differs", "catalog_graphics_sources"),
        ("schematic_job", "schematic relation binding differs", "catalog_graphics_binding"),
    ],
)
def test_graphic_sql_guard_rejects_type_specific_substitution(
    request, fixture, message, constraint
):
    job = request.getfixturevalue(fixture)
    proposal = services.prepare(job)
    with transaction.atomic():
        row = lifecycle._locked(job.trip, request_id(job), job.revision)
        key = lifecycle._identity(
            job.trip,
            row,
            proposal.origin,
            proposal.production_version,
            proposal.configuration_hash,
            proposal.evidence_hashes,
        )
        lifecycle._move(job.trip, row, "queued", admitted_key=key)
        fields = verified.values(row, key, proposal)
        altered = deepcopy(fields["manifest"])
        graphic = altered["graphic"]
        facts = graphic["renderer_options"]["facts"]
        sources = fields["source_hashes"]
        if row.type == "I05":
            # Keep the actual photo, subject, scope and placement but substitute
            # its authenticated production hash.
            facts["anchor"]["content_hash"] = "0" * 64
            assert (
                facts["anchor"]
                != fields["manifest"]["graphic"]["renderer_options"]["facts"]["anchor"]
            )
        elif row.type == "I06":
            # Reorder all copies consistently: the common equality check
            # still holds, only the request's original order is violated.
            sources = list(reversed(sources))
            assert sources != fields["source_hashes"]
            altered["sources"] = sources
            facts["sources"] = sources
        else:
            edge_source = row.payload["edges"][0]["source_refs"][0]
            del graphic["evidence_hashes"][edge_source]
            assert all(
                source in graphic["evidence_hashes"]
                for node in row.payload["nodes"]
                for source in node["source_refs"]
            )
            assert facts["supported"] is True
        with pytest.raises(DatabaseError, match=message) as caught, transaction.atomic():
            ProductionVerification.objects.create(
                **(fields | {"manifest": altered, "source_hashes": sources})
            )
        assert caught.value.__cause__.diag.constraint_name == constraint
        assert not ProductionVerification.objects.filter(request=row).exists()
        # Positive control at the exact same admission, with no changed key.
        assert ProductionVerification.objects.create(**fields).admitted_key == key


def test_durable_callout_publication_reuse_and_changed_placement(callout_job, client, monkeypatch):
    job = callout_job
    component = services.produce(job)
    assert component.file_key.endswith(".svg")
    proof = record(job)
    assert proof.manifest["displayed"] == job.payload["displayed"]
    assert current(job)[1]["content_hash"] == component.content_hash
    displayed = deepcopy(job.payload["displayed"])
    for name in ("rect_um", "clip_um"):
        displayed[name] = [value + 1000 for value in displayed[name]]
    # The alternative is a valid rendering, not merely an invalid rectangle.
    target = job.payload["target_pixels"]
    changed = preparation.prepare(
        job.trip,
        request_id(job),
        job.revision,
        width=101.6,
        height=101.6,
        displayed=displayed,
    )
    assert changed.data
    assert changed.manifest["configuration_hash"] != proof.configuration_hash

    def never(*args, **kwargs):
        pytest.fail("Reachability or reuse rendered the callout")

    monkeypatch.setattr(preparation, "prepare", never)
    assert services.produce(job).pk == component.pk
    with pytest.raises(ApiError, match="Different artwork inputs"):
        services.production_payload(
            job.trip, request_id(job), job.revision, target, displayed=displayed
        )
    client.force_login(job.trip.owner)
    types = by_type(read_without_writes(client, job.trip))
    assert types["I05"]["status"] == "supported"
    assert types["I05"]["routes"][0]["evidence_request_refs"] == [ref("request", component.request)]


def test_durable_schematic_publication_reuse_and_invalidated_relation(schematic_job, monkeypatch):
    job = schematic_job
    component = services.produce(job)
    assert component.file_key.endswith(".svg")
    assert record(job).manifest["graphic"]["renderer_options"]["facts"]["supported"] is True
    assert current(job)[1]["content_hash"] == component.content_hash

    def never(*args, **kwargs):
        pytest.fail("Schematic reuse rendered again")

    monkeypatch.setattr(preparation, "prepare", never)
    assert services.produce(job).pk == component.pk
    request = component.request
    nodes = request.payload["nodes"]
    # A conflicting verified assertion of the same selected relation
    # invalidates the edge without changing either confirmed endpoint.
    knowledge.append_evidence(
        job.trip,
        source_ref=request.payload["edges"][0]["source_refs"][0],
        target_ref=ref("request", request),
        original_text="A first measurement, then a second measurement.",
        original_data={
            "kind": "schematic_relation",
            "a": nodes[0]["source_refs"][0],
            "b": nodes[1]["source_refs"][0],
            "relation": "near",
        },
        status=Evidence.Status.VERIFIED,
        provenance_value={"producer": "host"},
    )
    with pytest.raises(ApiError, match="verified evidence does not match"):
        knowledge.materialization_evidence(
            job.trip, request.pk, "diagram", expected_revision=job.revision
        )
    with pytest.raises(ApiError):
        current(job)
    with pytest.raises(ApiError):
        services.produce(job)


def test_legacy_callout_does_not_enable_svg_reachability(
    facts, callout_request, client, monkeypatch
):
    book, _, _ = facts
    trip = book.trip
    revision = trip.current_revision
    inputs = {
        "origin": "diagram",
        "production_version": "legacy-raster-v1",
        "configuration_hash": "d" * 64,
        "evidence_hashes": knowledge.materialization_evidence(
            trip, callout_request.pk, "diagram", expected_revision=revision
        ),
    }
    attempt = lifecycle.transition(
        trip,
        callout_request.pk,
        "queued",
        expected_revision=revision,
        production_inputs=inputs,
    )
    component = lifecycle.complete(
        trip,
        callout_request.pk,
        attempt_id=attempt.pk,
        expected_revision=revision,
        data=png(),
        provenance_value={"producer": "host"},
        **inputs,
    )
    assert component.file_key.endswith(".png")
    assert not ProductionVerification.objects.filter(request=callout_request).exists()
    # The legacy production is genuinely current, not merely a historical row.
    with transaction.atomic():
        _, production = lifecycle.current_production(
            trip,
            "request",
            callout_request.pk,
            lambda row, origin, data, **kw: knowledge._materialization_evidence(
                trip, row, origin, data=data, **kw
            ),
        )
    assert production["production_version"] == "legacy-raster-v1"
    assert "verification" not in production

    def never(*args, **kwargs):
        pytest.fail("Reachability rendered a legacy callout")

    monkeypatch.setattr(preparation, "prepare", never)
    client.force_login(trip.owner)
    report = read_without_writes(client, trip)
    assert_report_only(report)
    entry = by_type(report)["I05"]
    route = entry["routes"][0]
    assert entry["status"] == "conditional"
    assert route["configured"] and not route["evidence_present"]
    assert not route["evidence_request_refs"]
    assert route["recorded_content"]["with_production_history"] == 1


def test_generate_synthetic_graphics_examples(trip, tmp_path, monkeypatch):
    """Export exact local production bytes, never stand-in infographic drawings."""
    names = ("landscape.jpg", "portrait.png", "rotated.webp")
    book = Book(trip).begin(None, *names)
    memory = book.remember("A first measurement, then a second measurement.")
    answer = memory.original_answer_refs[0]
    scope = ref("topic", book.topics[0])
    jpeg, png_ref, webp = book.uploads
    rows = book.photos_of()
    aliases = dict(zip(book.uploads, names, strict=True))
    storage = LocalStorage(settings.MEDIA_ROOT_PRIVATE)
    fixture_dir = Path(__file__).parent / "fixtures" / "photos"

    def request(kind, role, payload, *, subject=scope, sources=None):
        return approve(trip, make(book, kind, role, subject, scope, sources or [answer], payload))

    def fact(predicate, value, subject=scope):
        return claim(book, answer, subject, scope, predicate, value)

    def verify(target, data):
        return knowledge.append_evidence(
            trip,
            source_ref=answer,
            target_ref=target,
            original_text="A first measurement, then a second measurement.",
            original_data=data,
            status=Evidence.Status.VERIFIED,
            provenance_value={"producer": "host"},
        )

    rating_fact = fact("rating", 4)
    rating_payload = {
        "claim_ref": ref("claim", rating_fact),
        "label": "Synthetic rating",
        "numeric_value": 4,
        "scale_min": 1,
        "scale_max": 5,
        "unit": "points",
    }
    verify(
        ref("claim", rating_fact),
        {
            "kind": "rating",
            "predicate": "rating",
            "value": 4,
            "label": "Synthetic rating",
            "scale_min": 1,
            "scale_max": 5,
            "unit": "points",
        },
    )
    i01 = request("I01", "rating", rating_payload)
    spicy = fact("sensory", "some_dishes_too_spicy")
    verify(
        ref("claim", spicy),
        {
            "kind": "pictogram",
            "predicate": "sensory",
            "value": spicy.value,
            "icon_key": "spicy",
            "label": "Synthetic spicy",
        },
    )
    i02 = request(
        "I02",
        "sensory",
        {
            "claim_ref": ref("claim", spicy),
            "icon_key": "spicy",
            "label": "Synthetic spicy",
        },
    )
    favorite = fact("favorite", True)
    verify(
        ref("claim", favorite),
        {
            "kind": "favorite",
            "predicate": "favorite",
            "value": True,
            "label": "Synthetic favorite",
        },
    )
    i03 = request(
        "I03",
        "favorite",
        {
            "claim_ref": ref("claim", favorite),
            "label": "Synthetic favorite",
        },
    )
    duration = fact("duration", 3)
    verified_measurement(book, answer, duration, label="Synthetic walk")
    i04 = request(
        "I04",
        "number",
        {
            "claim_ref": ref("claim", duration),
            "value": 3,
            "unit": "min",
            "label": "Synthetic walk",
        },
    )

    obj = ObjectCandidate.objects.filter(trip=trip, asset_ref=jpeg).first()
    subject = ref("object", obj)
    detail = fact("detail", "Synthetic detail", subject)
    i05 = request(
        "I05",
        "callout",
        {
            "subject_ref": subject,
            "claim_ref": ref("claim", detail),
            "text": detail.value,
        },
        subject=subject,
    )
    i06 = request("I06", "palette", {"asset_ids": book.uploads, "count": 3}, sources=book.uploads)
    items = []
    for label, value in (("A", -2), ("B", 0), ("C", 2)):
        measured = fact("height", value)
        verified_measurement(book, answer, measured, label=label, unit="m", basis="height")
        items.append({"label": label, "value": value, "claim_ref": ref("claim", measured)})
    i07 = request("I07", "chart", {"unit": "m", "period": "morning", "items": items})
    steps = [
        {"label": label, "claim_ref": ref("claim", fact("action", label))}
        for label in ("First", "Second")
    ]
    order = fact("process_steps", [step["label"] for step in steps])
    i08 = request("I08", "process", {"steps": steps}, sources=[answer, ref("claim", order)])
    items = []
    for asset, label in ((jpeg, "Quiet"), (png_ref, "Busy")):
        compared = fact("atmosphere", label, asset)
        verify(
            ref("claim", compared),
            {
                "kind": "comparison",
                "predicate": "atmosphere",
                "value": label,
                "label": label,
                "basis": "atmosphere",
                "unit": None,
            },
        )
        items.append({"label": label, "value": label, "claim_ref": ref("claim", compared)})
    i09 = request("I09", "comparison", {"basis": "atmosphere", "unit": None, "items": items})

    one, two = fact("place", "One"), fact("place", "Two")
    nodes = [
        {"id": "a", "label": "One", "source_refs": [ref("claim", one)]},
        {"id": "b", "label": "Two", "source_refs": [ref("claim", two)]},
    ]
    v11 = request(
        "V11",
        "map",
        {
            "schematic": True,
            "nodes": nodes,
            "edges": [{"a": "a", "b": "b", "relation": "route", "source_refs": [answer]}],
        },
    )
    verify(
        ref("request", v11),
        {
            "kind": "schematic_relation",
            "a": ref("claim", one),
            "b": ref("claim", two),
            "relation": "route",
        },
    )
    v11_text = request("V11", "map", {"schematic": True, "nodes": nodes, "edges": []})
    photos = [
        (
            label,
            asset,
            approve(trip, make(book, "V01", "hero", asset, asset, [asset], {"asset_id": asset})),
        )
        for label, asset in (("jpeg", jpeg), ("png", png_ref), ("webp", webp))
    ]

    def never(*args, **kwargs):
        pytest.fail("The synthetic graphics examples invoked a gateway")

    monkeypatch.setattr(runtime, "default_completer", never)
    monkeypatch.setattr(transport.RunwareTransport, "complete", never)
    monkeypatch.setattr(transport.FixtureTransport, "complete", never)
    models = (ModelCall, BudgetLedger, CallPlace, BudgetDecision, Evidence)
    before = [list(table.objects.order_by("pk").values()) for table in models]
    generation = trip_corpus.generation(trip)
    inputs = []
    for asset, name in aliases.items():
        row = rows[asset]
        with storage.open(row.original_key) as original:
            data = original.read()
        assert data == (fixture_dir / name).read_bytes()
        assert sha256(data).hexdigest() == row.content_hash
        with Image.open(BytesIO(data)) as original:
            source_format = original.format
        with storage.open(row.proxy_key) as proxy:
            proxy_hash = sha256(proxy.read()).hexdigest()
        inputs.append(
            {
                "fixture": f"tests/fixtures/photos/{name}",
                "format": source_format,
                "original_hash": row.content_hash,
                "proxy_hash": proxy_hash,
                "oriented_size": [row.width, row.height],
            }
        )
    assert {item["format"] for item in inputs} == {"JPEG", "PNG", "WEBP"}

    # Public aliases preserve the graph of synthetic references without
    # exporting private keys, trip/owner/database IDs or raw evidence rows.
    # Internal storage references ("cache_key" and similar) are dropped
    # entirely: the content and output digests stay, so no high-entropy
    # secret-shaped internal key reaches the public evidence directory.
    public_refs = {asset: f"fixture:{name}" for asset, name in aliases.items()}
    uuid_pattern = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}", re.I)
    internal_keys = {"cache_key"}

    def public(value):
        if isinstance(value, dict):
            return {
                public(key): public(item) for key, item in value.items() if key not in internal_keys
            }
        if isinstance(value, (tuple, list)):
            return [public(item) for item in value]
        if isinstance(value, str) and uuid_pattern.search(value):
            if value not in public_refs:
                public_refs[value] = f"synthetic-ref-{len(public_refs) + 1}"
            return public_refs[value]
        return value

    directory = tmp_path / "pr-21-examples"
    if os.environ.get("TRAVELBOOK_EXPORT_PR21_EXAMPLES") == "1":
        directory = Path(__file__).resolve().parents[1] / "var" / "pr-21-examples"
    directory.mkdir(parents=True, exist_ok=True)
    exported = set()

    def save(label, manifest, data=None, suffix=None):
        basename = f"synthetic-{label}"
        if data is not None:
            output = f"{basename}.{suffix}"
            assert sha256(data).hexdigest() == manifest["output_hash"]
            (directory / output).write_bytes(data)
            assert sha256((directory / output).read_bytes()).hexdigest() == manifest["output_hash"]
            manifest = manifest | {"output": output}
            exported.add(output)
        else:
            manifest = manifest | {"output": None}
        sanitized = public({"label": "SYNTHETIC TEST ONLY", **manifest})
        encoded = json.dumps(sanitized, indent=2, sort_keys=True) + "\n"
        assert not uuid_pattern.search(encoded)
        assert not any(
            row.original_key in encoded or row.proxy_key in encoded for row in rows.values()
        )
        name = f"{basename}.json"
        (directory / name).write_text(encoded, encoding="utf-8", newline="\n")
        assert json.loads((directory / name).read_text(encoding="utf-8")) == sanitized
        exported.add(name)

    def publish(label, row, size, displayed=None):
        if displayed is None:
            job = acquire(trip, row, size)
        else:
            payload = services.production_payload(
                trip,
                row.pk,
                trip.current_revision,
                size,
                displayed=displayed,
            )
            acquisition = Job.objects.create(
                trip=trip,
                revision=trip.current_revision,
                operation=services.OPERATION,
                input_hash=jobs.input_hash(payload),
                config_version="synthetic",
                payload=payload,
                max_attempts=3,
            )
            job = runner.claim(acquisition.pk, "artwork-test")
            assert job is not None
        component = services.produce(job)
        proof = record(job)
        with storage.open(component.file_key) as output:
            data = output.read()
        assert sha256(data).hexdigest() == component.content_hash == proof.output_hash
        assert proof.configuration_hash == job.payload["configuration_hash"]
        assert proof.corpus_generation == generation
        assert current(job, review=False)[1]["content_hash"] == proof.output_hash
        assert services.produce(job).pk == component.pk
        manifest = proof.manifest
        assert manifest["type"] == row.type
        assert manifest["target_pixels"] == list(size)
        assert proof.source_hashes == manifest["sources"]
        if component.origin == "diagram":
            assert component.file_key.endswith(".svg")
            graphic = manifest["graphic"]
            assert svg.validate(data)
            assert graphic["configuration_hash"] == identity.configuration_hash(graphic)
            assert graphic["output_hash"] == proof.output_hash
            suffix = "svg"
        else:
            with Image.open(BytesIO(data)) as rendered:
                assert rendered.format == "PNG" and rendered.size == size
            suffix = "png"
        save(
            label,
            {
                "type": row.type,
                "origin": component.origin,
                "request": ref("request", row),
                "component": ref("component", component),
                "payload": row.payload,
                "fixture_inputs": inputs,
                "output_hash": proof.output_hash,
                "configuration_hash": proof.configuration_hash,
                "production_version": proof.production_version,
                "verifier_version": proof.verifier_version,
                "request_digest": proof.request_digest,
                "semantic_hash": proof.semantic_hash,
                "manifest_digest": identity.digest(manifest),
                "transformation": manifest,
            },
            data,
            suffix,
        )
        return component

    displayed = None
    for label, asset, row in photos:
        w, h = rows[asset].width, rows[asset].height
        component = publish(f"source-{label}", row, (w, h))
        if asset == jpeg:
            history = ProductionRecord.objects.get(component=component)
            scale = 80000 // max(w, h)
            assert scale > 0
            rect = [0, 0, w * scale, h * scale]
            displayed = {
                "component_ref": ref("component", component),
                "cache_key": history.cache_key,
                "content_hash": component.content_hash,
                "rect_um": rect,
                "clip_um": rect,
            }
    assert displayed is not None
    for label, row, size in (
        ("i01", i01, (1654, 720)),
        ("i02", i02, (1200, 720)),
        ("i03", i03, (1200, 720)),
        ("i05", i05, (1200, 1200)),
        ("i06", i06, (1200, 360)),
        ("i07-signed", i07, (1920, 1200)),
        ("i08", i08, (1200, 720)),
        ("i09-qualitative", i09, (1200, 720)),
        ("v11", v11, (1654, 945)),
    ):
        publish(label, row, size, displayed if row.type == "I05" else None)

    with pytest.raises(ApiError, match="measurement period") as missing:
        preparation.prepare(trip, i04.pk, trip.current_revision)
    assert missing.value.code == "component_unavailable"
    assert not Component.objects.filter(request=i04).exists()
    save(
        "i04-unavailable",
        {
            "type": "I04",
            "status": "unavailable",
            "fallback": "T05",
            "payload": i04.payload,
            "request": ref("request", i04),
            "reason": missing.value.message,
            "fixture_inputs": inputs,
            "measurement_evidence": {
                "value": 3,
                "unit": "min",
                "period": "morning",
                "basis": "duration",
            },
            "rule": "R21-1: frozen payload lacks period/basis; no default",
        },
    )
    fallback = preparation.prepare(trip, v11_text.pk, trip.current_revision, width=140, height=80)
    assert fallback.data is None and fallback.fallback == "text"
    assert fallback.manifest["place_names"] == ["One", "Two"]
    assert not Component.objects.filter(request=v11_text).exists()
    save(
        "v11-text",
        {
            "type": "V11",
            "status": "unavailable",
            "fallback": fallback.fallback,
            "payload": v11_text.payload,
            "request": ref("request", v11_text),
            "authenticated_place_names": fallback.manifest["place_names"],
            "fixture_inputs": inputs,
        },
    )
    stamp = decorations.prepare("pr21-decor-proof", "base", "stamp")
    assert decorations.reconstruct("pr21-decor-proof", "base", "stamp", stamp) == stamp
    assert stamp.placement.kind == "D05"
    assert svg.validate(stamp.data)
    save(
        "d05",
        {
            "type": "D05",
            "proof_only": True,
            "not_selectable": True,
            "output_hash": stamp.verification.manifest["output_hash"],
            "transformation": stamp.verification.manifest,
        },
        stamp.data,
        "svg",
    )
    assert len(exported) == 28
    assert exported <= {path.name for path in directory.iterdir()}
    assert [list(table.objects.order_by("pk").values()) for table in models] == before
    assert trip_corpus.generation(trip) == generation
