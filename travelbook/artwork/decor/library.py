"""The eight decorations, what each draws, and the order they stack in.

The z-order is fixed per decoration and unique among them: the texture lies
under everything, the frame, medallion and ribbon over it, and a template
places a decoration at exactly that layer -- ``placement`` refuses any other.
The clip rule says what may bound the drawing: the texture and the frame are
bounded by their slot (``slot``), the rest is free (``free``) and may be
clipped if the template passes a rectangle that lies inside the slot.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from math import ceil, cos, pi, radians, sin

from travelbook.artwork.decor.texture import TILE_MM, grain_data_uri
from travelbook.artwork.graphics.base import (
    ACCENT,
    HAIRLINE,
    INK,
    INK_SOFT,
    LETTER_MAX,
    MIN_TYPE_MM,
    PAPER,
    Refusal,
)
from travelbook.artwork.graphics.measure import string_width
from travelbook.artwork.graphics.svg import Document, coord

# Drawn for this project; no third-party art is imported or bundled. The line
# is provenance for the release record. It does not reach a page record here:
# a page record that names the licence of every placed decoration is work of
# the publishing pull request (PR-28), not of this package.
LICENSE = "Drawn for TravelBook MVP; original geometry of this package, no third-party art."

# The texture is rendered once, on first use, from fixed arithmetic: the
# same bytes every build.
_TEXTURE_URI: str | None = None


def _texture() -> str:
    global _TEXTURE_URI
    if _TEXTURE_URI is None:
        _TEXTURE_URI = grain_data_uri()
    return _TEXTURE_URI


@dataclass(frozen=True, slots=True)
class Decor:
    """One decoration of the template library."""

    id: str
    name: str
    license: str
    z_order: int
    clip_rule: str  # "slot" or "free"
    draw: Callable[[Document, float, float, str | None], None]


def _arrow(doc: Document, w: float, h: float, inscription: str | None) -> None:
    stroke = {"stroke": INK, "stroke-width": f"{max(0.45, min(w, h) * 0.045):.2f}", "fill": "none"}
    y = h * 0.5
    with doc.group(**stroke):
        doc.line(w * 0.08, y, w * 0.8, y)
    head = max(2.0, min(w, h) * 0.16)
    doc.polygon(
        f"{w * 0.8:.2f},{y - head:.2f} {w * 0.94:.2f},{y:.2f} {w * 0.8:.2f},{y + head:.2f}",
        fill=INK,
    )


def _dashes(doc: Document, w: float, h: float, inscription: str | None) -> None:
    y = h * 0.5
    stroke = max(0.4, min(w, h) * 0.035)
    doc.line(
        w * 0.06,
        y,
        w * 0.94,
        y,
        stroke=ACCENT,
        stroke_width=f"{stroke:.2f}",
        stroke_dasharray=f"{stroke * 2.6:.2f} {stroke * 2.2:.2f}",
        stroke_linecap="round",
    )


def _frame(doc: Document, w: float, h: float, inscription: str | None) -> None:
    doc.rect(1.0, 1.0, w - 2.0, h - 2.0, fill="none", stroke=INK, stroke_width="0.55")
    doc.rect(2.6, 2.6, w - 5.2, h - 5.2, fill="none", stroke=HAIRLINE, stroke_width="0.3")


def _medallion(doc: Document, w: float, h: float, inscription: str | None) -> None:
    cx, cy = w * 0.5, h * 0.5
    r = min(w, h) * 0.5 - 1.0
    doc.circle(cx, cy, r, fill="none", stroke=INK, stroke_width="0.7")
    doc.circle(cx, cy, r - 1.8, fill="none", stroke=ACCENT, stroke_width="0.35")
    doc.circle(cx, cy, max(0.8, r * 0.14), fill=ACCENT)


def _stamp(doc: Document, w: float, h: float, inscription: str | None) -> None:
    """The stamp the handoff names D05 (``Штамп``): one slightly irregular,
    tilted outline with the inscription inside, verbatim. The word is owned
    by the template, per language, and the producer that reads the template
    record (PR-23) hands it here -- it never comes from a payload and is
    never invented. A stamp is never dated: an inscription with a digit is
    refused. Without an inscription nothing is drawn
    (``missing_inscription``): the contract's fallback for this type is to
    skip it."""
    if not isinstance(inscription, str) or not inscription:
        raise Refusal(
            "missing_inscription",
            "the stamp draws its template's word, and none was given",
        )
    if any(char.isdigit() for char in inscription):
        raise Refusal("payload", "a stamp is never dated: its inscription carries no digit")
    # The word is measured in the pinned Lato bold. The rule keeps four
    # millimetres on each side of the slot for the tilt (4 degrees) and the
    # wobble of the hand-drawn outline -- and the size steps down, inside
    # the range the style allows, until all four corners of the word's box
    # lie inside the outline's worst-wobbled ellipse; below the minimum
    # type the stamp refuses (any slot geometry D05 takes).
    per_em = string_width(inscription, 1.0, bold=True) or len(inscription) * LETTER_MAX
    cx, cy = w * 0.5, h * 0.5
    tilt = radians(-4.0)
    radius_x, radius_y = w * 0.5 - 2.5, h * 0.5 - 2.0
    cos_t, sin_t = cos(tilt), sin(tilt)

    def corners_inside(size: float) -> bool:
        half_w = string_width(inscription, size, bold=True) / 2
        baseline = cy + size * 0.36
        for dx in (-half_w, half_w):
            for dy in (baseline - cy - size * 0.8, baseline - cy + size * 0.2):
                ex = dx * cos_t + dy * sin_t
                ey = dy * cos_t - dx * sin_t
                if (ex / (radius_x * 0.945)) ** 2 + (ey / (radius_y * 0.945)) ** 2 > 1.0:
                    return False
        return True

    size = min(h * 0.32, (w - 8.0) / per_em)
    if size < MIN_TYPE_MM:
        raise Refusal("does_not_fit", f"the inscription {inscription!r} does not fit the stamp")
    while not corners_inside(size):
        candidate = round(size - 0.1, 2)
        if candidate < MIN_TYPE_MM:
            raise Refusal("does_not_fit", f"the inscription {inscription!r} does not fit the stamp")
        size = max(candidate, MIN_TYPE_MM)
    points = []
    for step in range(40):
        angle = step * (2 * pi / 40)
        wobble = 1.0 + 0.035 * sin(3 * angle + 0.7) + 0.02 * sin(7 * angle + 2.1)
        x = radius_x * wobble * cos(angle)
        y = radius_y * wobble * sin(angle)
        vx = cx + x * cos(tilt) - y * sin(tilt)
        vy = cy + x * sin(tilt) + y * cos(tilt)
        points.append(f"{coord(vx)},{coord(vy)}")
    doc.polygon(" ".join(points), fill="none", stroke=INK_SOFT, stroke_width="0.55")
    doc.text(cx, cy + size * 0.36, inscription, size=size, anchor="middle", weight="bold")


def _ribbon(doc: Document, w: float, h: float, inscription: str | None) -> None:
    band_top, band_bottom = h * 0.32, h * 0.68
    left, right = w * 0.14, w * 0.86
    doc.rect(left, band_top, right - left, band_bottom - band_top, fill=ACCENT)
    fold = max(1.4, h * 0.09)
    doc.polygon(
        f"{left:.2f},{band_top:.2f} {w * 0.04:.2f},{band_top - fold:.2f} "
        f"{w * 0.04:.2f},{band_bottom + fold:.2f} {left:.2f},{band_bottom:.2f}",
        fill="#8a4630",
    )
    doc.polygon(
        f"{right:.2f},{band_top:.2f} {w * 0.96:.2f},{band_top - fold:.2f} "
        f"{w * 0.96:.2f},{band_bottom + fold:.2f} {right:.2f},{band_bottom:.2f}",
        fill="#8a4630",
    )


def _texture_draw(doc: Document, w: float, h: float, inscription: str | None) -> None:
    """Paper and its grain, tiled at the print scale: every tile covers
    ``TILE_MM`` of paper (the contract names the scale of print for D07), so
    the grain keeps its size on paper and never grows with the slot."""
    doc.rect(0, 0, w, h, fill=PAPER)
    columns = ceil(w / TILE_MM)
    rows = ceil(h / TILE_MM)
    for row in range(rows):
        for column in range(columns):
            doc.image_png(column * TILE_MM, row * TILE_MM, TILE_MM, TILE_MM, _texture())


def _divider(doc: Document, w: float, h: float, inscription: str | None) -> None:
    y = h * 0.5
    with doc.group(**{"stroke": INK_SOFT, "stroke-width": "0.4", "fill": "none"}):
        doc.line(w * 0.06, y, w * 0.42, y)
        doc.line(w * 0.58, y, w * 0.94, y)
    d = min(w, h) * 0.09 + 0.8
    doc.polygon(
        f"{w * 0.5:.2f},{y - d:.2f} {w * 0.5 + d:.2f},{y:.2f} "
        f"{w * 0.5:.2f},{y + d:.2f} {w * 0.5 - d:.2f},{y:.2f}",
        fill=ACCENT,
    )
    doc.circle(w * 0.06, y, 0.5, fill=INK_SOFT)
    doc.circle(w * 0.94, y, 0.5, fill=INK_SOFT)


# The library, in the order of the ids. The z-orders are fixed and unique:
# the texture lies under everything, the ribbon over it.
DECORS: dict[str, Decor] = {
    entry.id: entry
    for entry in (
        Decor("D01", "Arrow", LICENSE, 30, "free", _arrow),
        Decor("D02", "Dashed rule", LICENSE, 31, "free", _dashes),
        Decor("D03", "Frame", LICENSE, 40, "slot", _frame),
        Decor("D04", "Medallion", LICENSE, 45, "free", _medallion),
        Decor("D05", "Stamp", LICENSE, 20, "free", _stamp),
        Decor("D06", "Ribbon", LICENSE, 50, "free", _ribbon),
        Decor("D07", "Paper texture", LICENSE, 10, "slot", _texture_draw),
        Decor("D08", "Divider", LICENSE, 35, "free", _divider),
    )
}


def decor(decor_id: object) -> Decor:
    """The decoration of ``decor_id``; anything the eight do not name is
    refused, never drawn."""
    if not isinstance(decor_id, str) or decor_id not in DECORS:
        known = ", ".join(sorted(DECORS))
        raise Refusal("unknown_decor", f"{decor_id!r} is no decoration of this package ({known})")
    return DECORS[decor_id]


__all__ = ["DECORS", "LICENSE", "Decor", "decor"]
