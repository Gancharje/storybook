"""Real synthetic image bytes, not mocked Pillow calls."""

import hashlib
import io

import pytest
from PIL import Image

from travelbook.trips.photo_normalization import PhotoError, normalize_photo


def picture(fmt="JPEG", size=(80, 40), *, orientation=1):
    image = Image.new("RGB", size, (20, 100, 180))
    exif = image.getexif()
    exif[274] = orientation
    exif[270] = "synthetic private metadata"
    out = io.BytesIO()
    image.save(out, fmt, exif=exif)
    return out.getvalue()


def norm(data, name="photo.jpg", **kwargs):
    limits = {"max_bytes": 2_000_000, "max_pixels": 10_000_000, **kwargs}
    return normalize_photo(io.BytesIO(data), name=name, **limits)


@pytest.mark.parametrize(
    ("fmt", "mime"),
    [
        ("JPEG", "image/jpeg"),
        ("PNG", "image/png"),
        ("WEBP", "image/webp"),
    ],
)
def test_original_and_actual_mime(fmt, mime):
    raw = picture(fmt)
    photo = norm(raw, name="misleading.jpg")
    assert photo.original == raw
    assert photo.mime == mime
    assert photo.sha256 == hashlib.sha256(raw).hexdigest()
    assert photo.proxy_sha256 == hashlib.sha256(photo.proxy).hexdigest()
    assert photo.storage_bytes == len(raw) + len(photo.proxy) + len(photo.thumbnail)
    for derivative in (photo.proxy, photo.thumbnail):
        with Image.open(io.BytesIO(derivative)) as decoded:
            assert decoded.format == "JPEG"
            assert not decoded.getexif()
            assert "icc_profile" not in decoded.info
            assert "xmp" not in decoded.info
        assert b"synthetic private metadata" not in derivative


@pytest.mark.parametrize("orientation", [5, 6, 7, 8])
def test_orientation_dimensions_and_derivatives(orientation):
    photo = norm(picture(orientation=orientation))
    assert (photo.width, photo.height) == (40, 80)
    for data in (photo.proxy, photo.thumbnail):
        with Image.open(io.BytesIO(data)) as decoded:
            assert decoded.size == (40, 80)


def test_proxy_and_thumbnail_preserve_aspect_ratio():
    photo = norm(picture(size=(2000, 1000)))
    with Image.open(io.BytesIO(photo.proxy)) as decoded:
        assert decoded.size == (1600, 800)
    with Image.open(io.BytesIO(photo.thumbnail)) as decoded:
        assert decoded.size == (320, 160)
    assert (photo.width, photo.height) == (2000, 1000)


@pytest.mark.parametrize("name", ["../a.jpg", r"..\a.jpg", "C:a.jpg", "..", "", "x\x00.jpg"])
def test_paths_and_control_names_rejected(name):
    with pytest.raises(PhotoError, match="invalid_name"):
        norm(picture(), name=name)


def test_bytes_limit_inclusive():
    raw = picture()
    assert norm(raw, max_bytes=len(raw)).original == raw
    with pytest.raises(PhotoError, match="file_too_large"):
        norm(raw, max_bytes=len(raw) - 1)


def test_pixel_limit_inclusive():
    assert norm(picture(), max_pixels=3200).width == 80
    with pytest.raises(PhotoError, match="too_many_pixels"):
        norm(picture(), max_pixels=3199)


@pytest.mark.parametrize("data", [b"not an image", b"<html>", b"\xff\xd8\xff"])
def test_corruption_rejected(data):
    with pytest.raises(PhotoError, match="invalid_file"):
        norm(data)


def test_empty_file_rejected():
    with pytest.raises(PhotoError, match="empty_file"):
        norm(b"")


def test_unsupported_format():
    with pytest.raises(PhotoError, match="unsupported_format"):
        norm(picture("BMP"))


def test_animation_rejected():
    out = io.BytesIO()
    first = Image.new("RGB", (40, 30), "red")
    second = Image.new("RGB", (40, 30), "blue")
    first.save(out, "PNG", save_all=True, append_images=[second])
    with pytest.raises(PhotoError, match="animated_image"):
        norm(out.getvalue())


def test_transparent_image_uses_white_matte():
    out = io.BytesIO()
    Image.new("RGBA", (10, 10), (0, 0, 0, 0)).save(out, "PNG")
    with Image.open(io.BytesIO(norm(out.getvalue()).proxy)) as decoded:
        assert decoded.getpixel((0, 0)) == (255, 255, 255)


def test_identical_input_is_deterministic_not_silently_removed():
    raw = picture()
    a, b = norm(raw), norm(raw)
    assert a == b
    assert a.proxy == b.proxy


def test_invalid_limits():
    with pytest.raises(ValueError, match="positive integer"):
        norm(picture(), max_bytes=True)
