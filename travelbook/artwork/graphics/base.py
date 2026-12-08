"""The shared vocabulary of the information graphics.

A renderer is a pure function of its inputs: a request whose payload passed
the payload contract, and the slot -- the geometry it is drawn for, in
millimetres. It returns a ``Graphic``: the SVG as text, the intrinsic size,
every string it drew (for the capacity checks of the layout pull requests)
and the references it drew from. Anything it refuses to draw is a
``Refusal``: one code that names why, and a message for the caller.

The renderer writes only what it was given. No number that is not a number of
the request can appear in the SVG, no meaning is read out of a text, and no
clock, network, database or model is touched: the same request and slot give
the same bytes.
"""

from __future__ import annotations

from dataclasses import dataclass

# The fixed hand of the v0.3 style: every renderer and every decoration draws
# with these inks on this paper, so a page keeps one voice. Nothing here reads
# a style setting: the fixed style is the contract of this package.
INK = "#32302c"
INK_SOFT = "#6f6a63"
PAPER = "#f7f4ee"
HAIRLINE = "#c9c2b6"
ACCENT = "#a4553c"

# The type roles of spec/04, installed as system packages: no font file is
# bundled and none is fetched at draw time. A rasterizer that has neither
# falls back to its own default; the vector text stays vector text.
FONT = "Lato, Noto Serif, sans-serif"

# The smallest type the fixed roles of spec/04 ever use: 8.5 pt, the meta
# role. A renderer refuses (``does_not_fit``) rather than draw a text below
# it, and never shrinks a role below it to make a label fit.
MIN_TYPE_MM = 8.5 * 25.4 / 72

# The measure of a letter, as a share of its size: the estimate the package
# wraps lines with. It reads no meaning and measures no font file.
LETTER = 0.52

# The measure a fit check uses, measured in the pinned Lato of ADR-0004: the
# widest average advance per character of the style's letters and digits --
# the Cyrillic capitals, 0.7508 em in the bold weight -- rounded up to
# 0.01 em. A run drawn from one class (capitals, lowercase, digits) or a mix
# of them stays under it, so a text that passes a fit check cannot leave its
# box by under-measuring. The widest single letter is wider still (the Cyrillic
# Щ is 1.134 em in the bold weight) and a run of nothing but wide capitals can
# pass the bound and overrun: PR-28 measures real glyphs per label.
LETTER_MAX = 0.76


@dataclass(frozen=True, slots=True)
class Slot:
    """The geometry a graphic is drawn for, in millimetres.

    ``subject_ref`` is the subject the slot belongs to (``same_subject_as`` of
    the template): only the callout reads it, and only to refuse an anchor
    that does not match.
    """

    width_mm: float
    height_mm: float
    subject_ref: str | None = None


@dataclass(frozen=True, slots=True)
class Text:
    """One text node of a drawing, with the box it was drawn in.

    ``x`` and ``y`` are the left and the top of the box, in millimetres; the
    box is the one the fit bound ``LETTER_MAX`` measures, not the ink of a
    font. The page pull requests read these to place the drawing and to
    detect an overflow; nothing here decides for them.
    """

    content: str
    x: float
    y: float
    width: float
    height: float


@dataclass(frozen=True, slots=True)
class Graphic:
    """What a renderer or a decoration placement made.

    ``texts`` holds every text node with its box, in draw order
    (``contents`` is what they say). ``min_font_mm`` is the smallest type the
    drawing used; ``overflow`` names the texts whose box leaves the slot. A
    renderer refuses (``does_not_fit``) instead of returning a drawing whose
    smallest type is below ``MIN_TYPE_MM`` or whose overflow is not empty, so
    a ``Graphic`` that comes back always fits; the fields are what the page
    pull requests read. ``sources`` holds the references of the payload the
    drawing rests on (claims, assets, the sources of nodes and edges); a
    decoration draws from the template alone and names none. ``decor``, ``z``
    and ``template`` are set only for a decoration placement: the id, the
    z-order it was placed at and the template that placed it.
    """

    svg: str
    width_mm: float
    height_mm: float
    texts: tuple[Text, ...] = ()
    sources: tuple[str, ...] = ()
    decor: str | None = None
    z: int | None = None
    template: str | None = None
    min_font_mm: float | None = None
    overflow: tuple[str, ...] = ()

    @property
    def contents(self) -> tuple[str, ...]:
        """What the text nodes say, in draw order."""
        return tuple(text.content for text in self.texts)


class Refusal(ValueError):
    """The renderer refuses to draw. ``code`` is one of:

    ``payload`` the payload does not hold the form the contract asks;
    ``value`` a number of the request is not a finite number;
    ``missing_unit`` a number is drawn without its unit;
    ``missing_scale`` a rating gives a value but no scale it sits on;
    ``scale`` the scale of a rating is inverted (its minimum is not below
    its maximum);
    ``range`` the value of a rating lies outside the scale it names;
    ``missing_period`` a chart is drawn without the period of its values;
    ``incomparable_units`` values of different units are drawn on one axis;
    ``negative_value`` a chart is asked to draw a value below its zero;
    ``unknown_icon`` the pictogram names no icon of the vocabulary;
    ``not_explicit_preference`` the favorite is not an explicit preference;
    ``anchor_subject`` the callout, its request and its slot disagree about
    the subject;
    ``too_many_steps`` more process steps than the fixed maximum;
    ``no_route`` an edge of the map names a node the request does not carry;
    ``self_route`` an edge of the map leads from a node to itself;
    ``not_schematic`` a map that does not declare itself schematic;
    ``duplicate`` the same node id twice in one map;
    ``missing_sources`` the palette names no asset this call carries bytes
    for;
    ``unreadable_source`` the bytes of a source are no image this build can
    decode;
    ``does_not_fit`` the drawing does not fit its slot: a text would be drawn
    below the minimum type of spec/04 or past the slot;
    ``unknown_type`` no renderer of this package draws that type;
    ``unknown_decor`` no decoration of this package carries that id;
    ``unknown_style`` a decoration is asked for a style this build does not
    own;
    ``missing_inscription`` the stamp draws its template's word, and none
    was given;
    ``z_order`` the decoration is placed at a z-order that is not its fixed
    one;
    ``clip`` the clip of a decoration is missing or lies outside its slot.
    """

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message

    def __str__(self) -> str:
        return f"{self.code}: {self.message}"


__all__ = [
    "ACCENT",
    "FONT",
    "HAIRLINE",
    "INK",
    "INK_SOFT",
    "PAPER",
    "Graphic",
    "Refusal",
    "Slot",
]
