"""What the private file of a component must be: there, of the type's
formats, decodable, measured.

Nothing a producer says of the file it made is taken as fact. When a file is
registered for a request (``catalog.lifecycle.register_file``) it is opened
under its key -- a key the storage made, in the namespace of the trip -- its
size is read first, and the caps a photo is taken within are checked before
a byte is hashed; an image's pixel cap is read from its header before its
pixels are decoded. Its bytes are hashed here, an image is decoded and
measured here, and what is absent, is of another format than the type takes,
or does not decode is refused. A cutout (V02) must have real transparency
with something in front of it: a PNG alone is not alpha. A document (a map,
a chart) is a real PDF: it starts and ends as one and carries a page and a
cross-reference -- a sanity check taken with the bytes, NOT a parser (PR-28
is the first one), and the format an image decodes as is the one its key
names.

A file is read where a producer registers it, in a job -- never in the
request thread of a visitor. The backend that opens it is the one the service
constructs (``trips.services.open_private_file`` does the same for a read).
"""

from __future__ import annotations

import hashlib
import os
import re
from dataclasses import dataclass

from django.conf import settings
from PIL import Image

from travelbook.core.storage import InvalidKey, LocalStorage, key_belongs_to, parse_key

# A component is made for the book: it is never the original of a photo, and
# never the proxy that is sent to a model.
CATEGORIES = ("art", "derivative")
# The formats of the private storage that are images, of those the catalog names.
IMAGE_SUFFIXES = ("jpg", "jpeg", "png")
# The format a suffix must decode as: jpg and jpeg are one format.
DECODED_AS = {"jpg": "JPEG", "jpeg": "JPEG", "png": "PNG"}

NO_ALPHA = "a cutout has transparency and something in front of it; this file has not"
NOT_A_PDF = "a file of this type is a PDF, and this one is not"
NOT_AS_NAMED = "the file is not the format its name says"

_CHUNK = 1 << 16
# A PDF ends with ``%%EOF``, with trailing whitespace allowed; the tail that
# must hold it, and the mark it must start with. A page of its own is
# ``/Type /Page``, not the ``/Type /Pages`` tree beside it.
_PDF_HEAD = b"%PDF-"
_PDF_TAIL = 64
_PAGE = re.compile(rb"/Type /Page(?![A-Za-z])")


class Refused(Exception):
    """The file is not what the component of a request must be; the message
    says what is wrong, and nothing else."""


@dataclass(frozen=True, slots=True)
class Stored:
    """A file of the private storage, as it was measured here."""

    key: str
    suffix: str
    content_hash: str
    size: int
    # Of an image; None of another file.
    width: int | None = None
    height: int | None = None
    # True when the image has transparent pixels and pixels that are not.
    alpha: bool | None = None


def _hashed(handle) -> tuple[str, int]:
    digest = hashlib.sha256()
    size = 0
    while chunk := handle.read(_CHUNK):
        digest.update(chunk)
        size += len(chunk)
    return digest.hexdigest(), size


def _alpha(image: Image.Image) -> bool:
    """Real transparency: an alpha channel, used for both transparent and
    opaque pixels."""
    if "A" not in image.getbands():
        return False
    lowest, highest = image.getchannel("A").getextrema()
    return lowest == 0 and highest > 0


def _pdf(handle) -> None:
    """A document is a real PDF: it starts with ``%PDF-`` and ends with
    ``%%EOF``, trailing whitespace allowed; it carries at least one page --
    a ``/Type /Page`` of its own, not the pages tree alone -- and a
    cross-reference table or stream. A sanity check taken with the bytes,
    and NOT a parser: PR-28 is the first one that reads a PDF's structure
    for what it says."""
    handle.seek(0)
    body = handle.read()
    head, tail = body[: len(_PDF_HEAD)], body[-_PDF_TAIL:].rstrip()
    if (
        head != _PDF_HEAD
        or not tail.endswith(b"%%EOF")
        or not _PAGE.search(body)
        or b"startxref" not in body
        or not (b"xref" in body or b"/XRef" in body)
    ):
        raise Refused(NOT_A_PDF)


def measure(trip_id, key: str, formats: tuple[str, ...]) -> Stored:
    """Open, hash and measure the stored file ``key`` for a trip. The caps a
    photo is taken within (settings) are checked first: a file is refused
    before it is hashed, and an image is refused on its header, before its
    pixels are decoded. ``formats`` are the formats the component's type
    takes (the registry). ``Refused`` names what is wrong with the file's
    CONTENT, an absent file with it: a key that was never saved stays
    absent, and that is the producer's refusal. A failure to READ a file
    that is there is the storage's and not the content's: that ``OSError``
    raises as it is, and the caller asks the attempt again. Nothing of the
    storage -- no path, no directory -- is in a refusal's message.
    """
    try:
        _trip, category, _stem, suffix = parse_key(key)
    except InvalidKey as error:
        raise Refused(str(error)) from None
    if not key_belongs_to(key, trip_id):
        raise Refused("the file is not in the namespace of this trip")
    if category not in CATEGORIES:
        raise Refused("a component is made for the book: not an original, and not a proxy")
    if suffix not in formats:
        raise Refused("a file of this type is one of: " + ", ".join(formats))
    storage = LocalStorage(settings.MEDIA_ROOT_PRIVATE)
    try:
        # The size is read from the file's end before a byte is hashed.
        with storage.open(key) as handle:
            handle.seek(0, os.SEEK_END)
            size = handle.tell()
    except FileNotFoundError:
        raise Refused("the file is not in the private storage") from None
    except InvalidKey as error:
        raise Refused(str(error)) from None
    if size > settings.MAX_IMAGE_BYTES:
        raise Refused(f"a component of the book is at most {settings.MAX_IMAGE_BYTES} bytes")
    if suffix == "pdf":
        with storage.open(key) as handle:
            _pdf(handle)
        content_hash = _digest(storage, key)
        return Stored(key, suffix, content_hash, size)
    if suffix not in IMAGE_SUFFIXES:
        return Stored(key, suffix, content_hash=_digest(storage, key), size=size)
    # The pixel cap is read from the header, before the pixels are decoded.
    # One open serves the header and the pixels, and stands outside the
    # decoder's refusals: what the storage raises on the way in is its own
    # trouble, and is never a refusal of the content -- only what the decoder
    # says of the bytes it was handed is. An OSError with the system's own
    # error number is a read that failed -- a disk that did not answer, a
    # file that vanished mid-read -- and raises as it is, the attempt asked
    # again; what remains of an OSError, the decoder's own word, is refused
    # like any content that does not decode.
    with storage.open(key) as handle:
        try:
            image = Image.open(handle)
            width, height = image.size
        except (ValueError, SyntaxError, Image.DecompressionBombError):
            raise Refused("the file does not decode as an image") from None
        except OSError as error:
            if error.errno is not None:
                raise
            raise Refused("the file does not decode as an image") from None
        if width * height > settings.MAX_IMAGE_PIXELS:
            raise Refused(f"a component of the book is at most {settings.MAX_IMAGE_PIXELS} pixels")
        try:
            image.load()
        except (ValueError, SyntaxError, Image.DecompressionBombError):
            raise Refused("the file does not decode as an image") from None
        except OSError as error:
            if error.errno is not None:
                raise
            raise Refused("the file does not decode as an image") from None
    if image.format != DECODED_AS[suffix]:
        raise Refused(NOT_AS_NAMED)
    return Stored(key, suffix, _digest(storage, key), size, width, height, _alpha(image))


def _digest(storage: LocalStorage, key: str) -> str:
    """The SHA-256 of the stored file, hashed after the caps were found to
    hold."""
    with storage.open(key) as handle:
        content_hash, _size = _hashed(handle)
    return content_hash


__all__ = [
    "CATEGORIES",
    "NOT_A_PDF",
    "NO_ALPHA",
    "Refused",
    "Stored",
    "measure",
]
