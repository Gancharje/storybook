"""Oriented source authentication and bounded, deterministic raster geometry.

Coordinates are normalized XYXY in the full EXIF-oriented photo shown by L1.
No crop is calculated against a raw camera-space rectangle.
"""

from __future__ import annotations

import hashlib
import warnings
from contextlib import contextmanager
from dataclasses import dataclass, replace
from fractions import Fraction
from io import BytesIO, UnsupportedOperation
from math import ceil, floor, gcd, isfinite

from PIL import Image, ImageCms, ImageOps

from travelbook.artwork import interface
from travelbook.core.errors import ApiError
from travelbook.trips import images

_FORMATS = {
    "jpeg": ("JPEG", "MPO"),
    "png": ("PNG",),
    "webp": ("WEBP",),
}


def _error(code, message):
    return interface.refused(code, message)


def _mismatch():
    return _error("source_mismatch", "The original and its analysis proxy do not correspond.")


def _bounded_read(opener, expected):
    try:
        with opener() as handle:
            data = handle.read(interface.MAX_INPUT_BYTES + 1)
    except OSError:
        raise _mismatch() from None
    if not isinstance(data, bytes):
        raise _mismatch()
    if len(data) > interface.MAX_INPUT_BYTES:
        raise _error("input_limit", "The original or proxy exceeds the input byte limit.")
    if not data or hashlib.sha256(data).hexdigest() != expected:
        raise _mismatch()
    return data


def validate_source_size(size):
    if (
        not isinstance(size, tuple)
        or len(size) != 2
        or any(type(n) is not int or n < 1 for n in size)
    ):
        raise _mismatch()
    if size[0] * size[1] > interface.MAX_INPUT_PIXELS:
        raise _error("input_limit", "The original exceeds the input pixel limit.")
    return size


def read_source(asset: interface.SourceAsset):
    validate_source_size(asset.oriented_size)
    return (
        _bounded_read(asset.open_original, asset.original_hash),
        _bounded_read(asset.open_proxy, asset.proxy_hash),
    )


def _authenticate_bytes(asset, original, proxy):
    for data, digest in ((original, asset.original_hash), (proxy, asset.proxy_hash)):
        if not isinstance(data, bytes) or len(data) > interface.MAX_INPUT_BYTES:
            raise _error("input_limit", "The original or proxy exceeds the input byte limit.")
        if not data or hashlib.sha256(data).hexdigest() != digest:
            raise _mismatch()


def _header(image, kind, expected_size, target_pixels):
    if kind is None or image.format not in _FORMATS[kind]:
        raise _error("invalid_image", "The original is not a supported raster.")
    # Do this before verify(), load(), transpose or any image allocation.
    validate_source_size(image.size)
    interface.validate_working_size(image.size, target_pixels)
    orientation = image.getexif().get(274, 1)
    if type(orientation) is not int or not 1 <= orientation <= 8:
        raise _error("invalid_orientation", "The original has an invalid EXIF orientation.")
    oriented_size = image.size[::-1] if orientation in (5, 6, 7, 8) else image.size
    if oriented_size != expected_size:
        raise _mismatch()
    profile = image.info.get("icc_profile")
    if profile is not None and (
        not isinstance(profile, bytes) or not profile or len(profile) > interface.MAX_ICC_BYTES
    ):
        raise _error("invalid_icc", "The original has an invalid or oversized ICC profile.")
    return orientation


def _color_managed(oriented):
    profile = oriented.info.get("icc_profile")
    alpha = None
    color = None
    converted = None
    paper = None
    try:
        if oriented.mode in ("RGBA", "LA", "PA", "RGBa", "La") or "transparency" in oriented.info:
            with oriented.convert("RGBA") as rgba:
                alpha = rgba.getchannel("A")
        if profile is None:
            converted = oriented.convert("RGB")
            policy = "untagged_to_srgb"
        else:
            if oriented.mode in ("CMYK", "LAB", "L"):
                color = oriented.copy()
            elif oriented.mode in ("LA", "La"):
                color = oriented.convert("L")
            else:
                color = oriented.convert("RGB")
            try:
                converted = ImageCms.profileToProfile(
                    color,
                    ImageCms.ImageCmsProfile(BytesIO(profile)),
                    ImageCms.createProfile("sRGB"),
                    outputMode="RGB",
                    renderingIntent=ImageCms.Intent.RELATIVE_COLORIMETRIC,
                )
            except (OSError, ValueError, TypeError, ImageCms.PyCMSError):
                raise _error("invalid_icc", "The original has an invalid ICC profile.") from None
            policy = "icc_to_srgb"
        if alpha is not None:
            paper = Image.new("RGB", converted.size, interface.PADDING)
            paper.paste(converted, (0, 0), alpha)
            converted.close()
            converted, paper = paper, None
        converted.info.clear()
        result, converted = converted, None
        return result, policy
    finally:
        for image in (alpha, color, converted, paper):
            if image is not None:
                image.close()


@dataclass(frozen=True)
class DecodedSource:
    image: Image.Image
    orientation: int
    color_policy: str


@contextmanager
def decoded_source(asset, *, target_pixels=(1, 1), source_bytes=None):
    """Authenticate actual original and exact PR-04 proxy before yielding pixels.

    Reproduce the full-frame analysis proxy with the upload owner's existing
    normalization algorithm; a different proxy, even at matching dimensions,
    does not establish correspondence. Re-encoding drift fails closed rather
    than guessing a crop. Only one original is decoded at a time: proxy
    regeneration releases its images before the color-managed decode.
    """
    target = interface.validate_target(target_pixels)
    validate_source_size(asset.oriented_size)
    interface.validate_working_size(asset.oriented_size, target)
    original, proxy = read_source(asset) if source_bytes is None else source_bytes
    _authenticate_bytes(asset, original, proxy)
    kind = images.sniff(original)
    result = None
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("error", Image.DecompressionBombWarning)
            with Image.open(BytesIO(original)) as probe:
                orientation = _header(probe, kind, asset.oriented_size, target)
            # PNG EXIF access can load pixels. Verify a fresh, bounded stream.
            with Image.open(BytesIO(original)) as probe:
                probe.verify()
            normalized = images.normalize(original, max_pixels=interface.MAX_INPUT_PIXELS)
            if (
                normalized.width,
                normalized.height,
            ) != asset.oriented_size or normalized.proxy != proxy:
                raise _mismatch()
            del normalized
            # The upload normalization and L1 use the first frame.
            with (
                Image.open(BytesIO(original)) as opened,
                ImageOps.exif_transpose(opened) as oriented,
            ):
                if oriented.size != asset.oriented_size:
                    raise _mismatch()
                result, policy = _color_managed(oriented)
    except ApiError:
        raise
    except (Image.DecompressionBombError, Image.DecompressionBombWarning):
        raise _error("input_limit", "The original exceeds the input pixel limit.") from None
    except images.Refused as error:
        code = "input_limit" if error.code == "too_many_pixels" else "invalid_image"
        raise _error(
            code, "The original could not be decoded within the production limits."
        ) from None
    except (OSError, ValueError, TypeError, SyntaxError):
        raise _error("invalid_image", "The original could not be decoded.") from None
    try:
        yield DecodedSource(result, orientation, policy)
    finally:
        result.close()


def _coordinate(value):
    return type(value) in (int, float) and 0 <= value <= 1 and isfinite(value)


def _box(bbox):
    if (
        not isinstance(bbox, tuple)
        or len(bbox) != 4
        or not all(_coordinate(value) for value in bbox)
        or bbox[0] >= bbox[2]
        or bbox[1] >= bbox[3]
    ):
        raise _error("invalid_bbox", "An oriented subject rectangle is invalid.")
    return tuple(Fraction(str(value)) for value in bbox)


def pixel_box(bbox, size) -> interface.Rect:
    """Outward rounding preserves all pixels intersecting the protected box."""
    x0, y0, x1, y1 = _box(bbox)
    w, h = validate_source_size(size)
    return floor(x0 * w), floor(y0 * h), ceil(x1 * w), ceil(y1 * h)


def _point_coordinates(point, size):
    if (
        not isinstance(point, tuple)
        or len(point) != 2
        or not all(_coordinate(value) for value in point)
    ):
        raise _error("invalid_focal_point", "The focal point is invalid or ambiguous.")
    return tuple(
        Fraction(str(value)) * edge
        for value, edge in zip(point, validate_source_size(size), strict=True)
    )


def pixel_point(point, size) -> tuple[int, int]:
    """Exact decimal-normalized point to its containing oriented pixel.

    The inclusive normalized endpoint 1 denotes the last pixel, never
    a coordinate beyond the image. Share this rule with mask protection.
    """
    x, y = _point_coordinates(point, size)
    return min(size[0] - 1, floor(x)), min(size[1] - 1, floor(y))


def validate_constraints(constraints):
    if (
        not isinstance(constraints, interface.PhotoConstraints)
        or constraints.fit not in ("cover", "contain")
        or not isinstance(constraints.protected_boxes, tuple)
        or len(constraints.protected_boxes) > interface.MAX_PROTECTION_BOXES
    ):
        raise _error("invalid_constraints", "The photo protection constraints are invalid.")
    for bbox in (*constraints.protected_boxes, constraints.focal_box, constraints.detail_box):
        if bbox is not None:
            _box(bbox)
    point = constraints.focal_point
    if point is not None and (
        not isinstance(point, tuple)
        or len(point) != 2
        or not all(_coordinate(value) for value in point)
        or constraints.focal_box is not None
    ):
        raise _error("invalid_focal_point", "The focal point is invalid or ambiguous.")


def _contain(size, target, reason):
    w, h = size
    tw, th = target
    scale = min(Fraction(tw, w), Fraction(th, h))
    cw, ch = floor(w * scale), floor(h * scale)
    if cw < 1 or ch < 1 or cw > w or ch > h:
        raise _error(
            "insufficient_resolution", "The original lacks enough effective source pixels."
        )
    x, y = (tw - cw) // 2, (th - ch) // 2
    return interface.Geometry(
        (0, 0, w, h),
        (x, y, x + cw, y + ch),
        size,
        target,
        "contain",
        interface.PADDING,
        reason,
    )


def _position(length, crop, focal, boxes, axis):
    low, high = 0, length - crop
    for box in boxes:
        low = max(low, box[axis + 2] - crop)
        high = min(high, box[axis])
    if low > high:
        return None
    desired = floor(focal - Fraction(crop, 2))
    return max(low, min(high, desired))


def plan_geometry(source_size, target_pixels, constraints, *, detail=False) -> interface.Geometry:
    size = validate_source_size(source_size)
    target = interface.validate_target(target_pixels)
    validate_constraints(constraints)
    interface.validate_working_size(size, target)
    if detail and constraints.detail_box is None:
        raise _error("missing_anchor", "A detail requires a confirmed source anchor.")
    if constraints.fit == "contain":
        return _contain(size, target, "detail_fallback" if detail else None)
    if None in constraints.protected_boxes:
        return _contain(size, target, "unknown_protection")

    w, h = size
    tw, th = target
    divisor = gcd(tw, th)
    aw, ah = tw // divisor, th // divisor
    factor = min(w // aw, h // ah)
    cw, ch = factor * aw, factor * ah
    if not factor:
        return _contain(size, target, "aspect_fallback")
    boxes = [pixel_box(box, size) for box in constraints.protected_boxes]
    if constraints.detail_box is not None:
        boxes.append(pixel_box(constraints.detail_box, size))
    if constraints.focal_box is not None:
        boxes.append(pixel_box(constraints.focal_box, size))
        x0, y0, x1, y1 = _box(constraints.focal_box)
        focal = ((x0 + x1) / 2 * w, (y0 + y1) / 2 * h)
    elif constraints.focal_point is not None:
        focal = _point_coordinates(constraints.focal_point, size)
        px, py = pixel_point(constraints.focal_point, size)
        boxes.append((px, py, px + 1, py + 1))
    elif constraints.detail_box is not None:
        x0, y0, x1, y1 = _box(constraints.detail_box)
        focal = ((x0 + x1) / 2 * w, (y0 + y1) / 2 * h)
    else:
        focal = (Fraction(w, 2), Fraction(h, 2))
    if detail:
        # A detail is an actual tighter crop, not merely a full-frame cover.
        # Use the smallest exact-aspect rectangle which can include every
        # required box without enlarging the source pixels.
        needed_w = max(tw, max(box[2] for box in boxes) - min(box[0] for box in boxes))
        needed_h = max(th, max(box[3] for box in boxes) - min(box[1] for box in boxes))
        required_factor = max(ceil(Fraction(needed_w, aw)), ceil(Fraction(needed_h, ah)))
        if required_factor > factor:
            return _contain(size, target, "protected_crop_fallback")
        cw, ch = required_factor * aw, required_factor * ah
        if (cw, ch) == size:
            return _contain(size, target, "detail_not_distinct")
    x = _position(w, cw, focal[0], boxes, 0)
    y = _position(h, ch, focal[1], boxes, 1)
    if x is None or y is None:
        return _contain(size, target, "protected_crop_fallback")
    if cw < tw or ch < th:
        raise _error("insufficient_resolution", "The crop lacks enough effective source pixels.")
    return interface.Geometry(
        (x, y, x + cw, y + ch),
        (0, 0, tw, th),
        (cw, ch),
        target,
        "cover",
        interface.PADDING,
    )


class BoundedOutput(BytesIO):
    def __init__(self, limit):
        super().__init__()
        self.limit = limit

    def write(self, data):
        if self.tell() + len(data) > self.limit:
            raise _error("output_limit", "The encoded artwork exceeds the output byte limit.")
        return super().write(data)

    def fileno(self):
        # Pillow must use write(), not an unbounded native file descriptor.
        raise UnsupportedOperation("no file descriptor")


def detail_geometry(source_size, target_pixels, constraints, *, anchor_ref):
    """Missing/unsafe detail returns an explicitly labeled full original."""
    validate_constraints(constraints)
    if anchor_ref is None or constraints.detail_box is None:
        return replace(
            plan_geometry(source_size, target_pixels, replace(constraints, fit="contain")),
            fallback_reason="missing_anchor",
        )
    geometry = plan_geometry(source_size, target_pixels, constraints, detail=True)
    return geometry


def paste_cell(canvas, image, geometry: interface.Geometry, cell_rectangle):
    """Paste a single independently checked cell; no encoded intermediate."""
    target = interface.validate_target(geometry.output_dimensions)
    interface.validate_working_size(image.size, target)
    cx0, cy0, cx1, cy1 = cell_rectangle
    x0, y0, x1, y1 = geometry.source_rectangle
    dx0, dy0, dx1, dy1 = geometry.destination_rectangle
    if (
        not 0 <= cx0 < cx1 <= canvas.width
        or not 0 <= cy0 < cy1 <= canvas.height
        or (cx1 - cx0, cy1 - cy0) != target
        or not 0 <= x0 < x1 <= image.width
        or not 0 <= y0 < y1 <= image.height
        or not 0 <= dx0 < dx1 <= target[0]
        or not 0 <= dy0 < dy1 <= target[1]
        or (x1 - x0, y1 - y0) != geometry.effective_source_pixels
        or dx1 - dx0 > x1 - x0
        or dy1 - dy0 > y1 - y0
        or image.mode != "RGB"
        or canvas.mode != "RGB"
        or geometry.padding != interface.PADDING
    ):
        raise _error("invalid_geometry", "The prepared image geometry is invalid.")
    with (
        image.crop(geometry.source_rectangle) as selected,
        selected.resize((dx1 - dx0, dy1 - dy0), Image.Resampling.LANCZOS) as scaled,
    ):
        canvas.paste(scaled, (cx0 + dx0, cy0 + dy0))


def encode_canvas(canvas):
    interface.validate_target(canvas.size)
    with BoundedOutput(interface.MAX_ENCODED_BYTES) as output:
        canvas.save(output, "PNG", compress_level=6, optimize=False)
        return output.getvalue()


def render(image, geometry: interface.Geometry) -> bytes:
    """Render the measured rectangle into an explicit white canvas."""
    target = interface.validate_target(geometry.output_dimensions)
    interface.validate_working_size(image.size, target)
    with Image.new("RGB", target, geometry.padding) as canvas:
        paste_cell(canvas, image, geometry, (0, 0, *target))
        return encode_canvas(canvas)


def resolution_warning(geometry, content_mm):
    """Proof warning for the actual placed content, independent of pixel bounds."""
    if (
        not isinstance(content_mm, tuple)
        or len(content_mm) != 2
        or any(type(n) not in (int, float) or not isfinite(n) or n <= 0 for n in content_mm)
    ):
        raise _error("invalid_resolution", "Physical content dimensions must be positive.")
    x0, y0, x1, y1 = geometry.destination_rectangle
    pixels = (x1 - x0, y1 - y0)
    if any(
        Fraction(n) * Fraction("25.4") < 300 * Fraction(str(mm))
        for n, mm in zip(pixels, content_mm, strict=True)
    ):
        return "below_300_ppi"
    return None
