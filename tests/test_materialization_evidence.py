"""Materialization uses current, authenticated evidence, never merely reference syntax."""

import hashlib
from io import BytesIO
from uuid import uuid4

import pytest
from PIL import Image

from tests.l2 import paid_calls_outside_a_transaction as paid_calls_outside_a_transaction
from tests.l2 import runs_the_handler
from tests.test_catalog_lifecycle import png
from tests.test_editorial_corrections import apply, flag
from tests.test_interview_kit import book as book
from tests.test_interview_kit import models_in_settings as models_in_settings
from travelbook.catalog import lifecycle
from travelbook.catalog.models import Component, ComponentRequest, ProductionRecord
from travelbook.core.errors import ApiError
from travelbook.core.storage import LocalStorage
from travelbook.knowledge import services
from travelbook.knowledge.models import Claim, Evidence, ObjectCandidate

pytestmark = [pytest.mark.django_db(transaction=True), runs_the_handler]


def ref(kind, row):
    return f"{kind}:{row.pk}"


def item(kind, role, subject, scope, sources, payload, **changes):
    return {
        "local_id": "material",
        "type": kind,
        "role": role,
        "subject_ref": subject,
        "scope_ref": scope,
        "source_refs": sources,
        "payload": payload,
        "description": "Use confirmed evidence.",
        "visual_constraints": [],
        "priority": "normal",
    } | changes


def make(book, kind, role, subject, scope, sources, payload, **options):
    return services.create_request(
        book.trip,
        item(kind, role, subject, scope, sources, payload),
        producer="host",
        **options,
    )


def evidence(book, request, origin="diagram"):
    return services.materialization_evidence(
        book.trip, request.pk, origin, expected_revision=book.trip.current_revision
    )


def unavailable(book, request, origin="diagram"):
    with pytest.raises(ApiError) as caught:
        evidence(book, request, origin)
    assert caught.value.code == "component_unavailable"
    assert not ProductionRecord.objects.filter(component__request=request).exists()


def claim(book, answer, subject, scope, predicate, value):
    return services.record_claim(
        book.trip,
        subject_ref=subject,
        scope_ref=scope,
        predicate=predicate,
        value=value,
        certainty="stated",
        source_refs=[answer],
        provenance_value={"producer": "L4"},
    )


@pytest.fixture
def facts(book):
    memory = book.remember("A first measurement, then a second measurement.")
    return book, memory.original_answer_refs[0], ref("topic", book.topics[0])


def verified_measurement(
    book, answer, record, *, label, unit="min", period="morning", basis="duration", **changes
):
    return services.append_evidence(
        book.trip,
        source_ref=answer,
        target_ref=ref("claim", record),
        original_text="A first measurement, then a second measurement.",
        original_data={
            "kind": "measurement",
            "predicate": record.predicate,
            "value": record.value,
            "label": label,
            "unit": unit,
            "period": period,
            "basis": basis,
        }
        | changes,
        status=Evidence.Status.VERIFIED,
        provenance_value={"producer": "host"},
    )


@pytest.mark.parametrize(
    "change",
    [
        "none",
        "predicate",
        "unit",
        "period",
        "basis",
        "label",
        "metadata_value",
        "scope",
        "subject",
        "missing",
    ],
)
def test_chart_binds_each_nested_measurement(facts, change):
    book, answer, scope = facts
    other = ref("topic", book.topics[1])
    first = claim(book, answer, scope, scope, "duration", 3)
    second = claim(
        book,
        answer,
        other if change == "subject" else scope,
        other if change == "scope" else scope,
        "distance" if change == "predicate" else "duration",
        5,
    )
    verified_measurement(book, answer, first, label="first")
    if change != "missing":
        verified_measurement(
            book,
            answer,
            second,
            label="invented" if change == "label" else "second",
            unit="km" if change == "unit" else "min",
            period="evening" if change == "period" else "morning",
            basis="distance" if change == "basis" else "duration",
            **({"value": 7} if change == "metadata_value" else {}),
        )
    payload = {
        "unit": "min",
        "period": "morning",
        "items": [
            {"claim_ref": ref("claim", first), "label": "first", "value": 3},
            {"claim_ref": ref("claim", second), "label": "second", "value": 5},
        ],
    }
    request = make(book, "I07", "chart", scope, scope, [answer], payload)
    if change == "none":
        hashes = evidence(book, request)
        assert {answer, scope, ref("claim", first), ref("claim", second)} <= hashes.keys()
        assert all(len(value) == 64 for value in hashes.values())
        ComponentRequest.objects.filter(pk=request.pk).update(
            payload=payload | {"items": [payload["items"][0], payload["items"][1] | {"value": 6}]}
        )
        unavailable(book, request)
    else:
        unavailable(book, request)


def test_missing_period_and_identity_consent_are_unavailable(facts):
    book, answer, scope = facts
    record = claim(book, answer, scope, scope, "duration", 3)
    verified_measurement(book, answer, record, label="first")
    request = make(
        book,
        "I04",
        "number",
        scope,
        scope,
        [answer],
        {
            "claim_ref": ref("claim", record),
            "value": 3,
            "unit": "min",
            "label": "first",
        },
    )
    unavailable(book, request)
    request = make(
        book,
        "V05",
        "character",
        scope,
        scope,
        [answer],
        {
            "subject_ref": scope,
            "reference_asset_ids": [],
            "description": "A person",
            "identity_known": True,
        },
    )
    unavailable(book, request, "generated")


def test_process_order_requires_confirmed_order_not_payload_order(facts):
    book, answer, scope = facts
    steps = [claim(book, answer, scope, scope, "action", name) for name in ("first", "second")]
    payload = {
        "steps": [{"claim_ref": ref("claim", record), "label": record.value} for record in steps]
    }
    request = make(book, "I08", "process", scope, scope, [answer], payload)
    unavailable(book, request)
    ordering = claim(book, answer, scope, scope, "process_steps", ["first", "second"])
    ComponentRequest.objects.filter(pk=request.pk).update(
        source_refs=[answer, ref("claim", ordering)]
    )
    assert evidence(book, request)
    ComponentRequest.objects.filter(pk=request.pk).update(payload={"steps": payload["steps"][::-1]})
    unavailable(book, request)


def test_schematic_requires_confirmed_nodes_and_supported_relation(facts):
    book, answer, scope = facts
    one = claim(book, answer, scope, scope, "place", "one")
    two = claim(book, answer, scope, scope, "place", "two")
    payload = {
        "schematic": True,
        "nodes": [
            {"id": "a", "label": "one", "source_refs": [ref("claim", one)]},
            {"id": "b", "label": "two", "source_refs": [ref("claim", two)]},
        ],
        "edges": [{"a": "a", "b": "b", "relation": "route", "source_refs": [answer]}],
    }
    request = make(book, "V11", "map", scope, scope, [answer], payload)
    unavailable(book, request)
    services.append_evidence(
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
    assert evidence(book, request)
    ComponentRequest.objects.filter(pk=request.pk).update(
        payload=payload | {"edges": [payload["edges"][0] | {"relation": "near"}]}
    )
    unavailable(book, request)
    ComponentRequest.objects.filter(pk=request.pk).update(
        payload=payload
        | {"edges": [{"a": "a", "b": "missing", "relation": "route", "source_refs": [answer]}]}
    )
    unavailable(book, request)


def test_cutout_bbox_is_not_verified_mask(book):
    asset = book.uploads[0]
    obj = ObjectCandidate.objects.filter(trip=book.trip, asset_ref=asset).first()
    assert obj.bbox_xmin is not None
    request = make(
        book,
        "V02",
        "detail",
        ref("object", obj),
        asset,
        [asset],
        {
            "asset_id": asset,
            "object_ref": ref("object", obj),
        },
    )
    unavailable(book, request, "photo_crop")
    # Verified evidence must identify the actual mask bytes, not just its box.
    data = png(alpha=True)
    services.append_evidence(
        book.trip,
        source_ref=asset,
        target_ref=ref("request", request),
        original_data={
            "kind": "verified_cutout",
            "asset_ref": asset,
            "object_ref": ref("object", obj),
            "content_hash": hashlib.sha256(data).hexdigest(),
        },
        status=Evidence.Status.VERIFIED,
        provenance_value={"producer": "host"},
    )
    hashes = evidence(book, request, "photo_crop")
    assert ref("object", obj) in hashes
    rev = book.trip.current_revision
    lifecycle.transition(book.trip, request.pk, "approved", expected_revision=rev)
    inputs = {
        "origin": "photo_crop",
        "production_version": "fixture-v1",
        "configuration_hash": "d" * 64,
        "evidence_hashes": hashes,
    }
    attempt = lifecycle.transition(
        book.trip, request.pk, "queued", expected_revision=rev, production_inputs=inputs
    )
    with Image.open(BytesIO(data)) as original:
        original.putpixel((1, 1), (0, 0, 255, 255))
        buffer = BytesIO()
        original.save(buffer, format="PNG")
    substitute = buffer.getvalue()
    assert substitute != data
    assert lifecycle._measure(substitute, "V02")[1]["alpha"]
    with pytest.raises(ApiError, match="verified artifact"):
        lifecycle.complete(
            book.trip,
            request.pk,
            attempt_id=attempt.pk,
            expected_revision=rev,
            data=substitute,
            provenance_value={"producer": "host"},
            **inputs,
        )
    assert not Component.objects.filter(request=request).exists()
    assert lifecycle.complete(
        book.trip,
        request.pk,
        attempt_id=attempt.pk,
        expected_revision=rev,
        data=data,
        provenance_value={"producer": "host"},
        **inputs,
    ).geometry["alpha"]


def test_conditional_placeholder_is_storable_not_materializable(book):
    subject = ref("topic", book.topics[0])
    draft = item(
        "I02",
        "sensory",
        subject,
        subject,
        [],
        {
            "claim_ref": "claim:option0",
            "icon_key": "spicy",
            "label": "Spicy",
        },
    )
    request = services.create_request(
        book.trip,
        draft,
        producer="L3",
        draft=True,
        activation={"funnel": "funnel:" + str(uuid4()), "option": "o1"},
    )
    assert request.payload["claim_ref"] == "claim:option0"
    assert request.status == "candidate"
    unavailable(book, request)
    ComponentRequest.objects.filter(pk=request.pk).update(activation=None)
    unavailable(book, request)


def test_photo_admission_authenticates_hashes_and_actual_original(book, private_media):
    asset_ref = book.uploads[0]
    asset = book.photos_of()[asset_ref]
    request = make(book, "V01", "hero", asset_ref, asset_ref, [asset_ref], {"asset_id": asset_ref})
    hashes = evidence(book, request, "document")
    assert asset_ref in hashes
    rev = book.trip.current_revision
    lifecycle.transition(book.trip, request.pk, "approved", expected_revision=rev)
    inputs = {
        "origin": "document",
        "production_version": "fixture-v1",
        "configuration_hash": "d" * 64,
        "evidence_hashes": hashes,
    }
    with pytest.raises(ApiError):
        lifecycle.transition(
            book.trip,
            request.pk,
            "queued",
            expected_revision=rev,
            production_inputs=inputs | {"evidence_hashes": {asset_ref: "a" * 64}},
        )
    store = LocalStorage(private_media)
    with store.open(asset.original_key) as original:
        data = original.read()
    for substitute in (None, png()):
        try:
            if substitute is None:
                store.delete(asset.original_key)
            else:
                store.save_as(asset.original_key, substitute)
            unavailable(book, request, "document")
            with pytest.raises(ApiError) as caught:
                lifecycle.transition(
                    book.trip,
                    request.pk,
                    "queued",
                    expected_revision=rev,
                    production_inputs=inputs,
                )
            assert caught.value.code == "component_unavailable"
        finally:
            store.save_as(asset.original_key, data)
    attempt = lifecycle.transition(
        book.trip, request.pk, "queued", expected_revision=rev, production_inputs=inputs
    )
    for substitute in (None, png()):
        try:
            if substitute is None:
                store.delete(asset.original_key)
            else:
                store.save_as(asset.original_key, substitute)
            with pytest.raises(ApiError) as caught:
                lifecycle.complete(
                    book.trip,
                    request.pk,
                    attempt_id=attempt.pk,
                    expected_revision=rev,
                    data=data,
                    provenance_value={"producer": "host"},
                    **inputs,
                )
            assert caught.value.code == "component_unavailable"
        finally:
            store.save_as(asset.original_key, data)
    with pytest.raises(ApiError):
        lifecycle.complete(
            book.trip,
            request.pk,
            attempt_id=attempt.pk,
            expected_revision=rev,
            data=png(),
            provenance_value={"producer": "host"},
            **inputs,
        )
    with LocalStorage(private_media).open(asset.original_key) as original:
        data = original.read()
    result = lifecycle.complete(
        book.trip,
        request.pk,
        attempt_id=attempt.pk,
        expected_revision=rev,
        data=data,
        provenance_value={"producer": "host"},
        **inputs,
    )
    assert result.content_hash == asset.content_hash
    assert result.review_status == "pending"


def test_retracted_transitive_claim_and_legacy_component_not_evidence(facts):
    book, answer, scope = facts
    record = claim(book, answer, scope, scope, "rating", "Good")
    request = make(
        book,
        "I01",
        "rating",
        scope,
        scope,
        [answer],
        {
            "claim_ref": ref("claim", record),
            "label": "Good",
            "numeric_value": None,
            "scale_min": None,
            "scale_max": None,
            "unit": None,
        },
    )
    assert evidence(book, request)
    Claim.objects.filter(pk=record.pk).update(status="retracted")
    unavailable(book, request)
    asset = book.uploads[0]
    legacy = make(book, "V01", "hero", asset, asset, [asset], {"asset_id": asset})
    component = Component.objects.create(
        request=legacy,
        type="V01",
        role="hero",
        subject_ref=asset,
        origin="document",
        file_key="legacy.png",
        content_hash="a" * 64,
        provenance={},
        review_status="pending",
    )
    other = make(
        book,
        "V01",
        "hero",
        asset,
        asset,
        [asset],
        {"asset_id": asset},
        dependencies=(ref("component", component),),
    )
    unavailable(book, other, "document")


def test_dangling_nested_reference_and_dependency_cycle_refused(book):
    asset = book.uploads[0]
    request = make(book, "V01", "hero", asset, asset, [asset], {"asset_id": asset})
    other = make(book, "V01", "hero", asset, asset, [asset], {"asset_id": asset})
    ComponentRequest.objects.filter(pk=request.pk).update(dependencies=[ref("request", other)])
    ComponentRequest.objects.filter(pk=other.pk).update(dependencies=[ref("request", request)])
    unavailable(book, request, "document")
    ComponentRequest.objects.filter(pk=request.pk).update(
        dependencies=[], payload={"asset_id": f"asset:{uuid4()}"}
    )
    unavailable(book, request, "document")


def test_evidence_change_between_queue_and_publication(facts):
    book, answer, scope = facts
    record = claim(book, answer, scope, scope, "rating", "Good")
    request = make(
        book,
        "I01",
        "rating",
        scope,
        scope,
        [answer],
        {
            "claim_ref": ref("claim", record),
            "label": "Good",
            "numeric_value": None,
            "scale_min": None,
            "scale_max": None,
            "unit": None,
        },
    )
    rev = book.trip.current_revision
    inputs = {
        "origin": "diagram",
        "production_version": "fixture-v1",
        "configuration_hash": "d" * 64,
        "evidence_hashes": evidence(book, request),
    }
    lifecycle.transition(book.trip, request.pk, "approved", expected_revision=rev)
    attempt = lifecycle.transition(
        book.trip, request.pk, "queued", expected_revision=rev, production_inputs=inputs
    )
    # A new current source edge changes the authenticated closure without
    # editing the request or changing the trip's revision.
    services.append_evidence(
        book.trip,
        source_ref=answer,
        target_ref=ref("claim", record),
        original_text="A first measurement, then a second measurement.",
        status=Evidence.Status.VERIFIED,
        provenance_value={"producer": "host"},
    )
    assert evidence(book, request) != inputs["evidence_hashes"]
    with pytest.raises(ApiError, match="admitted"):
        lifecycle.complete(
            book.trip,
            request.pk,
            attempt_id=attempt.pk,
            expected_revision=rev,
            data=png(),
            provenance_value={"producer": "host"},
            **inputs,
        )
    request.refresh_from_db()
    assert request.status == "queued"
    assert not Component.objects.filter(request=request).exists()


def test_protected_hero_cannot_be_substituted_or_cropped(book):
    asset = book.uploads[0]
    other = book.uploads[1]
    apply(book.trip, flag(book.trip, asset, "protect", True))
    request = make(book, "V01", "hero", asset, asset, [asset], {"asset_id": asset})
    assert evidence(book, request, "document")
    data = png()
    services.append_evidence(
        book.trip,
        source_ref=asset,
        target_ref=ref("request", request),
        original_data={
            "kind": "verified_crop",
            "asset_ref": asset,
            "object_ref": None,
            "content_hash": hashlib.sha256(data).hexdigest(),
        },
        status=Evidence.Status.VERIFIED,
        provenance_value={"producer": "host"},
    )
    unavailable(book, request, "photo_crop")
    ComponentRequest.objects.filter(pk=request.pk).update(payload={"asset_id": other})
    unavailable(book, request, "document")


@pytest.mark.parametrize("dependency_kind", ["request", "component"])
@pytest.mark.parametrize("change", ["evidence", "missing", "corrupt"])
def test_dependent_production_reauthenticates_current_evidence_and_file(
    book, private_media, dependency_kind, change
):
    asset_ref = book.uploads[0]
    asset = book.photos_of()[asset_ref]
    request = make(book, "V01", "hero", asset_ref, asset_ref, [asset_ref], {"asset_id": asset_ref})
    rev = book.trip.current_revision
    inputs = {
        "origin": "document",
        "production_version": "fixture-v1",
        "configuration_hash": "d" * 64,
        "evidence_hashes": evidence(book, request, "document"),
    }
    lifecycle.transition(book.trip, request.pk, "approved", expected_revision=rev)
    attempt = lifecycle.transition(
        book.trip, request.pk, "queued", expected_revision=rev, production_inputs=inputs
    )
    store = LocalStorage(private_media)
    with store.open(asset.original_key) as original:
        data = original.read()
    produced = lifecycle.complete(
        book.trip,
        request.pk,
        attempt_id=attempt.pk,
        expected_revision=rev,
        data=data,
        provenance_value={"producer": "host"},
        **inputs,
    )
    dependency = ref(dependency_kind, request if dependency_kind == "request" else produced)
    downstream = make(
        book,
        "V01",
        "hero",
        asset_ref,
        asset_ref,
        [asset_ref],
        {"asset_id": asset_ref},
        dependencies=(dependency,),
    )
    assert dependency in evidence(book, downstream, "document")
    generation = book.trip.corpus_generation
    if change == "evidence":
        services.append_evidence(
            book.trip,
            source_ref=asset_ref,
            target_ref=ref("request", request),
            original_data={"fact": "additional verified source detail"},
            provenance_value={"producer": "host"},
            status=Evidence.Status.VERIFIED,
        )
        book.trip.refresh_from_db()
        assert book.trip.current_revision == rev and book.trip.corpus_generation == generation
        assert evidence(book, request, "document") != inputs["evidence_hashes"]
    elif change == "missing":
        store.delete(produced.file_key)
    else:
        store.save_as(produced.file_key, png())
    unavailable(book, downstream, "document")


@pytest.mark.parametrize("context_only", [False, True])
def test_context_photo_is_visual_not_episode_fact(book, context_only):
    story = book.remember("A first measurement, then a second measurement.")
    answer = story.original_answer_refs[0]
    asset = book.uploads[0]
    memory = services.record_memory(
        book.trip,
        summary="Two measurements",
        answer_refs=[answer],
        claims=[],
        topic_refs=[ref("topic", book.topics[0])],
        event_asset_ids=[] if context_only else [asset],
        context_asset_ids=[asset] if context_only else [],
        visual_constraints=[],
        priority="normal",
        provenance_value={"producer": "L4"},
    )
    scope = ref("memory", memory)
    records = [
        services.record_claim(
            book.trip,
            subject_ref=scope,
            scope_ref=scope,
            predicate="duration",
            value=value,
            certainty="observed",
            source_refs=[asset],
            provenance_value={"producer": "L4"},
        )
        for value in (3, 5)
    ]
    for label, record in zip(("first", "second"), records, strict=True):
        services.append_evidence(
            book.trip,
            source_ref=asset,
            target_ref=ref("claim", record),
            original_data={
                "kind": "measurement",
                "predicate": "duration",
                "value": record.value,
                "label": label,
                "unit": "min",
                "period": "morning",
                "basis": "duration",
            },
            status=Evidence.Status.VERIFIED,
            provenance_value={"producer": "host"},
        )
    request = make(
        book,
        "I07",
        "chart",
        scope,
        scope,
        [answer],
        {
            "unit": "min",
            "period": "morning",
            "items": [
                {"label": label, "value": record.value, "claim_ref": ref("claim", record)}
                for label, record in zip(("first", "second"), records, strict=True)
            ],
        },
    )
    visual = make(book, "V01", "context", asset, scope, [asset], {"asset_id": asset})
    assert evidence(book, visual, "document")
    if context_only:
        unavailable(book, request)
    else:
        assert evidence(book, request)
