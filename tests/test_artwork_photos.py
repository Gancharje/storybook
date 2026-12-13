"""Real local producer preparation, including current documentary rights."""

from dataclasses import replace
from io import BytesIO

import pytest
from PIL import Image

from tests.l2 import paid_calls_outside_a_transaction as paid_calls_outside_a_transaction
from tests.l2 import runs_the_handler
from tests.test_artwork_geometry import picture, request_for, source
from tests.test_interview_kit import book as book
from tests.test_interview_kit import models_in_settings as models_in_settings
from tests.test_materialization_evidence import make
from travelbook.artwork import interface, photos
from travelbook.catalog import lifecycle
from travelbook.core.errors import ApiError
from travelbook.core.storage import LocalStorage
from travelbook.knowledge import services as knowledge


def prepare(kind, assets, target, constraints, *, request=None):
    if request is None:
        request = replace(
            request_for(assets[0]),
            component_type=kind,
            source_refs=tuple(asset.asset_ref for asset in assets),
        )
    return interface.produce(request, target, target, assets, constraints, "local-test")


def refusal(code, *args, **kwargs):
    with pytest.raises(ApiError) as caught:
        prepare(*args, **kwargs)
    assert caught.value.code == code


def test_v01_exact_hero_binding_and_protected_union():
    hero = source(picture(size=(320, 160)))
    other = source(picture(size=(320, 160), color="green"))
    request = request_for(hero)
    constraints = (
        interface.PhotoConstraints(
            protected_boxes=((0, 0, 0.2, 0.4), (0.8, 0.6, 1, 1)),
        ),
    )
    result = prepare("V01", (hero,), (120, 120), constraints, request=request)
    assert result.component_type == "V01"
    assert result.request_id == request.request_id
    assert result.source_refs == (hero.asset_ref,)
    assert result.original_hash == hero.original_hash
    assert result.cells[0].original_hash == hero.original_hash
    assert result.geometry.fit_mode == "contain"
    assert result.geometry.source_rectangle == (0, 0, 320, 160)
    refusal("invalid_sources", "V01", (other,), (120, 120), constraints, request=request)
    # Even identical pixel bytes under a different asset ID cannot substitute.
    alias = replace(hero, asset_ref=other.asset_ref)
    refusal("invalid_sources", "V01", (alias,), (120, 120), constraints, request=request)


def test_v06_ordered_manifest_and_secondary_cell_protection():
    first = source(picture(size=(320, 160), color="red"))
    second = source(picture(size=(320, 160), color="lime"))
    assets = (first, second)
    request = replace(
        request_for(first), component_type="V06", source_refs=(first.asset_ref, second.asset_ref)
    )
    constraints = (
        interface.PhotoConstraints(),
        interface.PhotoConstraints(protected_boxes=((0, 0, 1, 1),)),
    )
    result = prepare("V06", assets, (248, 120), constraints, request=request)
    assert result.representation == "montage"
    assert result.source_refs == request.source_refs
    assert result.output_dimensions == (248, 120)
    assert result.source_ref is None and result.geometry is None
    left, right = result.cells
    assert left.cell_rectangle == (0, 0, 120, 120)
    assert right.cell_rectangle == (128, 0, 248, 120)
    assert (left.original_hash, right.original_hash) == (first.original_hash, second.original_hash)
    assert left.geometry.source_rectangle == (80, 0, 240, 160)
    assert left.geometry.fit_mode == "cover"
    assert right.geometry.source_rectangle == (0, 0, 320, 160)
    assert right.geometry.fit_mode == "contain"
    assert right.destination_rectangle == (128, 30, 248, 90)
    with Image.open(BytesIO(result.data)) as rendered:
        assert rendered.getpixel((124, 60)) == (255, 255, 255)
        assert rendered.getpixel((20, 20)) == (255, 0, 0)
        assert rendered.getpixel((145, 45)) == (0, 255, 0)
        assert rendered.getpixel((145, 10)) == (255, 255, 255)
    assert prepare("V06", assets, (248, 120), constraints, request=request) is result
    refusal("invalid_sources", "V06", assets[::-1], (248, 120), constraints, request=request)
    # Removing a secondary protection cannot reuse the previous artifact.
    cropped = prepare(
        "V06", assets, (248, 120), (constraints[0], interface.PhotoConstraints()), request=request
    )
    assert cropped.configuration_hash != result.configuration_hash
    assert cropped.cells[1].geometry.fit_mode == "cover"
    assert cropped.content_hash != result.content_hash


def test_v06_aggregate_bound_before_any_source_or_canvas(monkeypatch):
    first, second = source(picture()), source(picture(color="lime"))
    target = (248, 120)
    # Each source and even the full target pass the single-photo estimate.
    allowance = (
        24 * 320 * 240
        + 16 * target[0] * target[1]
        + 2 * interface.MAX_INPUT_BYTES
        + 2 * interface.MAX_ENCODED_BYTES
    )
    monkeypatch.setattr(interface, "MAX_WORKING_BYTES", allowance)
    interface.validate_working_size(first.oriented_size, target)

    def never(*args, **kwargs):
        pytest.fail("montage allocated or opened a source before aggregate admission")

    assets = tuple(
        replace(asset, open_original=never, open_proxy=never) for asset in (first, second)
    )
    monkeypatch.setattr(Image, "new", never)
    refusal("working_limit", "V06", assets, target, (interface.PhotoConstraints(),) * 2)


def test_v06_fixed_four_cells_and_sequential_source_decode(monkeypatch):
    assets = tuple(source(picture(color=color)) for color in ("red", "lime", "yellow", "white"))
    from contextlib import contextmanager

    real = photos.decoded_source
    active = []

    @contextmanager
    def tracked(asset, **kwargs):
        assert not active
        active.append(asset.asset_ref)
        try:
            with real(asset, **kwargs) as decoded:
                yield decoded
        finally:
            active.pop()

    monkeypatch.setattr(photos, "decoded_source", tracked)
    result = prepare("V06", assets, (248, 248), (interface.PhotoConstraints(),) * 4)
    assert tuple(cell.cell_rectangle for cell in result.cells) == (
        (0, 0, 120, 120),
        (128, 0, 248, 120),
        (0, 128, 120, 248),
        (128, 128, 248, 248),
    )
    assert result.source_refs == tuple(asset.asset_ref for asset in assets)
    assert not active
    refusal(
        "source_limit",
        "V06",
        (*assets, source(picture())),
        (248, 248),
        (interface.PhotoConstraints(),) * 5,
    )


def test_v07_single_wide_original_never_stitches():
    first = source(picture(size=(480, 240)))
    other = source(picture(size=(480, 240), color="lime"))
    result = prepare("V07", (first,), (240, 80), (interface.PhotoConstraints(),))
    assert result.source_refs == (first.asset_ref,)
    assert result.geometry.fit_mode == "cover"
    assert result.geometry.source_rectangle == (0, 40, 480, 200)
    assert result.output_dimensions == (240, 80)
    refusal(
        "invalid_sources", "V07", (first, other), (240, 80), (interface.PhotoConstraints(),) * 2
    )


def test_v10_anchored_detail_and_honest_original_fallback():
    asset = source(picture(size=(320, 240)))
    from uuid import uuid4

    request = replace(request_for(asset), component_type="V10", anchor_ref=f"object:{uuid4()}")
    constraints = (interface.PhotoConstraints(detail_box=(0.1, 0.1, 0.3, 0.3)),)
    result = prepare("V10", (asset,), (80, 80), constraints, request=request)
    assert result.representation == "detail"
    assert result.anchor_ref == request.anchor_ref
    assert result.source_refs == (asset.asset_ref,)
    assert result.geometry.source_rectangle == (24, 8, 104, 88)
    assert result.geometry.fallback_reason is None
    with Image.open(BytesIO(result.data)) as rendered:
        assert rendered.getpixel((40, 40)) == (255, 0, 0)
    missing = prepare("V10", (asset,), (80, 80), (interface.PhotoConstraints(),), request=request)
    assert missing.representation == "original_fallback"
    assert missing.anchor_ref is None
    assert missing.geometry.fallback_reason == "missing_anchor"
    assert missing.geometry.source_rectangle == (0, 0, 320, 240)
    assert missing.geometry.destination_rectangle == (0, 10, 80, 70)
    protected = prepare(
        "V10",
        (asset,),
        (80, 80),
        (replace(constraints[0], protected_boxes=((0, 0, 1, 1),)),),
        request=request,
    )
    assert protected.representation == "original_fallback"
    assert protected.anchor_ref is None
    assert protected.geometry.fallback_reason
    assert protected.geometry.source_rectangle == (0, 0, 320, 240)


@pytest.mark.django_db(transaction=True)
@runs_the_handler
@pytest.mark.parametrize(
    "case",
    ["missing_rights", "false_rights", "wrong_hash", "missing_legibility", "too_small", "success"],
)
def test_v12_requires_current_rights_and_legibility(book, settings, case):
    asset_ref = book.uploads[0]
    row = book.photos_of()[asset_ref]
    storage = LocalStorage(settings.MEDIA_ROOT_PRIVATE)
    with storage.open(row.proxy_key) as proxy:
        proxy_data = proxy.read()
    from tests.test_artwork_geometry import digest

    asset = interface.SourceAsset(
        asset_ref=asset_ref,
        original_hash=row.content_hash,
        proxy_hash=digest(proxy_data),
        oriented_size=(row.width, row.height),
        open_original=lambda: storage.open(row.original_key),
        open_proxy=lambda: storage.open(row.proxy_key),
    )
    request = make(
        book,
        "V12",
        "artifact",
        asset_ref,
        asset_ref,
        [asset_ref],
        {"asset_id": asset_ref, "object_ref": None},
    )
    lifecycle.transition(
        book.trip, request.pk, "approved", expected_revision=book.trip.current_revision
    )

    def proof(data):
        return knowledge.append_evidence(
            book.trip,
            source_ref=asset_ref,
            target_ref=f"request:{request.pk}",
            status="verified",
            original_data=data,
            provenance_value={"producer": "host"},
        )

    if case != "missing_rights":
        proof(
            {
                "kind": "verified_artifact",
                "asset_ref": asset_ref,
                "object_ref": None,
                "rights_confirmed": case != "false_rights",
                "content_hash": "0" * 64 if case == "wrong_hash" else row.content_hash,
            }
        )
    if case != "missing_legibility":
        proof(
            {
                "kind": "verified_artifact_legibility",
                "asset_ref": asset_ref,
                "object_ref": None,
                "content_hash": row.content_hash,
                "minimum_content_pixels": [240, 160],
            }
        )
    projection = replace(
        request_for(asset),
        trip_id=str(book.trip.pk),
        request_id=str(request.pk),
        revision=book.trip.current_revision,
        component_type="V12",
        evidence_trip=book.trip,
    )
    args = (
        "V12",
        (asset,),
        (120, 80) if case == "too_small" else (240, 160),
        (interface.PhotoConstraints(),),
    )
    if case != "success":
        refusal("component_unavailable", *args, request=projection)
        return
    with asset.open_original() as original:
        original_bytes = original.read()
    result = prepare(*args, request=projection)
    assert result.representation == "artifact"
    assert result.source_refs == (asset_ref,)
    assert result.original_hash == row.content_hash
    assert result.geometry.source_rectangle == (0, 0, row.width, row.height)
    assert result.geometry.destination_rectangle == (0, 0, 240, 160)
    assert result.artifact_evidence_hash
    assert result.content_hash == digest(result.data)
    with asset.open_original() as original:
        assert original.read() == original_bytes
    # Current proof must still be checked on repeated delivery; a contradictory
    # host record does not become an authorized cached artifact.
    proof(
        {
            "kind": "verified_artifact",
            "asset_ref": asset_ref,
            "object_ref": None,
            "rights_confirmed": False,
            "content_hash": row.content_hash,
        }
    )
    refusal("component_unavailable", *args, request=projection)
