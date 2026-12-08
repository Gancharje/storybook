"""The bbox QA overlay: the boxes an analysis drew, over the proxy of its photo.

An overlay is for whoever checks what L1 saw (``manage.py l1_overlay``): it is
written to the private storage of the trip, like every other private file, and
reached like one. It proves nothing about a box being right -- that a person
judges -- and it adds nothing to a photo: a rectangle per object candidate, a
number, a line broken off for one the analysis was uncertain about, and above
the photo the list of what the numbers stand for. A candidate without a box
gets neither a rectangle nor a number.
"""

from __future__ import annotations

import io
from collections.abc import Sequence
from dataclasses import dataclass

from django.conf import settings
from PIL import Image, ImageDraw, ImageFont, ImageOps

from travelbook.core import fonts
from travelbook.core.storage import InvalidKey, LocalStorage, derived_key, key_belongs_to
from travelbook.knowledge import analysis
from travelbook.knowledge.models import Certainty, PhotoAnalysis

# The long edge of an overlay: a proxy is bounded already; this bounds the
# picture whoever checks it opens, whatever the proxy's size.
MAX_SIDE = 1600
LINE = 4
DASH, GAP = 14, 9
TAG = 30
FONT_SIZE = 20
LINE_HEIGHT = FONT_SIZE + 10
MARGIN = 10
PAPER = (252, 251, 248)
INK = (29, 35, 43)
WHITE = (255, 255, 255)
COLOURS = (
    (232, 0, 61),
    (0, 168, 232),
    (191, 160, 0),
    (0, 170, 80),
    (160, 80, 210),
    (240, 110, 0),
)

Box = tuple[float, float, float, float]


@dataclass(frozen=True, slots=True)
class Candidate:
    """One object candidate as it is drawn: its label, whether the analysis
    was sure of it, and its box relative to the photo, or None."""

    label: str
    certainty: str
    bbox: Box | None


def boxes_of(kept: PhotoAnalysis) -> list[Candidate]:
    """The candidates of the analysis in force that have a box, in the order
    they were made: ``kept`` is the generation the versions select, and its
    own records are read, the way the barrier and the progress read their
    generation — not the flags that move around it."""
    found = []
    for candidate in kept.object_candidates.order_by("created_at", "id"):
        if candidate.bbox_xmin is None:
            continue
        found.append(
            Candidate(
                candidate.label,
                candidate.certainty,
                (
                    candidate.bbox_xmin,
                    candidate.bbox_ymin,
                    candidate.bbox_xmax,
                    candidate.bbox_ymax,
                ),
            )
        )
    return found


def font() -> ImageFont.FreeTypeFont | None:
    """The pinned font of the project's pages (``TRAVELBOOK_FONT_ROOT``), with
    the letters of every language a trip is written in; None when the fonts
    are not there -- the legend then says so instead of drawing the boxes the
    fallback writes for what it cannot show."""
    return fonts.pinned_face("lato/Lato-Regular.ttf", FONT_SIZE)


def one_line(text: str) -> str:
    """A label on one line: the characters of the text in one run, whatever
    line breaks or tabs it holds."""
    return " ".join(text.split())


def band_height(count: int) -> int:
    """How tall the list above the photo is, for ``count`` boxes."""
    return 10 + count * LINE_HEIGHT


def pixels(bbox: Box, size: tuple[int, int]) -> tuple[int, int, int, int]:
    """The corners of a box in pixels of a picture of ``size``, inclusive and
    inside the picture; a box thinner than a pixel is a pixel, never a box
    turned inside out."""
    width, height = size
    x0 = max(0, round(bbox[0] * width))
    y0 = max(0, round(bbox[1] * height))
    x1 = min(width - 1, round(bbox[2] * width) - 1)
    y1 = min(height - 1, round(bbox[3] * height) - 1)
    return x0, y0, max(x1, x0), max(y1, y0)


def _dashed(draw: ImageDraw.ImageDraw, box: tuple[int, int, int, int], colour, width: int) -> None:
    x0, y0, x1, y1 = box

    def run(start: int, end: int, vertical: bool, at: int) -> None:
        position = start
        while position < end:
            stop = min(position + DASH, end)
            if vertical:
                draw.rectangle((at, position, at + width - 1, stop), fill=colour)
            else:
                draw.rectangle((position, at, stop, at + width - 1), fill=colour)
            position = stop + GAP

    run(x0, x1, False, y0)
    run(x0, x1, False, y1 - width)
    run(y0 + width, y1 - width, True, x0)
    run(y0 + width, y1 - width, True, x1 - width)


def _fitted(draw: ImageDraw.ImageDraw, text: str, face, width: int) -> str:
    """The text cut to ``width`` pixels, with an ellipsis where it was cut."""
    if draw.textlength(text, font=face) <= width:
        return text
    while text and draw.textlength(text + "…", font=face) > width:
        text = text[:-1]
    return text + "…"


def draw(proxy: bytes, boxes: Sequence[Candidate], *, max_side: int = MAX_SIDE) -> bytes:
    """The overlay as a PNG: the proxy -- oriented, as it was sent -- with
    every box drawn on it and the list of labels above it."""
    with Image.open(io.BytesIO(proxy)) as opened:
        image = ImageOps.exif_transpose(opened)
    if image.mode != "RGB" and (image.mode == "P" or "A" in image.getbands()):
        image = image.convert("RGBA")
    if image.mode == "RGBA":
        flat = Image.new("RGB", image.size, WHITE)
        flat.paste(image, mask=image.getchannel("A"))
        image = flat
    else:
        image = image.convert("RGB")
    if max(image.size) > max_side:
        image.thumbnail((max_side, max_side), Image.Resampling.LANCZOS)

    band = band_height(len(boxes))
    picture = Image.new("RGB", (image.width, image.height + band), PAPER)
    picture.paste(image, (0, band))
    pen = ImageDraw.Draw(picture)
    face = font()
    if face is None:
        # The fallback writes a box for every letter it cannot show: the
        # labels are withheld, and the picture says why.
        pen.text(
            (MARGIN, 5),
            "The pinned fonts are missing: the labels of the boxes are not drawn.",
            INK,
        )
    for number, candidate in enumerate(boxes, start=1):
        colour = COLOURS[(number - 1) % len(COLOURS)]
        if face is not None:
            label = _fitted(
                pen, f"{number} {one_line(candidate.label)}", face, image.width - 2 * MARGIN
            )
            pen.text((MARGIN, 5 + (number - 1) * LINE_HEIGHT), label, INK, face)
        x0, y0, x1, y1 = pixels(candidate.bbox, image.size)
        top = y0 + band
        box = (x0, top, x1, y1 + band)
        if candidate.certainty == Certainty.UNCERTAIN:
            _dashed(pen, box, colour, LINE)
        else:
            pen.rectangle(box, outline=colour, width=LINE)
        # The number sits in a square of the box's colour, inside its top-left corner.
        pen.rectangle((x0, top, min(x1, x0 + TAG), min(y1 + band, top + TAG)), fill=colour)
        pen.text((x0 + 7, top + 3), str(number), WHITE, face)
    buffer = io.BytesIO()
    picture.save(buffer, format="PNG")
    return buffer.getvalue()


def legend(boxes: Sequence[Candidate]) -> list[str]:
    """What the numbers stand for, as the command writes it."""
    return [
        f"{number} {one_line(candidate.label)} ({candidate.certainty}) "
        + " ".join(f"{value:.4g}" for value in candidate.bbox)
        for number, candidate in enumerate(boxes, start=1)
    ]


def read_proxy(trip, asset_ref: str, *, storage: LocalStorage | None = None) -> bytes:
    """The proxy of the photo: the picture the model was shown, read by the
    key the assets service of the trip keeps for it. Never an original, and
    never a file of another trip."""
    store = storage if storage is not None else analysis.private_storage()
    asset = analysis.active_asset(trip, asset_ref)
    key = analysis.field(asset, "proxy_key")
    if not key_belongs_to(key, trip.id):
        raise InvalidKey("the proxy of a photo is stored under its own trip")
    with store.open(key) as handle:
        return handle.read()


def make(trip, kept: PhotoAnalysis, *, storage: LocalStorage | None = None) -> str:
    """The overlay of one accepted analysis, written to the private storage of
    the trip as a derivative; the key of the picture is returned. The key is
    the analysis's own: a second run of the command writes the same file again
    where the first put it, instead of leaving a new one behind every run."""
    store = storage if storage is not None else analysis.private_storage()
    proxy = read_proxy(trip, kept.asset_ref, storage=store)
    key = derived_key(trip.id, "derivative", kept.id, "png")
    return store.save_as(key, draw(proxy, boxes_of(kept)))


__all__ = [
    "MAX_SIDE",
    "Candidate",
    "band_height",
    "boxes_of",
    "draw",
    "font",
    "legend",
    "make",
    "one_line",
    "pixels",
    "read_proxy",
]
