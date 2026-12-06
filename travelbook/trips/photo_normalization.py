"""Bounded, deterministic photo decoding. No network, storage or semantic ranking."""

from __future__ import annotations

import hashlib
import io
import unicodedata
import warnings
from dataclasses import dataclass, field
from typing import BinaryIO

from PIL import Image, ImageOps, UnidentifiedImageError

FORMATS = {
    "JPEG": ("jpg", "image/jpeg"),
    "PNG": ("png", "image/png"),
    "WEBP": ("webp", "image/webp"),
}
PROXY_EDGE = 1600
THUMB_EDGE = 320
CHUNK_BYTES = 64 * 1024


class PhotoError(ValueError):
    """Public-safe failure, without paths or decoder internals."""

    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


@dataclass(frozen=True, slots=True)
class NormalizedPhoto:
    name: str
    suffix: str
    mime: str
    width: int
    height: int
    sha256: str
    proxy_sha256: str
    original: bytes = field(repr=False)
    proxy: bytes = field(repr=False)
    thumbnail: bytes = field(repr=False)

    @property
    def storage_bytes(self) -> int:
        return len(self.original) + len(self.proxy) + len(self.thumbnail)


def safe_name(name: str) -> str:
    """A display name, not a filesystem path."""
    if not isinstance(name, str):
        raise PhotoError("invalid_name")
    name = unicodedata.normalize("NFC", name).strip()
    if (
        not name
        or len(name) > 255
        or name in {".", ".."}
        or any(c in name for c in ("/", "\\", ":"))
        or any(unicodedata.category(c).startswith("C") for c in name)
    ):
        raise PhotoError("invalid_name")
    return name


def _positive(value: int) -> bool:
    return type(value) is int and value > 0


def _read(source: BinaryIO, max_bytes: int) -> bytes:
    data = bytearray()
    while True:
        chunk = source.read(min(CHUNK_BYTES, max_bytes + 1 - len(data)))
        if not isinstance(chunk, bytes):
            raise PhotoError("invalid_file")
        if not chunk:
            break
        data.extend(chunk)
        if len(data) > max_bytes:
            raise PhotoError("file_too_large")
    if not data:
        raise PhotoError("empty_file")
    return bytes(data)


def _check(image: Image.Image, max_pixels: int) -> tuple[str, str]:
    if image.format not in FORMATS:
        raise PhotoError("unsupported_format")
    if image.width * image.height > max_pixels:
        raise PhotoError("too_many_pixels")
    if getattr(image, "n_frames", 1) != 1:
        raise PhotoError("animated_image")
    return FORMATS[image.format]


def _jpeg(image: Image.Image, edge: int, quality: int) -> bytes:
    # Alpha has no meaning in the L1 photo proxy; use an explicit white matte.
    rgba = image.convert("RGBA")
    rgba.thumbnail((edge, edge), Image.Resampling.LANCZOS)
    rgb = Image.new("RGB", rgba.size, "white")
    rgb.paste(rgba, mask=rgba.getchannel("A"))
    target = io.BytesIO()
    rgb.save(target, "JPEG", quality=quality, optimize=True)
    return target.getvalue()


def normalize_photo(
    source: BinaryIO,
    *,
    name: str,
    max_bytes: int,
    max_pixels: int,
) -> NormalizedPhoto:
    """Keep exact original bytes; orient pixels before making both derivatives.

    Ignore browser MIME and filename extension. No EXIF/GPS or other metadata
    is extracted for this intake slice; original is private, derivatives clean.
    """
    if not _positive(max_bytes) or not _positive(max_pixels):
        raise ValueError("positive integer limits required")
    name = safe_name(name)
    try:
        original = _read(source, max_bytes)
        with warnings.catch_warnings():
            warnings.simplefilter("error", Image.DecompressionBombWarning)
            with Image.open(io.BytesIO(original)) as check:
                suffix, mime = _check(check, max_pixels)
                check.verify()
            with Image.open(io.BytesIO(original)) as decoded:
                _check(decoded, max_pixels)
                decoded.load()
                oriented = ImageOps.exif_transpose(decoded)
                width, height = oriented.size
                proxy = _jpeg(oriented, PROXY_EDGE, 88)
                thumbnail = _jpeg(oriented, THUMB_EDGE, 82)
    except PhotoError:
        raise
    except (Image.DecompressionBombWarning, Image.DecompressionBombError):
        raise PhotoError("too_many_pixels") from None
    except (UnidentifiedImageError, OSError, ValueError, SyntaxError, EOFError):
        raise PhotoError("invalid_file") from None
    return NormalizedPhoto(
        name,
        suffix,
        mime,
        width,
        height,
        hashlib.sha256(original).hexdigest(),
        hashlib.sha256(proxy).hexdigest(),
        original,
        proxy,
        thumbnail,
    )
