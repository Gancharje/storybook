"""Evidence-bound local infographic preparation; no publication side effects."""

from dataclasses import replace

import pytest
from django.conf import settings

from tests.test_artwork_production import approve
from tests.test_artwork_production import claim as photo_job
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
from travelbook.artwork import services as artwork
from travelbook.artwork.graphics import preparation, svg
from travelbook.catalog.models import ProductionRecord
from travelbook.core.errors import ApiError
from travelbook.knowledge import services
from travelbook.knowledge.models import Evidence, ObjectCandidate
from travelbook.trips import corpus as trip_corpus

pytestmark = [pytest.mark.django_db(transaction=True), runs_the_handler]


def prepared(book, kind, role, subject, scope, sources, payload):
    return approve(book.trip, make(book, kind, role, subject, scope, sources, payload))


def render(book, request, **kwargs):
    return preparation.prepare(book.trip, request.pk, book.trip.current_revision, **kwargs)


def test_frozen_number_has_no_period_even_with_measurement_evidence(facts):
    book, answer, scope = facts
    record = claim(book, answer, scope, scope, "duration", 3)
    verified_measurement(book, answer, record, label="Walk")
    request = prepared(
        book,
        "I04",
        "number",
        scope,
        scope,
        [answer],
        {"claim_ref": ref("claim", record), "value": 3, "unit": "min", "label": "Walk"},
    )
    with pytest.raises(ApiError, match="period"):
        render(book, request)


def test_chart_common_basis_is_authenticated(facts):
    book, answer, scope = facts
    records = [claim(book, answer, scope, scope, "height", value) for value in (-2, 0, 2)]
    for index, record in enumerate(records):
        verified_measurement(book, answer, record, label=str(index), unit="m", basis="height")
    payload = {
        "unit": "m",
        "period": "morning",
        "items": [
            {"label": str(index), "value": record.value, "claim_ref": ref("claim", record)}
            for index, record in enumerate(records)
        ],
    }
    request = prepared(book, "I07", "chart", scope, scope, [answer], payload)
    result = render(book, request, width=160, height=100)
    assert result.data and result.manifest["renderer_options"]["facts"]["basis"] == "height"
    verified_measurement(book, answer, records[-1], label="2", unit="m", basis="other")
    with pytest.raises(ApiError):
        render(book, request, width=160, height=100)


def test_process_order_or_text(facts):
    book, answer, scope = facts
    records = [claim(book, answer, scope, scope, "action", name) for name in ("First", "Second")]
    payload = {
        "steps": [{"claim_ref": ref("claim", record), "label": record.value} for record in records]
    }
    missing = prepared(book, "I08", "process", scope, scope, [answer], payload)
    assert render(book, missing).fallback == "text"
    order = claim(book, answer, scope, scope, "process_steps", ["First", "Second"])
    request = prepared(book, "I08", "process", scope, scope, [answer, ref("claim", order)], payload)
    result = render(book, request, height=60)
    assert result.data
    assert [e.text for e in svg.parse(result.data)[1].iter("text")] == ["1. First", "2. Second"]


def test_palette_reconstruction_legacy_and_tamper(book, private_media):
    scope = ref("topic", book.topics[0])
    assets = book.uploads
    request = prepared(
        book, "I06", "palette", scope, scope, assets, {"asset_ids": assets, "count": 3}
    )
    revision = book.trip.current_revision
    before = Evidence.objects.count(), trip_corpus.generation(book.trip)
    with pytest.raises(ApiError, match="Measured swatches"):
        services.materialization_evidence(
            book.trip, request.pk, "diagram", expected_revision=revision
        )
    result = render(book, request)
    assert result.data and len(result.manifest["renderer_options"]["facts"]["swatches"]) == 3
    assert preparation.reconstruct(book.trip, request.pk, revision, result) == result
    with pytest.raises(ApiError, match="reconstruction differs"):
        preparation.reconstruct(
            book.trip, request.pk, revision, replace(result, data=b"substituted")
        )
    assert (Evidence.objects.count(), trip_corpus.generation(book.trip)) == before
    with pytest.raises(ApiError, match="Measured swatches"):
        services.materialization_evidence(
            book.trip, request.pk, "diagram", expected_revision=revision
        )
    row = book.photos_of()[assets[0]]
    (settings.MEDIA_ROOT_PRIVATE / row.original_key).write_bytes(b"substituted")
    with pytest.raises(ApiError):
        preparation.reconstruct(book.trip, request.pk, revision, result)


def test_callout_displayed_binding_and_stale_refusal(facts, private_media):
    book, answer, scope = facts
    asset = book.uploads[0]
    obj = ObjectCandidate.objects.filter(trip=book.trip, asset_ref=asset).first()
    subject = ref("object", obj)
    detail = claim(book, answer, subject, scope, "detail", "Detail")
    photo = prepared(book, "V01", "hero", asset, asset, [asset], {"asset_id": asset})
    request = prepared(
        book,
        "I05",
        "callout",
        subject,
        scope,
        [answer],
        {"subject_ref": subject, "claim_ref": ref("claim", detail), "text": "Detail"},
    )
    row = book.photos_of()[asset]
    component = artwork.produce(photo_job(book.trip, photo, (row.width, row.height)))
    record = ProductionRecord.objects.get(component=component)
    # A full-frame display with exact output aspect, in a fixed callout canvas.
    w, h = row.width, row.height
    placement = {
        "component_ref": ref("component", component),
        "cache_key": record.cache_key,
        "content_hash": component.content_hash,
        "rect_um": [0, 0, w * 100, h * 100],
        "clip_um": [0, 0, w * 100, h * 100],
    }
    width, height = max(100, w / 10 + 5), max(100, h / 10 + 20)
    result = render(book, request, width=width, height=height, displayed=placement)
    assert (
        result.data
        and result.manifest["renderer_options"]["facts"]["anchor"]["subject_ref"] == subject
    )
    assert (
        render(
            book,
            request,
            width=width,
            height=height,
            displayed=placement | {"content_hash": "0" * 64},
        ).fallback
        == "caption"
    )
    assert (
        render(
            book,
            request,
            width=width,
            height=height,
            displayed=placement | {"clip_um": [0, 0, 1, 1]},
        ).fallback
        == "caption"
    )
    (settings.MEDIA_ROOT_PRIVATE / component.file_key).write_bytes(b"stale displayed content")
    assert (
        render(book, request, width=width, height=height, displayed=placement).fallback == "caption"
    )
    with pytest.raises(ApiError):
        preparation.reconstruct(
            book.trip,
            request.pk,
            book.trip.current_revision,
            result,
            width=width,
            height=height,
            displayed=placement,
        )


def test_comparison_qualitative_and_numeric_refusal(facts):
    book, answer, scope = facts
    subjects = book.uploads[:2]
    items = []
    for subject, value in zip(subjects, ("Quiet", "Busy"), strict=True):
        record = claim(book, answer, subject, scope, "atmosphere", value)
        item = {"claim_ref": ref("claim", record), "label": value, "value": value}
        services.append_evidence(
            book.trip,
            source_ref=answer,
            target_ref=ref("claim", record),
            original_text="A first measurement, then a second measurement.",
            status=Evidence.Status.VERIFIED,
            provenance_value={"producer": "host"},
            original_data={
                "kind": "comparison",
                "predicate": "atmosphere",
                "value": value,
                "label": value,
                "basis": "atmosphere",
                "unit": None,
            },
        )
        items.append(item)
    payload = {"basis": "atmosphere", "unit": None, "items": items}
    request = prepared(book, "I09", "comparison", scope, scope, [answer], payload)
    result = render(book, request, height=70)
    assert result.data and b"Qualitative" in result.data
    mixed = prepared(book, "I09", "comparison", scope, scope, [answer], payload | {"unit": "km"})
    with pytest.raises(ApiError):
        render(book, mixed, height=70)
    numeric = claim(book, answer, subjects[0], scope, "atmosphere", 3)
    request = prepared(
        book,
        "I09",
        "comparison",
        scope,
        scope,
        [answer],
        payload
        | {"items": [items[0] | {"claim_ref": ref("claim", numeric), "value": 3}, items[1]]},
    )
    with pytest.raises(ApiError):
        render(book, request, height=70)
