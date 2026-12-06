"""A photo as bytes: what may be stored, and what is derived from it.

Everything here works on bytes in memory with the decoder (Pillow). There is no
model, no storage and no setting in this module: a limit comes in as an
argument. The service that stores a photo (``trips.services``) reads the file
and then asks this module.

A file becomes a photo in three steps, each refusing the file for its own
reason:

* what the first bytes say: JPEG, PNG or WebP, and nothing else — not SVG, not
  an archive, not a photograph of another format (``not_a_photo``);
* what the decoder says about the same bytes: it must be the same format, it
  must open, its checksums must hold, and every pixel must decode. The size is
  read from the header and compared with the limit *before* one pixel is
  decoded: a header for an enormous picture is refused as ``too_many_pixels``
  without allocating anything, and the decoder's own guard behind it is caught
  as the same refusal;
* what the photo is turned into: the stored picture is turned to the way it was
  taken (EXIF orientation) and everything derived from it is written again as
  plain JPEG — no EXIF, no position, no time, no colour profile, no comment.
  The originals keep all of that; nothing derived carries any of it.
"""

from __future__ import annotations

import contextlib
import io
import warnings
from dataclasses import dataclass

from PIL import Image, ImageOps

# The three formats a photo may have, and the suffix its original is stored
# under (the suffixes of ``core.storage``).
SUFFIXES = {"jpeg": "jpg", "png": "png", "webp": "webp"}

# What the decoder calls a file of each format. A JPEG with a second picture
# inside (the depth map of a portrait, the gain map of an HDR photo) is read by
# the decoder as ``MPO``; its first picture is the photo.
_DECODERS = {
    "jpeg": frozenset({"JPEG", "MPO"}),
    "png": frozenset({"PNG"}),
    "webp": frozenset({"WEBP"}),
}

# The longest side of what is derived: the copy a model or the page reads, and
# the small one for lists. A photo that is smaller is never made larger.
PROXY_MAX_EDGE = 2048
THUMBNAIL_MAX_EDGE = 320
JPEG_QUALITY = 88
_WHITE = (255, 255, 255, 255)

NOT_A_PHOTO = "Only JPEG, PNG and WebP photos can be added."
CORRUPT = "The file is damaged and could not be read."
EMPTY = "The file is empty."
TOO_MANY_PIXELS = "This photo has {has} megapixels; the limit is {limit}."
# What the decoder's own guard says: the picture is far beyond any limit, and
# its size is not read from the header to be named.
TOO_MANY_PIXELS_OF_DECODER = "This photo has too many megapixels to be added."


class Refused(Exception):
    """A file that is not a usable photo.

    ``code`` is one of ``not_a_photo``, ``corrupt`` and ``too_many_pixels`` and
    is sent as it is; ``message`` is written for the person.
    """

    def __init__(self, code: str, message: str):
        super().__init__(code)
        self.code = code
        self.message = message


@dataclass(frozen=True)
class Photo:
    """A photo that was read: its format, its size as taken (after the
    orientation) and its two derived copies."""

    format: str
    width: int
    height: int
    proxy: bytes
    thumbnail: bytes


def sniff(data: bytes) -> str | None:
    """The format the first bytes announce — ``jpeg``, ``png``, ``webp`` — or
    None for anything else. The name of the file and what the client says about
    it are not looked at."""
    if data.startswith(b"\xff\xd8\xff"):
        return "jpeg"
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "png"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "webp"
    return None


def megapixels(pixels: int) -> str:
    return f"{pixels / 1_000_000:g}"


def _within(size: tuple[int, int], max_pixels: int) -> None:
    width, height = size
    if width * height > max_pixels:
        raise Refused(
            "too_many_pixels",
            TOO_MANY_PIXELS.format(has=megapixels(width * height), limit=megapixels(max_pixels)),
        )


def _on_white(image: Image.Image) -> Image.Image:
    """The photo as plain colour. What was transparent lies on white, as it
    would on paper."""
    transparent = image.mode[-1:] in ("A", "a") or "transparency" in image.info
    if transparent:
        paper = Image.new("RGBA", image.size, _WHITE)
        image = Image.alpha_composite(paper, image.convert("RGBA"))
    return image.convert("RGB")


def _shrunk(image: Image.Image, max_edge: int) -> Image.Image:
    if max(image.size) <= max_edge:
        return image
    smaller = image.copy()
    smaller.thumbnail((max_edge, max_edge), Image.Resampling.LANCZOS)
    return smaller


def _jpeg(image: Image.Image) -> bytes:
    """The picture as a new JPEG file. Nothing is passed to the encoder: what
    the file it came from carried is not carried on."""
    buffer = io.BytesIO()
    image.save(buffer, "JPEG", quality=JPEG_QUALITY, optimize=True)
    return buffer.getvalue()


@contextlib.contextmanager
def _decoder(max_pixels: int):
    """The scope in which the decoder reads bytes it was given.

    Whatever the decoder raises there is the file's doing, not the server's: a
    refusal raised here is handed on, a decompression bomb is said as one, and
    anything else means the file is damaged. The decoder's own warning about a
    picture near its limit is silenced: the limit applied here is the trip's,
    and it is checked before anything is decoded.
    """
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", Image.DecompressionBombWarning)
        try:
            yield
        except Refused:
            raise
        except Image.DecompressionBombError:
            raise Refused("too_many_pixels", TOO_MANY_PIXELS_OF_DECODER) from None
        except MemoryError:
            # Not the file's doing: the server ran out of room, and says so.
            raise
        except Exception:
            raise Refused("corrupt", CORRUPT) from None


def normalize(data: bytes, *, max_pixels: int) -> Photo:
    """The photo in ``data``: judged against ``max_pixels`` and turned into its
    derived copies. ``Refused`` says why the file is not a photo."""
    kind = sniff(data)
    if kind is None:
        raise Refused("not_a_photo", EMPTY if not data else NOT_A_PHOTO)
    with _decoder(max_pixels):
        with Image.open(io.BytesIO(data)) as probe:
            if probe.format not in _DECODERS[kind]:
                raise Refused("not_a_photo", NOT_A_PHOTO)
            # From the header alone: nothing has been decoded yet.
            _within(probe.size, max_pixels)
            probe.verify()
        with Image.open(io.BytesIO(data)) as stored:
            # The first picture, loaded to the last pixel and turned to the way
            # it was taken.
            oriented = ImageOps.exif_transpose(stored)
        plain = _on_white(oriented)
        # The decoder hands what the file carried on to every copy it makes of
        # the picture — a comment, a colour profile, a resolution — and the
        # encoder writes whatever it finds there. The copies made here start
        # from the pixels alone; what the file carried stays with the original.
        plain.info.clear()
        # At the pixel limit a full-size picture is hundreds of megabytes in a
        # worker: it is let go as soon as the next one exists.
        width, height = oriented.size
        oriented.close()
        proxy = _jpeg(_shrunk(plain, PROXY_MAX_EDGE))
        thumbnail = _jpeg(_shrunk(plain, THUMBNAIL_MAX_EDGE))
        plain.close()
        return Photo(kind, width, height, proxy, thumbnail)


__all__ = [
    "CORRUPT",
    "EMPTY",
    "JPEG_QUALITY",
    "NOT_A_PHOTO",
    "PROXY_MAX_EDGE",
    "SUFFIXES",
    "THUMBNAIL_MAX_EDGE",
    "TOO_MANY_PIXELS",
    "TOO_MANY_PIXELS_OF_DECODER",
    "Photo",
    "Refused",
    "megapixels",
    "normalize",
    "sniff",
]
