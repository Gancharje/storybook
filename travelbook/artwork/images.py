"""The pure work on a picture: decode, frame, resize and encode.

Nothing here reads a record, a request, a trip or the storage. A picture comes
in as bytes that were read from the private storage, or as an image of Pillow,
and leaves as bytes and as what was measured. What is decided here is geometry
and pixels, never what a picture shows. The modules that know the records are
``photos`` (one picture in, one file of a type out), ``segmentation`` (the
cutout) and ``production`` (the request, the files and the component).

Four things are held apart on purpose:

* decoding -- the file is read once, turned the way its EXIF says (the boxes of
  the objects of a photo are relative to the oriented picture), converted to
  sRGB when it carries a color profile, and it keeps no metadata: what leaves
  here is pixels. An original is never written to;
* framing -- which rectangle of the picture a file shows. The frame keeps
  every protected subject inside; when the proportion asked for cannot hold
  them, nothing is cut and the whole picture is left to be contained instead
  (spec/04: "check protected subjects in visible rectangle; contain if crop
  loses them");
* resizing -- a file is never larger than the place it is made for, and a
  picture is never made larger than it is;
* encoding -- fixed settings and no metadata, so that the same picture and the
  same versions give the same bytes and the same hash.
"""

from __future__ import annotations

import hashlib
import io
import math
import warnings
from dataclasses import dataclass
from fractions import Fraction
from typing import TYPE_CHECKING

from PIL import ExifTags, Image, ImageOps

from travelbook.contracts.geometry import bbox_problems

try:
    from PIL import ImageCms
except ImportError:  # a Pillow built without littlecms: nothing is converted
    ImageCms = None  # type: ignore[assignment]

if TYPE_CHECKING:
    from collections.abc import Sequence

# The formats an upload may take (PR-04); nothing else is decoded here. An MPO
# is a JPEG that carries a second picture -- what a phone writes for a burst;
# the first picture is the photo, and it is the one that is decoded.
FORMATS = ("JPEG", "PNG", "WEBP", "MPO")
# What a file of a picture takes in the private storage.
JPEG, PNG = "jpg", "png"
# Fixed settings of the encoder: they are part of what a content hash means.
JPEG_QUALITY = 92
JPEG_SUBSAMPLING = 0  # 4:4:4: the color detail is kept for print
PNG_LEVEL = 6
RESAMPLING = Image.Resampling.LANCZOS

# What was done about color.
MANAGED, UNTAGGED = "sRGB", "untagged"

# How a frame relates to the picture.
WHOLE, CROP, CONTAIN = "whole", "crop", "contain"
# How a file relates to the place it is made for: ``exact`` has the proportion
# asked for; ``contain`` is the whole picture of another proportion, which the
# place must contain and never cut.
EXACT, CONTAINED = "exact", "contain"

# Around the subject of a detail: this fraction of the subject's own size.
DETAIL_MARGIN = 0.1

# The metadata a derivative must not carry. A JFIF header is the structure of
# a JPEG, not a statement about a person.
PRIVATE = ("exif", "icc_profile", "xmp", "XML:com.adobe.xmp", "comment", "photoshop", "dpi", "gps")

Box = tuple[int, int, int, int]


class Refused(Exception):
    """What was asked cannot be made from this picture; the message says what
    is wrong, and nothing else -- no path of the storage, no key, nothing of
    another trip. Every module of ``artwork`` refuses with it, and a job that
    gets it fails its request. ``code`` is what the job keeps of it, ``path``
    the place in the job's payload that is wrong, when one is known."""

    def __init__(self, message: str, *, code: str = "invalid_input", path: str | None = None):
        super().__init__(message)
        self.code = code
        self.path = path


@dataclass(frozen=True, slots=True)
class Size:
    """Width and height in pixels."""

    width: int
    height: int

    def __post_init__(self) -> None:
        if type(self.width) is not int or type(self.height) is not int or min(self) < 1:
            raise ValueError("a size is two whole numbers of pixels, each at least 1")

    def __iter__(self):
        yield self.width
        yield self.height

    @property
    def aspect(self) -> Fraction:
        """Width over height."""
        return Fraction(self.width, self.height)

    @property
    def longest(self) -> int:
        return max(self.width, self.height)


@dataclass(frozen=True, slots=True)
class Region:
    """A box relative to the oriented picture: ``0 <= x0 < x1 <= 1`` and the
    same for ``y`` -- the box of an object as the knowledge records hold it.

    A protected subject is never cut out of a frame: when the frame cannot hold
    it, the whole picture is kept instead. Anything else is kept when it fits.
    """

    x0: float
    y0: float
    x1: float
    y1: float
    # What it is: the reference of the object, for the record.
    name: str = ""
    protected: bool = False

    def __post_init__(self) -> None:
        problems = bbox_problems([self.x0, self.y0, self.x1, self.y1], "$.region")
        if problems:
            raise ValueError(problems[0].message)

    @property
    def center(self) -> tuple[float, float]:
        return ((self.x0 + self.x1) / 2, (self.y0 + self.y1) / 2)


@dataclass(frozen=True, slots=True)
class Decoded:
    """A picture as it was decoded: the image, what the file declares, and
    what was done about color."""

    # Oriented, in RGB, L or RGBA, without metadata.
    image: Image.Image
    # What the file declares, turned the way its EXIF says -- the size the
    # record of the photo names, whether or not the pixels were reduced.
    size: Size
    color: str


@dataclass(frozen=True, slots=True)
class Framing:
    """Which rectangle of a picture a file shows.

    ``crop`` is the rectangle in pixels of the oriented picture, or None when
    the whole picture is shown. ``mode`` says why:

    * ``whole`` -- the proportion asked for is the picture's own: nothing to cut;
    * ``crop`` -- a rectangle was cut, and every protected subject is inside it;
    * ``contain`` -- a rectangle would have cut a protected subject (``reason``
      names them), so nothing was cut: the whole picture is left, to be
      contained in its place.

    ``kept`` are the regions inside the frame and ``cut`` those outside it; a
    protected region is never among them.
    """

    mode: str
    crop: tuple[int, int, int, int] | None
    kept: tuple[Region, ...]
    cut: tuple[Region, ...]
    reason: tuple[Region, ...] = ()

    @property
    def fit(self) -> str:
        """How the file relates to the place it was made for."""
        return CONTAINED if self.mode == CONTAIN else EXACT

    def facts(self, size: Size) -> dict:
        """What the frame says about the file, for the geometry of a
        component. Everything here is relative to the file, not to the picture."""
        left, top, right, bottom = self.crop or (0, 0, size.width, size.height)
        span_w, span_h = right - left, bottom - top

        def relative(value: float, start: int, span: int) -> float:
            return round((value - start) / span, 6)

        def placed(box: Box) -> list[float]:
            return [
                relative(box[0], left, span_w),
                relative(box[1], top, span_h),
                relative(box[2], left, span_w),
                relative(box[3], top, span_h),
            ]

        subjects = []
        for region in self.kept:
            box = placed(pixels(region, size))
            subjects.append({"ref": region.name, "protected": region.protected, "box": box})
        subjects.extend(
            {"ref": region.name, "protected": False, "box": None} for region in self.cut
        )
        held = [pixels(region, size) for region in self.kept if region.protected]
        if held:
            focal = [
                relative((min(b[0] for b in held) + max(b[2] for b in held)) / 2, left, span_w),
                relative((min(b[1] for b in held) + max(b[3] for b in held)) / 2, top, span_h),
            ]
        else:
            focal = [0.5, 0.5]
        facts: dict = {
            "fit": self.fit,
            "crop": list(self.crop) if self.crop is not None else None,
            "focal": focal,
            "subjects": subjects,
        }
        if self.reason:
            facts["not_cut"] = [region.name for region in self.reason]
        return facts


# --- Decoding ---------------------------------------------------------------------


def _plain(image: Image.Image) -> Image.Image:
    """The picture in RGB, L or RGBA: the modes a file of this module takes."""
    if "A" in image.getbands() or (image.mode == "P" and "transparency" in image.info):
        return image.convert("RGBA")
    if image.mode in ("RGB", "L"):
        return image
    if image.mode.startswith("I;16"):
        # Sixteen bits hold too much for a shade: the high byte is the shade.
        return image.convert("I").point(lambda value: value * (1 / 256)).convert("L")
    if image.mode in ("1", "I", "F"):
        return image.convert("L")
    return image.convert("RGB")


def _srgb(image: Image.Image, profile: bytes) -> Image.Image:
    """The colors of ``image`` as sRGB, through the profile it carries.

    The profile must fit the way the pixels are stored (a profile of a gray
    picture for gray pixels); when it does not, the picture is tried once more
    as RGB. What cannot be read or converted is refused, never left as it is."""
    refused = Refused("the picture carries a color profile that cannot be converted")
    try:
        target = ImageCms.createProfile("sRGB")
        source = ImageCms.ImageCmsProfile(io.BytesIO(bytes(profile)))
    except (ImageCms.PyCMSError, OSError, ValueError):
        raise refused from None
    mode = "RGBA" if "A" in image.getbands() else "RGB"
    tries = [image]
    if image.mode not in ("RGB", "RGBA"):
        tries.append(image.convert(mode))
    for attempt in tries:
        try:
            return ImageCms.profileToProfile(attempt, source, target, outputMode=mode)
        except (ImageCms.PyCMSError, OSError, ValueError):
            continue
    raise refused


def decode(data: bytes, *, limit: Size | None = None, max_pixels: int | None = None) -> Decoded:
    """Decode a stored picture: oriented, without metadata, in RGB, L or RGBA.

    ``max_pixels`` is the most a picture may have (the upload limit of a photo);
    a larger one is refused before it is decoded. ``limit`` is the largest file
    the caller needs: a JPEG is then decoded at a reduced size by its own
    decoder, which is faster and loses nothing the file would have kept. What
    the file declares is returned either way, so that a caller can compare it
    with what the record of the photo says.

    ``Refused`` names what is wrong. A picture with a color profile this build
    cannot convert is refused too: its colors would be printed wrong, silently.
    """
    ceiling = Image.MAX_IMAGE_PIXELS if max_pixels is None else max_pixels
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("error", Image.DecompressionBombWarning)
            with Image.open(io.BytesIO(data)) as opened:
                if opened.format not in FORMATS:
                    raise Refused("the stored photo is not a JPEG, a PNG or a WebP picture")
                orientation = opened.getexif().get(ExifTags.Base.Orientation, 1)
                turned = orientation in (5, 6, 7, 8)
                declared = (
                    Size(opened.size[1], opened.size[0])
                    if turned
                    else Size(opened.size[0], opened.size[1])
                )
                if declared.width * declared.height > ceiling:
                    raise Refused("the picture has more pixels than this build reads")
                if limit is not None:
                    opened.draft(None, tuple(limit))
                opened.load()
                image = opened
    except Refused:
        raise
    except MemoryError:
        # The server ran out of room: not the file's doing. The attempt fails
        # and is asked again; nothing is refused.
        raise
    except Exception as error:
        # Whatever the file does to the decoder is refused -- there is no
        # listed kind of damage a file may count on. The decoder's own error
        # is the cause; nothing of it is said aloud.
        raise Refused("the stored photo does not decode as a picture") from error

    if orientation != 1:
        image = ImageOps.exif_transpose(image)
    profile = image.info.get("icc_profile")
    if isinstance(profile, bytes | bytearray) and profile:
        if ImageCms is None:
            raise Refused("the picture carries a color profile and this build cannot convert it")
        image, color = _srgb(_plain(image), profile), MANAGED
    else:
        image, color = _plain(image), UNTAGGED
    # What leaves here is pixels.
    image.info.clear()
    return Decoded(image, declared, color)


# --- Framing ----------------------------------------------------------------------


def ratio(aspect: object) -> Fraction:
    """A proportion (width over height) as an exact number. A float is read to
    a millionth: the quotient of two sizes is not written out in full."""
    try:
        found = Fraction(aspect).limit_denominator(1_000_000)
    except (TypeError, ValueError, ZeroDivisionError, OverflowError):
        found = Fraction(0)
    if found <= 0:
        raise ValueError("a proportion is a number above zero")
    return found


def pixels(region: Region, size: Size) -> Box:
    """The region in pixels of a picture of ``size``, rounded outwards:
    nothing of it is lost to rounding."""
    return (
        max(0, math.floor(region.x0 * size.width)),
        max(0, math.floor(region.y0 * size.height)),
        min(size.width, math.ceil(region.x1 * size.width)),
        min(size.height, math.ceil(region.y1 * size.height)),
    )


def _inside(box: Box, crop: Box) -> bool:
    return box[0] >= crop[0] and box[1] >= crop[1] and box[2] <= crop[2] and box[3] <= crop[3]


def _largest(size: Size, proportion: Fraction) -> tuple[int, int, int]:
    """The largest rectangle of ``proportion`` inside the picture: its full
    height or its full width, as ``(width, height, the side that is free)`` --
    0 for left and right, 1 for top and bottom."""
    width, height = size.width, size.height
    if size.aspect > proportion:
        return max(1, round(height * proportion)), height, 0
    return width, max(1, round(width / proportion)), 1


def _framing(size: Size, crop: Box, subjects: Sequence[Region]) -> Framing:
    kept, cut = [], []
    for region in subjects:
        (kept if _inside(pixels(region, size), crop) else cut).append(region)
    if crop == (0, 0, size.width, size.height):
        return Framing(WHOLE, None, tuple(kept), tuple(cut))
    return Framing(CROP, crop, tuple(kept), tuple(cut))


def _checked(*groups: Sequence[Region]) -> None:
    for group in groups:
        for region in group:
            if not isinstance(region, Region):
                raise ValueError("a subject is a Region")


def _focal(focus: object, size: Size, boxes: Sequence[Box]) -> tuple[float, float]:
    """The point a frame is placed around: the one given, else the middle of
    the protected subjects, else the middle of the picture."""
    if focus is None:
        if not boxes:
            return (size.width / 2, size.height / 2)
        return (
            (min(box[0] for box in boxes) + max(box[2] for box in boxes)) / 2,
            (min(box[1] for box in boxes) + max(box[3] for box in boxes)) / 2,
        )
    try:
        x, y = focus
        if isinstance(x, bool) or isinstance(y, bool):
            raise TypeError
        if not (math.isfinite(x) and math.isfinite(y) and 0 <= x <= 1 and 0 <= y <= 1):
            raise TypeError
        return (x * size.width, y * size.height)
    except (TypeError, ValueError):
        raise ValueError(
            "a focal point is two numbers from 0 to 1, relative to the picture"
        ) from None


def whole(size: Size, aspect: object = None) -> Framing:
    """The whole picture, nothing cut. With ``aspect`` the framing says whether
    that is the proportion asked for (``whole``) or another one, which the
    place must contain (``contain``)."""
    if aspect is None:
        return Framing(CONTAIN, None, (), ())
    span_w, span_h, _ = _largest(size, ratio(aspect))
    same = (span_w, span_h) == (size.width, size.height)
    return Framing(WHOLE if same else CONTAIN, None, (), ())


def trim(
    size: Size,
    aspect: object,
    *,
    focus: object = None,
    hold: Sequence[Region] = (),
    keep: Sequence[Region] = (),
) -> Framing:
    """The asked proportion cut from the picture: as much of it as fits.

    The frame is the largest rectangle of that proportion inside the picture,
    so one side of the picture is always whole. Along the other it is placed
    with the focal point ``focus`` (``(x, y)`` relative to the picture: a
    user's point, or the middle of a subject) at its middle, as far as the
    picture allows; with no focal point, the middle of the protected subjects
    is, or of the picture.

    Every protected subject in ``hold`` must be inside the frame: the frame is
    moved as far as needed to hold them all. When it cannot -- they span more
    than the frame has room for along its free side -- nothing is cut and the
    whole picture is returned to be contained. The regions in ``keep`` are
    kept when they happen to be inside, and named when they are not.
    """
    _checked(hold, keep)
    if focus is not None:
        # A focal point that makes no sense is refused, whether or not the
        # picture needs a cut.
        _focal(focus, size, ())
    proportion = ratio(aspect)
    width, height = size.width, size.height
    held = tuple(hold)
    subjects = (*held, *keep)
    span_w, span_h, axis = _largest(size, proportion)
    if (span_w, span_h) == (width, height):
        return _framing(size, (0, 0, width, height), subjects)

    span, room = (span_w, width - span_w) if axis == 0 else (span_h, height - span_h)
    boxes = [pixels(region, size) for region in held]
    near = min((box[axis] for box in boxes), default=0)
    far = max((box[axis + 2] for box in boxes), default=0)
    if far - near > span:
        return Framing(CONTAIN, None, subjects, (), held)

    point = _focal(focus, size, boxes)
    lowest = max(0, far - span) if boxes else 0
    highest = min(near, room) if boxes else room
    start = min(max(math.floor(point[axis] - span / 2 + 0.5), lowest), highest)
    crop: Box = (start, 0, start + span, height) if axis == 0 else (0, start, width, start + span)
    if any(not _inside(box, crop) for box in boxes):
        # Not reached with whole pixels; a subject is still never cut for it.
        return Framing(CONTAIN, None, subjects, (), held)
    return _framing(size, crop, subjects)


def detail(
    size: Size,
    subject: Region,
    aspect: object = None,
    *,
    margin: float = DETAIL_MARGIN,
    hold: Sequence[Region] = (),
    keep: Sequence[Region] = (),
) -> Framing:
    """A frame around ``subject``: the smallest that holds it, with ``margin``
    times its own size around it.

    With ``aspect`` the frame has that proportion and is the smallest such
    frame around the subject; without it the frame has the subject's own
    proportion. It is placed with the subject at its middle, as far as the
    picture allows. The regions in ``hold`` are protected subjects as well:
    the frame grows to hold them too. When even the largest frame of that
    proportion inside the picture cannot, the margin is given up first, and
    when that is not enough nothing is cut and the whole picture is returned
    to be contained.
    """
    _checked((subject,), hold, keep)
    if isinstance(margin, bool) or not isinstance(margin, int | float) or not 0 <= margin < 1:
        raise ValueError("a margin is a number from 0 to under 1")
    proportion = None if aspect is None else ratio(aspect)
    width, height = size.width, size.height
    must = (subject, *hold)
    subjects = (*must, *keep)
    boxes = [pixels(region, size) for region in must]
    left = min(box[0] for box in boxes)
    top = min(box[1] for box in boxes)
    right = max(box[2] for box in boxes)
    bottom = max(box[3] for box in boxes)
    own_w, own_h = right - left, bottom - top

    for used in (margin, 0):
        grown = (
            max(0, math.floor(left - used * own_w)),
            max(0, math.floor(top - used * own_h)),
            min(width, math.ceil(right + used * own_w)),
            min(height, math.ceil(bottom + used * own_h)),
        )
        if proportion is None:
            crop = grown
        else:
            need_w, need_h = grown[2] - grown[0], grown[3] - grown[1]
            if Fraction(need_w, need_h) > proportion:
                crop_w, crop_h = need_w, math.ceil(Fraction(need_w) / proportion)
            else:
                crop_h, crop_w = need_h, math.ceil(need_h * proportion)
            most_w, most_h, _ = _largest(size, proportion)
            if crop_w > most_w or crop_h > most_h:
                continue
            start_x = min(max(math.floor((left + right - crop_w) / 2 + 0.5), 0), width - crop_w)
            start_y = min(max(math.floor((top + bottom - crop_h) / 2 + 0.5), 0), height - crop_h)
            crop = (start_x, start_y, start_x + crop_w, start_y + crop_h)
        if all(_inside(box, crop) for box in boxes):
            return _framing(size, crop, subjects)
    return Framing(CONTAIN, None, subjects, (), must)


# --- Resizing and encoding --------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Placed:
    """A framed picture at the size of its file."""

    image: Image.Image
    # Pixels of the file for one pixel of the picture.
    scale: float
    # The picture had fewer pixels than the place asks for: nothing was made up.
    below: bool


def render(image: Image.Image, framing: Framing, target: Size) -> Placed:
    """Cut the frame out of the picture and bring it to the size of its place.

    The file fits inside ``target``. A picture is never enlarged: a frame with
    fewer pixels than the place asks for stays at its own size.
    """
    if framing.mode == CROP and framing.crop is None:
        raise ValueError("a cut frame has a rectangle")
    part = image.crop(framing.crop) if framing.crop is not None else image
    asked = min(target.width / part.width, target.height / part.height)
    scale = min(asked, 1.0)
    size = (
        max(1, math.floor(part.width * scale + 0.5)),
        max(1, math.floor(part.height * scale + 0.5)),
    )
    if scale < 1:
        part = part.resize(size, RESAMPLING)
    return Placed(part, scale, asked > 1)


def has_alpha(image: Image.Image) -> bool:
    return "A" in image.getbands()


def encode(image: Image.Image, suffix: str) -> bytes:
    """The file of a picture: fixed settings, and no metadata at all.

    The image is rebuilt from its pixels before it is written, so nothing it
    carried -- EXIF, a color profile, a comment, a resolution -- is written
    with it, whatever the encoder would have taken from it on its own.
    """
    clean = Image.frombytes(image.mode, image.size, image.tobytes())
    buffer = io.BytesIO()
    if suffix in ("jpg", "jpeg"):
        if clean.mode not in ("RGB", "L"):
            raise Refused("a JPEG has no transparency; this picture would have to be flattened")
        clean.save(
            buffer, "JPEG", quality=JPEG_QUALITY, subsampling=JPEG_SUBSAMPLING, optimize=True
        )
    elif suffix == PNG:
        clean.save(buffer, "PNG", compress_level=PNG_LEVEL)
    else:
        raise ValueError(f"no such format of a picture: {suffix}")
    return buffer.getvalue()


def metadata(data: bytes) -> dict:
    """The metadata a stored file carries, as the decoder reads it back: the
    EXIF tags, the text a file was given, and the entries that state something
    about it (a color profile, a comment, a resolution). Empty for a file made
    by ``encode``."""
    with Image.open(io.BytesIO(data)) as read:
        found = {
            name: value for name, value in read.info.items() if name in PRIVATE and name != "exif"
        }
        texts = dict(getattr(read, "text", None) or {})
        if texts:
            found["text"] = texts
        tags = dict(read.getexif())
    if tags:
        found["exif"] = tags
    return found


def digest(data: bytes) -> str:
    """SHA-256 of the bytes of a file."""
    return hashlib.sha256(data).hexdigest()


__all__ = [
    "CONTAIN",
    "CONTAINED",
    "CROP",
    "DETAIL_MARGIN",
    "EXACT",
    "FORMATS",
    "JPEG",
    "JPEG_QUALITY",
    "JPEG_SUBSAMPLING",
    "MANAGED",
    "PNG",
    "PNG_LEVEL",
    "PRIVATE",
    "RESAMPLING",
    "UNTAGGED",
    "WHOLE",
    "Decoded",
    "Framing",
    "Placed",
    "Refused",
    "Region",
    "Size",
    "decode",
    "detail",
    "digest",
    "encode",
    "has_alpha",
    "metadata",
    "pixels",
    "ratio",
    "render",
    "trim",
    "whole",
]
