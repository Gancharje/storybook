"""The producers of the photo types: a picture in, a file of a type out.

Pure like ``images``, on which they are built: nothing here reads a record, a
request, a trip or the storage, and nothing is generated. Every pixel of a
file made here is a pixel of the picture that came in -- re-encoded, cut,
reduced, or set beside another picture with a visible gap. The types and what
they are:

* ``photo`` (V01) -- the picture itself, whole, as a derivative: re-encoded
  without metadata and no larger than its place. A photo keeps the proportion
  it was taken with; a hero is never cut;
* ``wide`` (V07) -- the panorama: the asked wide proportion cut from one
  picture, never stitched from several places. A protected subject that the
  cut would lose keeps the whole picture;
* ``inset`` (V10) -- a detail: the frame around the object asked for, at the
  asked proportion. It must have enough pixels of its own: nothing is enlarged;
* ``artifact`` (V12) -- the real thing: the frame around the object asked for
  at the object's own proportion, or the whole picture when no object is
  named. A crop of what was uploaded, and never a made-up ticket;
* ``montage`` (V06) -- the header: the photos a request names, each shown
  whole in a cell of a fixed grid, with a gap between them so that they read
  as separate photos and not as one scene.

The cutout (V02) is in ``segmentation``. What a file may be -- its
proportion, its formats, the most pixels it may have -- is the registry's
(``catalog.rules``); a place that a type does not take is refused, never
squeezed into one.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from fractions import Fraction
from typing import TYPE_CHECKING

from PIL import Image
from PIL import __version__ as PIL_VERSION

from travelbook.artwork import images
from travelbook.artwork.images import JPEG, PNG, Refused, Region, Size
from travelbook.catalog import rules

if TYPE_CHECKING:
    from collections.abc import Iterable, Sequence

# The types made here. V02 is made in ``segmentation``, on the same ``Rendered``.
TYPES = ("V01", "V06", "V07", "V10", "V12")

# What names the encoder and its version in the geometry of a component: the
# content hash of a file means as much as this says.
ENCODER = f"pillow/{PIL_VERSION}"

# A detail must have pixels of its own for its place: at least this fraction
# of what the place asks for in each direction. Under it the detail is not
# made; above it and under the place, it is made at its own size and the file
# says so.
DETAIL_MINIMUM = 0.5

# The montage: at most this many photos (the payload contract), a gap of this
# fraction of the width between them, and no tile enlarged beyond this.
TILES_MAX = 12
GUTTER = 0.012
TILE_GROWTH = 2.0
# The proportion a cell of the grid comes nearest to: that of a photo.
PHOTO_ASPECT = Fraction(3, 2)
BACKGROUND = (255, 255, 255)


@dataclass(frozen=True, slots=True)
class Rendered:
    """A file made from picture(s), and what was measured of it.

    ``geometry`` is what the component records beside what the catalog
    measures itself (the size and the alpha of the file).
    """

    data: bytes
    # ``jpg`` or ``png``: the suffix of the stored file.
    suffix: str
    width: int
    height: int
    content_hash: str
    byte_size: int
    geometry: dict


def place_of(
    component_type: str, target: Size | tuple[int, int] | None
) -> tuple[rules.Frame, Size]:
    """The place a file is made for, as the type may take it.

    Without ``target`` a file is made for the largest place a type can have
    that takes any proportion. A type that takes some proportions only -- a
    panorama, a header -- is made for its place, and asks for it: where a
    picture is cut is decided by the proportion of that place. A larger place
    is brought down to the largest. A place whose proportion is not one the
    type takes is refused -- so a photo is never squeezed into a shape, and a
    panorama is not made from a square -- and so is a place that prints under
    the least the rules give (``MIN_PLACE_MM`` across its shorter side):
    nothing is made for a corner of a corner of the page.
    """
    frame = rules.frame(component_type)
    if frame is None:
        raise ValueError(f"{component_type} is not a photo type")
    if target is None:
        largest = Size(frame.longest_side, frame.longest_side)
        if not frame.takes(largest):
            raise Refused(
                f"{component_type} is made for its place: give its width and height in pixels"
            )
        return frame, largest
    size = target if isinstance(target, Size) else Size(target[0], target[1])
    if size.longest > frame.longest_side:
        factor = frame.longest_side / size.longest
        size = Size(
            max(1, math.floor(size.width * factor + 0.5)),
            max(1, math.floor(size.height * factor + 0.5)),
        )
    across = min(size.width, size.height) / rules.PRINT_PPI * 25.4
    if across < rules.MIN_PLACE_MM:
        raise Refused(
            f"a place of {component_type} prints {across:.1f} mm across its shorter side; "
            f"a file is made for at least {rules.MIN_PLACE_MM} mm"
        )
    if not frame.takes(size):
        low, high = frame.narrowest, frame.widest
        raise Refused(
            f"{component_type} is made from {low:g} to {high:g} times as wide as high; "
            f"this place is {size.width / size.height:.2f} times as wide"
        )
    return frame, size


def encoded(component_type: str, image: Image.Image, geometry: dict, fmt: str | None) -> Rendered:
    """The file of an image, for the geometry the caller measured: JPEG, or
    PNG where there is transparency or the type takes no JPEG."""
    formats = rules.rule(component_type).formats
    plain = bool({"jpg", "jpeg"} & set(formats)) and not images.has_alpha(image)
    suffix = fmt or (JPEG if plain else PNG)
    data = images.encode(image, suffix)
    if suffix not in formats:
        raise Refused(f"a file of {component_type} is one of: " + ", ".join(formats))
    return Rendered(
        data,
        suffix,
        image.width,
        image.height,
        images.digest(data),
        len(data),
        geometry,
    )


def _geometry(
    framing: images.Framing,
    size: Size,
    place: Size,
    placed: images.Placed,
    **facts: object,
) -> dict:
    return {
        **framing.facts(size),
        "target": [place.width, place.height],
        "scale": round(placed.scale, 6),
        "below_target": placed.below,
        "encoder": ENCODER,
        **facts,
    }


def _cut(
    component_type: str,
    picture: images.Decoded,
    framing: images.Framing,
    place: Size,
    *,
    fmt: str | None,
    **facts: object,
) -> Rendered:
    size = Size(picture.image.width, picture.image.height)
    placed = images.render(picture.image, framing, place)
    geometry = _geometry(
        framing,
        size,
        place,
        placed,
        source=[picture.size.width, picture.size.height],
        color=picture.color,
        **facts,
    )
    return encoded(component_type, placed.image, geometry, fmt)


# --- The photo types --------------------------------------------------------------


def photo(
    picture: images.Decoded, target: Size | tuple[int, int] | None = None, *, fmt: str | None = None
) -> Rendered:
    """V01: the picture itself, whole, as a derivative.

    Nothing is cut and nothing is enlarged: the file is the picture at the
    size of its place or smaller, re-encoded without metadata.
    """
    _frame, place = place_of("V01", target)
    size = Size(picture.image.width, picture.image.height)
    return _cut("V01", picture, images.whole(size, place.aspect), place, fmt=fmt)


def wide(
    picture: images.Decoded,
    target: Size | tuple[int, int] | None = None,
    *,
    focus: object = None,
    hold: Sequence[Region] = (),
    keep: Sequence[Region] = (),
    fmt: str | None = None,
) -> Rendered:
    """V07: the panorama -- the asked proportion cut from one picture.

    The frame is placed by the focal point, or by the protected subjects
    (``hold``); a subject the cut would lose keeps the whole picture
    (``geometry["fit"]`` says ``contain``, and ``geometry["not_cut"]`` names
    what kept it). With no focal point and no located subject nothing is cut
    either: the whole picture is left to be contained, never a blind cut from
    the middle.
    """
    _frame, place = place_of("V07", target)
    size = Size(picture.image.width, picture.image.height)
    if focus is None and not hold:
        # Nothing says where to cut, so nothing is cut: a panorama with no
        # located subject and no focal point is the whole picture, to be
        # contained in its place on the background of the template -- never a
        # blind cut from the middle (spec/04).
        framing = images.whole(size, place.aspect)
    else:
        framing = images.trim(size, place.aspect, focus=focus, hold=hold, keep=keep)
    return _cut("V07", picture, framing, place, fmt=fmt)


def inset(
    picture: images.Decoded,
    subject: Region,
    target: Size | tuple[int, int] | None = None,
    *,
    hold: Sequence[Region] = (),
    keep: Sequence[Region] = (),
    fmt: str | None = None,
) -> Rendered:
    """V10: a detail -- the frame around ``subject`` at the asked proportion.

    The detail must have pixels of its own: under ``DETAIL_MINIMUM`` of its
    place it is not made (the catalog asks for "sufficient resolution").
    """
    _frame, place = place_of("V10", target)
    size = Size(picture.image.width, picture.image.height)
    framing = images.detail(size, subject, place.aspect, hold=hold, keep=keep)
    rendered = _cut("V10", picture, framing, place, fmt=fmt)
    return _enough(rendered, place)


def artifact(
    picture: images.Decoded,
    subject: Region | None,
    target: Size | tuple[int, int] | None = None,
    *,
    hold: Sequence[Region] = (),
    keep: Sequence[Region] = (),
    rights: bool | None = None,
    fmt: str | None = None,
) -> Rendered:
    """V12: the real artifact -- the frame around ``subject`` at the subject's
    own proportion, or the whole picture when no object is named.

    ``rights`` says whether the right to show the artifact is on record. When
    it is refused the artifact is not made. None -- this build has no such
    record -- is written to the geometry as ``not_recorded``, where a review
    of the book can see it. A document is saved as a PNG: lossless, whatever
    a scan or a screenshot carries.
    """
    if rights is False:
        raise Refused("the right to show this artifact is not given")
    _frame, place = place_of("V12", target)
    size = Size(picture.image.width, picture.image.height)
    framing = (
        images.whole(size)
        if subject is None
        else images.detail(size, subject, None, hold=hold, keep=keep)
    )
    return _cut(
        "V12",
        picture,
        framing,
        place,
        fmt=fmt or PNG,
        rights="recorded" if rights else "not_recorded",
    )


def _enough(rendered: Rendered, place: Size) -> Rendered:
    asked = (place.width * DETAIL_MINIMUM, place.height * DETAIL_MINIMUM)
    if rendered.width < asked[0] or rendered.height < asked[1]:
        raise Refused(
            f"the detail has not enough pixels for its place: it is "
            f"{rendered.width} × {rendered.height}, and the place asks for at least "
            f"{math.ceil(asked[0])} × {math.ceil(asked[1])}"
        )
    return rendered


# --- The montage ------------------------------------------------------------------


def grid(count: int, aspect: object) -> tuple[int, ...]:
    """The fixed subtemplates of a montage: one, two or three rows of the same
    height, each split as evenly as its count allows, so that no cell is left
    empty. Which one is fixed by the count and by the proportion of the place
    alone -- the rows whose cells come nearest to the proportion of a photo.
    Nothing here looks at a picture."""
    if type(count) is not int or not 1 <= count <= TILES_MAX:
        raise ValueError(f"a montage is made from 1 to {TILES_MAX} photos")
    proportion = images.ratio(aspect)
    best: tuple[Fraction, int] | None = None
    for rows in (1, 2, 3):
        cells = -(-count // rows)
        cell = proportion * rows / cells
        # How far the proportion of a cell is from that of a photo, either
        # way around. It is compared as an exact number, so that two grids
        # as far as each other are a tie -- and the one with fewer rows wins.
        away = max(cell / PHOTO_ASPECT, PHOTO_ASPECT / cell)
        if best is None or away < best[0]:
            best = (away, rows)
    rows = best[1]
    share, extra = divmod(count, rows)
    return (share + 1,) * extra + (share,) * (rows - extra)


def _edges(total: int, parts: int, gap: int) -> list[tuple[int, int]]:
    """Where ``parts`` cells of equal size go along ``total`` pixels, with a
    gap of ``gap`` between them and none at the ends."""
    return [
        (
            math.floor(index * (total + gap) / parts + 0.5),
            math.floor((index + 1) * (total + gap) / parts + 0.5) - gap,
        )
        for index in range(parts)
    ]


def montage(
    tiles: Iterable[tuple[images.Decoded, str]],
    target: Size | tuple[int, int] | None = None,
    *,
    count: int | None = None,
    fmt: str | None = None,
) -> Rendered:
    """V06: the header -- the photos named, each shown whole in its own cell.

    ``tiles`` are ``(picture, reference)`` in reading order: left to right,
    top to bottom. They may arrive one at a time -- a generator hands a
    header's photos over as they are drawn, so a header of twelve keeps one
    photo's pixels in the worker, not twelve's; ``count`` names how many will
    arrive (the length of the sequence, when the tiles come as one). No photo
    is cut: each is brought to fit its cell whole, so no subject can be lost
    in a header; a gap of background separates the cells, so the photos read
    as the separate photos they are -- a montage is never a scene that was
    never photographed. A photo is not enlarged beyond ``TILE_GROWTH``: one
    with too few pixels for its cell is shown smaller, in the middle of it.
    """
    if target is None:
        raise Refused("a montage is made for its place: give its width and height in pixels")
    if count is None:
        count = len(tiles)
    if not 1 <= count <= TILES_MAX:
        raise Refused(f"a montage is made from 1 to {TILES_MAX} photos")
    _frame, place = place_of("V06", target)
    rows = grid(count, place.aspect)
    gap = max(2, round(place.width * GUTTER))
    canvas = Image.new("RGB", (place.width, place.height), BACKGROUND)
    facts: list[dict] = []
    # A photo with too few pixels for its cell was not enlarged beyond the limit.
    short = False

    drawn = 0
    for index, (picture, reference) in enumerate(tiles):
        if index >= count:
            raise Refused(f"a montage is made from 1 to {TILES_MAX} photos: more arrived")
        row = next(number for number in range(len(rows)) if index < sum(rows[: number + 1]))
        column = index - sum(rows[:row])
        top, bottom = _edges(place.height, len(rows), gap)[row]
        left, right = _edges(place.width, rows[row], gap)[column]
        cell_w, cell_h = right - left, bottom - top
        tile = picture.image
        factor = min(cell_w / tile.width, cell_h / tile.height, TILE_GROWTH)
        size = (
            max(1, math.floor(tile.width * factor + 0.5)),
            max(1, math.floor(tile.height * factor + 0.5)),
        )
        if size != tile.size:
            tile = tile.resize(size, images.RESAMPLING)
        x = left + (cell_w - size[0]) // 2
        y = top + (cell_h - size[1]) // 2
        # A tile brought above its own size was scaled up, by however little:
        # the file says so, whatever the limit it stopped at.
        short = short or factor > 1
        if images.has_alpha(tile):
            canvas.paste(tile, (x, y), tile)
        else:
            canvas.paste(tile, (x, y))
        facts.append(
            {
                "ref": reference,
                "cell": [left, top, cell_w, cell_h],
                "box": [x, y, size[0], size[1]],
                "scale": round(factor, 6),
                "source": [picture.size.width, picture.size.height],
            }
        )
        drawn = index + 1
        del picture, tile  # drawn: its pixels are let go before the next decode

    if drawn < count:
        raise Refused(f"a montage is made from {count} photos; {drawn} arrived")

    geometry = {
        "fit": images.EXACT,
        "crop": None,
        "focal": [0.5, 0.5],
        "subjects": [],
        "target": [place.width, place.height],
        "below_target": short,
        "encoder": ENCODER,
        "rows": list(rows),
        "gap": gap,
        "tiles": facts,
    }
    return encoded("V06", canvas, geometry, fmt)


__all__ = [
    "BACKGROUND",
    "DETAIL_MINIMUM",
    "ENCODER",
    "GUTTER",
    "PHOTO_ASPECT",
    "TILES_MAX",
    "TILE_GROWTH",
    "TYPES",
    "Rendered",
    "artifact",
    "encoded",
    "grid",
    "inset",
    "montage",
    "photo",
    "place_of",
    "wide",
]
