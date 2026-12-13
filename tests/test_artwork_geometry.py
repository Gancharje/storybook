"""Offline production primitives: asymmetric synthetic originals, never fixtures as output."""

import struct
from dataclasses import replace
from hashlib import sha256
from io import BytesIO
from uuid import uuid4

import pytest
from PIL import Image, ImageCms, ImageDraw, ImageFile, features

from travelbook.artwork import interface, photos
from travelbook.core.errors import ApiError
from travelbook.trips import images


def digest(data):
    return sha256(data).hexdigest()


def picture(*, size=(320, 240), orientation=1, profile=None, color="red"):
    with Image.new("RGB", size, "blue") as image:
        ImageDraw.Draw(image).rectangle((0, 0, size[0] // 2 - 1, size[1] // 2 - 1), fill=color)
        exif = Image.Exif()
        exif[274] = orientation
        output = BytesIO()
        kwargs = {} if profile is None else {"icc_profile": profile}
        image.save(output, "PNG", exif=exif, **kwargs)
        return output.getvalue()


def source(original, *, asset_ref=None):
    normalized = images.normalize(original, max_pixels=50_000_000)
    return interface.SourceAsset(
        asset_ref=asset_ref or f"asset:{uuid4()}",
        original_hash=digest(original),
        proxy_hash=digest(normalized.proxy),
        oriented_size=(normalized.width, normalized.height),
        open_original=lambda: BytesIO(original),
        open_proxy=lambda: BytesIO(normalized.proxy),
    )


def request_for(asset):
    return interface.ProductionRequest(
        trip_id=str(uuid4()),
        request_id=str(uuid4()),
        revision=1,
        corpus_generation=0,
        component_type="V01",
        source_refs=(asset.asset_ref,),
        request_digest="a" * 64,
    )


def produce(request, asset, *, size=(120, 120), constraints=None, key="synthetic-key"):
    return interface.produce(
        request, size, size, (asset,), (constraints or interface.PhotoConstraints(),), key
    )


def test_adapter_identity_reuses_only_exact_input(monkeypatch):
    asset = source(picture())
    request = request_for(asset)
    first = produce(request, asset)
    assert interface.capabilities().component_types == ("V01", "V06", "V07", "V10", "V12")
    assert first.content_hash == digest(first.data)
    assert produce(request, asset) is first
    changed = produce(request, asset, size=(100, 100))
    assert changed is not first
    assert changed.configuration_hash != first.configuration_hash
    assert changed.input_identity != first.input_identity
    changed_again = produce(
        request, asset, size=(100, 100), constraints=interface.PhotoConstraints(fit="contain")
    )
    assert changed_again.configuration_hash != changed.configuration_hash
    assert changed_again.input_identity != changed.input_identity
    another_key = produce(
        request,
        asset,
        size=(100, 100),
        constraints=interface.PhotoConstraints(fit="contain"),
        key="another-key",
    )
    assert another_key.input_identity != changed_again.input_identity
    assert another_key.configuration_hash == changed_again.configuration_hash
    assert another_key is not changed_again
    different_pixels = source(picture(color="green"), asset_ref=asset.asset_ref)
    different = produce(request, different_pixels)
    assert different.input_identity != first.input_identity
    assert different.content_hash != first.content_hash
    monkeypatch.setattr(interface, "PRODUCTION_VERSION", "synthetic-next")
    later = produce(request, different_pixels)
    assert later.configuration_hash != different.configuration_hash
    assert later is not different


def test_configuration_identity_binds_every_effective_member():
    cfg = interface.effective_configuration((1, 1), (100, 100), (interface.PhotoConstraints(),))
    changes = {
        "aspect": (2, 1),
        "target_pixels": (101, 100),
        "padding": (0, 0, 0),
        "resampling": "other",
        "encoding": "other",
        "color_policy": "other",
        "montage_version": "other",
        "montage_gutter": 9,
        "constraints": (interface.PhotoConstraints(protected_boxes=((0, 0, 0.5, 0.5),)),),
        "backend_version": "other",
        "weights_version": "other",
        "production_version": "other",
        "encoder_version": "other",
        "resource_limits": (1, 2, 3, 4, 5, 6),
    }
    for field, value in changes.items():
        assert interface.configuration_identity(replace(cfg, **{field: value})) != (
            interface.configuration_identity(cfg)
        ), field


def test_cache_hit_still_checks_actual_source_and_proxy():
    asset = source(picture())
    request = request_for(asset)
    produce(request, asset)
    for field, loader in (
        ("open_original", lambda: BytesIO(picture(color="green"))),
        ("open_proxy", lambda: BytesIO(b"wrong proxy")),
    ):
        with pytest.raises(ApiError) as caught:
            produce(request, replace(asset, **{field: loader}))
        assert caught.value.code == "source_mismatch"


def test_exif_six_box_matches_oriented_proxy_and_original():
    asset = source(picture(orientation=6))
    with photos.decoded_source(asset) as decoded:
        assert decoded.orientation == 6
        assert decoded.image.size == (240, 320)
        # Top-left red quadrant of the unrotated original is top-right now.
        box = photos.pixel_box((0.5, 0, 1, 0.5), decoded.image.size)
        assert box == (120, 0, 240, 160)
        with decoded.image.crop(box) as selected:
            assert selected.getpixel((60, 80)) == (255, 0, 0)
    with asset.open_proxy() as stream, Image.open(stream) as proxy:
        red, green, blue = proxy.getpixel((180, 80))
        assert red > 230 and green < 25 and blue < 25
    assert photos.pixel_box((0.101, 0.101, 0.501, 0.501), (100, 100)) == (10, 10, 51, 51)


@pytest.mark.parametrize(
    "bbox",
    [
        (float("nan"), 0, 1, 1),
        (0, 0, float("inf"), 1),
        (0.8, 0, 0.2, 1),
        (0, 0.5, 1, 0.5),
        (-0.1, 0, 1, 1),
        (0, 0, 1.1, 1),
        (True, 0, 1, 1),
        (0, 0, 1),
    ],
)
def test_malformed_protection_boxes_refused(bbox):
    with pytest.raises(ApiError) as caught:
        photos.pixel_box(bbox, (320, 240))
    assert caught.value.code == "invalid_bbox"
    with pytest.raises(ApiError) as caught:
        photos.plan_geometry(
            (320, 240), (120, 120), interface.PhotoConstraints(protected_boxes=(bbox,))
        )
    assert caught.value.code == "invalid_bbox"


def test_proxy_correspondence_and_dimensions_are_verified():
    asset = source(picture())
    wrong = source(picture(color="green"))
    for changed in (
        replace(asset, oriented_size=(240, 320)),
        replace(asset, open_proxy=wrong.open_proxy, proxy_hash=wrong.proxy_hash),
    ):
        with pytest.raises(ApiError) as caught, photos.decoded_source(changed):
            pytest.fail("unverified image reached geometry")
        assert caught.value.code == "source_mismatch"


def test_color_managed_reproducibility_and_original_unchanged(tmp_path):
    profile = ImageCms.ImageCmsProfile(ImageCms.createProfile("sRGB")).tobytes()
    original = picture(profile=profile, orientation=6)
    path = tmp_path / "synthetic.png"
    path.write_bytes(original)
    asset = replace(source(original), open_original=lambda: path.open("rb"))
    first = produce(request_for(asset), asset)
    second = produce(request_for(asset), asset)
    assert first.content_hash == second.content_hash == digest(first.data)
    assert first.data == second.data and first.data != original
    assert path.read_bytes() == original and digest(path.read_bytes()) == asset.original_hash
    with Image.open(BytesIO(first.data)) as rendered:
        assert rendered.size == (120, 120)
        assert rendered.mode == "RGB"
        assert not rendered.getexif()
        assert "icc_profile" not in rendered.info
    with photos.decoded_source(asset) as decoded:
        assert decoded.color_policy == "icc_to_srgb"


def test_malformed_icc_is_named_error():
    asset = source(picture(profile=b"not an ICC profile"))
    with pytest.raises(ApiError) as caught:
        produce(request_for(asset), asset)
    assert caught.value.code == "invalid_icc"


def test_input_limits_before_decode(monkeypatch):
    asset = source(picture())
    data = b"x" * 1025
    too_large = replace(asset, original_hash=digest(data), open_original=lambda: BytesIO(data))
    monkeypatch.setattr(interface, "MAX_INPUT_BYTES", 1024)
    with pytest.raises(ApiError) as caught:
        photos.read_source(too_large)
    assert caught.value.code == "input_limit"
    monkeypatch.setattr(interface, "MAX_INPUT_BYTES", 20 * 1024 * 1024)
    monkeypatch.setattr(interface, "MAX_INPUT_PIXELS", 100)
    with pytest.raises(ApiError) as caught, photos.decoded_source(asset):
        pytest.fail("oversized image decoded")
    assert caught.value.code == "input_limit"
    # A small claimed size must not let an oversized actual header through.
    changed = replace(asset, oriented_size=(1, 1))
    with pytest.raises(ApiError) as caught, photos.decoded_source(changed):
        pytest.fail("oversized original header reached the decoder")
    assert caught.value.code == "input_limit"


@pytest.mark.parametrize("size", [(4097, 1), (4096, 4096), (0, 100), (True, 100)])
def test_target_bounds_refused_before_any_source_open_or_canvas(monkeypatch, size):
    asset = source(picture())
    request = request_for(asset)

    def never(*args, **kwargs):
        pytest.fail("allocated or read before target validation")

    asset = replace(asset, open_original=never, open_proxy=never)
    monkeypatch.setattr(Image, "new", never)
    with pytest.raises(ApiError) as caught:
        produce(request, asset, size=size)
    assert caught.value.code == "target_limit"


def test_named_resource_limits_and_bounded_encoder():
    assert interface.MAX_INPUT_BYTES == 20 * 1024 * 1024
    assert interface.MAX_INPUT_PIXELS == 50_000_000
    assert interface.MAX_MONTAGE_CELLS == 4
    assert interface.MAX_OUTPUT_EDGE == 4096
    assert interface.MAX_OUTPUT_PIXELS == 16_000_000
    assert interface.MAX_ENCODED_BYTES == 64 * 1024 * 1024
    assert interface.MAX_WORKING_BYTES > 0
    with pytest.raises(ApiError) as caught:
        interface.validate_source_count(5)
    assert caught.value.code == "source_limit"
    with pytest.raises(ApiError) as caught:
        interface.validate_working_size((50_000_000, 1), (4096, 3906))
    assert caught.value.code == "working_limit"
    with pytest.raises(ApiError) as caught:
        photos.BoundedOutput(4).write(b"12345")
    assert caught.value.code == "output_limit"


def test_unknown_or_impossible_protection_contains_with_white_padding():
    asset = source(picture(size=(320, 160)))
    for constraints in (
        interface.PhotoConstraints(protected_boxes=(None,)),
        interface.PhotoConstraints(protected_boxes=((0, 0, 1, 1),)),
    ):
        artifact = produce(request_for(asset), asset, constraints=constraints)
        assert artifact.geometry.fit_mode == "contain"
        assert artifact.geometry.source_rectangle == (0, 0, 320, 160)
        assert artifact.geometry.destination_rectangle == (0, 30, 120, 90)
        assert artifact.geometry.effective_source_pixels == (320, 160)
        assert artifact.geometry.padding == (255, 255, 255)
        with Image.open(BytesIO(artifact.data)) as rendered:
            assert rendered.getpixel((60, 10)) == (255, 255, 255)
            assert rendered.getpixel((60, 110)) == (255, 255, 255)
            assert rendered.getpixel((20, 45)) == (255, 0, 0)


def test_crop_contains_all_known_protection_and_uses_focal_box():
    constraints = interface.PhotoConstraints(
        protected_boxes=((0.7, 0.2, 0.95, 0.8),), focal_box=(0.8, 0.4, 0.9, 0.6)
    )
    geometry = photos.plan_geometry((320, 160), (120, 120), constraints)
    assert geometry.fit_mode == "cover"
    assert geometry.source_rectangle == (160, 0, 320, 160)
    assert geometry.destination_rectangle == (0, 0, 120, 120)
    opposing = replace(constraints, focal_box=None, focal_point=(0, 0.5))
    geometry = photos.plan_geometry((320, 160), (120, 120), opposing)
    assert geometry.fit_mode == "contain"
    assert geometry.fallback_reason == "protected_crop_fallback"


def test_missing_detail_anchor_and_no_invented_resolution():
    with pytest.raises(ApiError) as caught:
        photos.plan_geometry((320, 240), (120, 120), interface.PhotoConstraints(), detail=True)
    assert caught.value.code == "missing_anchor"
    for fit in ("cover", "contain"):
        asset = source(picture(size=(30, 20)))
        with pytest.raises(ApiError) as caught:
            produce(request_for(asset), asset, constraints=interface.PhotoConstraints(fit=fit))
        assert caught.value.code == "insufficient_resolution"
    geometry = photos.plan_geometry(
        (300, 150), (120, 120), interface.PhotoConstraints(fit="contain")
    )
    assert geometry.effective_source_pixels == (300, 150)
    assert geometry.destination_rectangle == (0, 30, 120, 90)
    # PPI requires a physical placement, not an arbitrary image-header DPI.
    assert photos.resolution_warning(geometry, (10.16, 5.08)) is None
    assert photos.resolution_warning(geometry, (25.4, 12.7)) == "below_300_ppi"


@pytest.mark.parametrize("library", ["jpg", "zlib", "webp", "littlecms2"])
def test_real_decoder_versions_are_bound_to_configuration_and_reuse(monkeypatch, library):
    asset = source(picture())
    request = request_for(asset)
    first = produce(request, asset)
    constraints = (interface.PhotoConstraints(),)
    before = interface.effective_configuration((1, 1), (120, 120), constraints)
    real_version = features.version

    def changed_version(name):
        return "synthetic-version-change" if name == library else real_version(name)

    monkeypatch.setattr(features, "version", changed_version)
    after = interface.effective_configuration((1, 1), (120, 120), constraints)
    assert interface.configuration_identity(before) != interface.configuration_identity(after)
    second = produce(request, asset)
    assert second.configuration_hash != first.configuration_hash
    assert second.input_identity != first.input_identity
    assert second is not first
    assert second.data == first.data


def linear_rgb_profile():
    """Synthetic linear-light RGB profile: sRGB primaries, identity TRCs.

    Retain the standard sRGB profile's matrix, white point and ICC header,
    but replace its three tone-response curves with ICC curveType identity.
    Rebuild the tag directory and offsets, without relying on the production
    transform to calculate the expected output.
    """
    original = ImageCms.ImageCmsProfile(ImageCms.createProfile("sRGB")).tobytes()
    count = struct.unpack_from(">I", original, 128)[0]
    tags = []
    for index in range(count):
        name, offset, length = struct.unpack_from(">4sII", original, 132 + 12 * index)
        data = original[offset : offset + length]
        if name in (b"rTRC", b"gTRC", b"bTRC"):
            data = b"curv" + bytes(8)  # curveType, reserved, count=0 (identity).
        tags.append((name, data))
    header = bytearray(original[:128])
    header[84:100] = bytes(16)  # The old profile ID no longer describes the bytes.
    directory = bytearray(struct.pack(">I", count))
    payload = bytearray()
    for name, data in tags:
        offset = 132 + 12 * count + len(payload)
        directory.extend(struct.pack(">4sII", name, offset, len(data)))
        payload.extend(data)
        payload.extend(bytes((-len(data)) % 4))
    struct.pack_into(">I", header, 0, len(header) + len(directory) + len(payload))
    return bytes(header + directory + payload)


def test_linear_rgb_profile_changes_measured_pixels():
    # Linear-light channel 64/255 -> sRGB ~137, 128/255 -> ~188,
    # 192/255 -> ~225, from 255*(1.055*(channel/255)**(1/2.4)-0.055).
    profile = linear_rgb_profile()
    original = picture(size=(240, 240), profile=profile, color=(64, 128, 192))
    asset = source(original)
    artifact = produce(request_for(asset), asset)
    with Image.open(BytesIO(artifact.data)) as rendered:
        pixel = rendered.getpixel((20, 20))
        assert all(
            abs(actual - expected) <= 3
            for actual, expected in zip(pixel, (137, 188, 225), strict=True)
        )
        assert pixel != (64, 128, 192)
    assert artifact.color_policy == "icc_to_srgb"


def test_encoded_limit_is_enforced_by_produce(monkeypatch):
    asset = source(picture())
    request = request_for(asset)
    first = produce(request, asset)
    assert len(first.data) > 32
    monkeypatch.setattr(interface, "MAX_ENCODED_BYTES", 32)
    with pytest.raises(ApiError) as caught:
        produce(request, asset)
    assert caught.value.code == "output_limit"


def test_actual_oversized_header_is_refused_before_pixel_decode(monkeypatch):
    asset = source(picture())
    # The descriptor fits the lowered bound; the actual PNG header does not.
    asset = replace(asset, oriented_size=(1, 1))
    monkeypatch.setattr(interface, "MAX_INPUT_PIXELS", 100)
    calls = []

    def never_decode(*args, **kwargs):
        calls.append("decode")
        pytest.fail("oversized raster reached pixel decode")

    monkeypatch.setattr(ImageFile.ImageFile, "load", never_decode)
    monkeypatch.setattr(Image.Image, "load", never_decode)
    monkeypatch.setattr(Image, "new", never_decode)
    with pytest.raises(ApiError) as caught:
        produce(request_for(asset), asset)
    assert caught.value.code == "input_limit"
    assert calls == []


@pytest.mark.parametrize(
    ("orientation", "expected_size", "bbox"),
    [
        (2, (2600, 1200), (0.5, 0, 1, 0.5)),
        (4, (2600, 1200), (0, 0.5, 0.5, 1)),
        (5, (1200, 2600), (0, 0, 0.5, 0.5)),
        (7, (1200, 2600), (0.5, 0.5, 1, 1)),
    ],
)
def test_mirrored_large_original_matches_downscaled_proxy(orientation, expected_size, bbox):
    asset = source(picture(size=(2600, 1200), orientation=orientation))
    with photos.decoded_source(asset) as decoded:
        assert decoded.image.size == expected_size
        assert decoded.orientation == orientation
        box = photos.pixel_box(bbox, expected_size)
        with decoded.image.crop(box) as selected:
            assert selected.getpixel((selected.width // 2, selected.height // 2)) == (255, 0, 0)
    with asset.open_proxy() as stream, Image.open(stream) as proxy:
        assert max(proxy.size) == 2048
        box = photos.pixel_box(bbox, proxy.size)
        red, green, blue = proxy.getpixel(((box[0] + box[2]) // 2, (box[1] + box[3]) // 2))
        assert red > 230 and green < 25 and blue < 25


def test_multiple_disjoint_protected_boxes_are_all_preserved():
    size = (320, 160)
    boxes = ((0.05, 0.1, 0.15, 0.3), (0.85, 0.7, 0.95, 0.9))
    constraints = interface.PhotoConstraints(protected_boxes=boxes)
    geometry = photos.plan_geometry(size, (120, 120), constraints)
    assert geometry.fit_mode == "contain"
    assert geometry.source_rectangle == (0, 0, 320, 160)
    nearby = replace(constraints, protected_boxes=(boxes[0], (0.35, 0.7, 0.45, 0.9)))
    geometry = photos.plan_geometry(size, (120, 120), nearby)
    assert geometry.fit_mode == "cover"
    x0, y0, x1, y1 = geometry.source_rectangle
    for box in nearby.protected_boxes:
        left, top, right, bottom = photos.pixel_box(box, size)
        assert x0 <= left < right <= x1 and y0 <= top < bottom <= y1
