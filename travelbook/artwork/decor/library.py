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
from math import ceil, cos, radians, sin

from travelbook.artwork.decor.texture import TILE_MM, grain_data_uri
from travelbook.artwork.graphics.base import ACCENT, HAIRLINE, INK, INK_SOFT, PAPER, Refusal
from travelbook.artwork.graphics.svg import Document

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
    draw: Callable[[Document, float, float], None]


def _arrow(doc: Document, w: float, h: float) -> None:
    stroke = {"stroke": INK, "stroke-width": f"{max(0.45, min(w, h) * 0.045):.2f}", "fill": "none"}
    y = h * 0.5
    with doc.group(**stroke):
        doc.line(w * 0.08, y, w * 0.8, y)
    head = max(2.0, min(w, h) * 0.16)
    doc.polygon(
        f"{w * 0.8:.2f},{y - head:.2f} {w * 0.94:.2f},{y:.2f} {w * 0.8:.2f},{y + head:.2f}",
        fill=INK,
    )


def _dashes(doc: Document, w: float, h: float) -> None:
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


def _frame(doc: Document, w: float, h: float) -> None:
    doc.rect(1.0, 1.0, w - 2.0, h - 2.0, fill="none", stroke=INK, stroke_width="0.55")
    doc.rect(2.6, 2.6, w - 5.2, h - 5.2, fill="none", stroke=HAIRLINE, stroke_width="0.3")


def _medallion(doc: Document, w: float, h: float) -> None:
    cx, cy = w * 0.5, h * 0.5
    r = min(w, h) * 0.5 - 1.0
    doc.circle(cx, cy, r, fill="none", stroke=INK, stroke_width="0.7")
    doc.circle(cx, cy, r - 1.8, fill="none", stroke=ACCENT, stroke_width="0.35")
    doc.circle(cx, cy, max(0.8, r * 0.14), fill=ACCENT)


def _stamp(doc: Document, w: float, h: float) -> None:
    """The stamp the handoff names D05 (``Штамп``): a round mark of
    decorative lettering, never a fake document. The inscription is drawn as
    abstract strokes of no language -- the payload carries no text field, and
    the renderer invents none -- around an empty centre: no wording, no
    date, no notched border, nothing an official mark could be mistaken
    for."""
    cx, cy = w * 0.5, h * 0.5
    radius = min(w, h) * 0.5 - 1.0
    doc.circle(cx, cy, radius, fill="none", stroke=INK_SOFT, stroke_width="0.55")
    band = radius * 0.72
    doc.circle(cx, cy, band + radius * 0.2, fill="none", stroke=HAIRLINE, stroke_width="0.35")
    # The inscription band: strokes of one length around the ring, like
    # lettering read from too far away to read.
    strokes = 36
    for step in range(strokes):
        angle = radians(step * (360 / strokes))
        inner_x = cx + band * cos(angle)
        inner_y = cy + band * sin(angle)
        outer_x = cx + (band + radius * 0.16) * cos(angle)
        outer_y = cy + (band + radius * 0.16) * sin(angle)
        doc.line(inner_x, inner_y, outer_x, outer_y, stroke=INK_SOFT, stroke_width="0.5")
    doc.circle(cx, cy, band, fill="none", stroke=HAIRLINE, stroke_width="0.35")
    # The centre: a small ring and its dot, deliberately not an emblem.
    doc.circle(cx, cy, band * 0.55, fill="none", stroke=ACCENT, stroke_width="0.4")
    doc.circle(cx, cy, max(0.7, radius * 0.06), fill=ACCENT)


def _ribbon(doc: Document, w: float, h: float) -> None:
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


def _texture_draw(doc: Document, w: float, h: float) -> None:
    """Paper and its grain, tiled at the print scale: every tile covers
    ``TILE_MM`` of paper (the contract names the scale of print for D07), so
    the grain keeps its size on paper and never grows with the slot."""
    doc.rect(0, 0, w, h, fill=PAPER)
    columns = ceil(w / TILE_MM)
    rows = ceil(h / TILE_MM)
    for row in range(rows):
        for column in range(columns):
            doc.image_png(column * TILE_MM, row * TILE_MM, TILE_MM, TILE_MM, _texture())


def _divider(doc: Document, w: float, h: float) -> None:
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
