"""What the private file of a component must be: there, of the type's
formats, decodable, measured.

Nothing a producer says of the file it made is taken as fact. When a file is
registered for a request (``catalog.services.register_file``) it is opened
under its key -- a key the storage made, in the namespace of the trip -- its
bytes are hashed here, an image is decoded and measured here, and what is
absent, is of another format than the type takes, or does not decode is
refused. A cutout (V02) must have real transparency with something in front
of it: a PNG alone is not alpha.

A file is read where a producer registers it, in a job -- never in the
request thread of a visitor. The backend that opens it is the one the service
constructs (``trips.services.open_private_file`` does the same for a read).
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass

from django.conf import settings
from PIL import Image

from travelbook.core.storage import InvalidKey, LocalStorage, key_belongs_to, parse_key

# A component is made for the book: it is never the original of a photo, and
# never the proxy that is sent to a model.
CATEGORIES = ("art", "derivative")
# The formats of the private storage that are images, of those the catalog names.
IMAGE_SUFFIXES = ("jpg", "jpeg", "png")

NO_ALPHA = "a cutout has transparency and something in front of it; this file has not"

_CHUNK = 1 << 16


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


def measure(trip_id, key: str, formats: tuple[str, ...]) -> Stored:
    """Open, hash and measure the stored file ``key`` for a trip.

    ``formats`` are the formats the component's type takes (the registry).
    ``Refused`` names what is wrong; nothing of the storage -- no path, no
    directory -- is in the message.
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
        with storage.open(key) as handle:
            content_hash, size = _hashed(handle)
    except InvalidKey as error:
        raise Refused(str(error)) from None
    except OSError:
        raise Refused("the file is not in the private storage") from None
    if suffix not in IMAGE_SUFFIXES:
        return Stored(key, suffix, content_hash, size)
    try:
        with storage.open(key) as handle:
            image = Image.open(handle)
            image.load()
    except (OSError, ValueError, SyntaxError, Image.DecompressionBombError):
        raise Refused("the file does not decode as an image") from None
    return Stored(key, suffix, content_hash, size, image.width, image.height, _alpha(image))


__all__ = ["NO_ALPHA", "Refused", "Stored", "measure"]
