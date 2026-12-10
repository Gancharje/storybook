"""The production half of the registry: how each of the 39 types is made.

``registry`` holds what the handoff's ``components.json`` says, byte for
byte. That file is never edited, and its words are shown, never parsed. What
it leaves to code is written out here, one row per type, as a deliberate
transcription of the "Production capabilities by ID" table of spec/04 and of
the catalog's own columns:

* ``production`` -- the baseline way of making the type. Whether a way exists
  here and now is a question for ``artwork.capabilities``, never for the
  registry: the registry says what a type is, not what this build can do;
* ``origins`` -- where a component of the type may come from. A photo is
  never generated and a generated scene is never a photo: the real and the
  generated are kept apart by this column;
* ``formats`` -- the file formats the catalog names for the type;
* ``fallbacks`` -- the types that may take the type's place. The catalog's
  own column (``components.json``, hash-checked) is the authority, with two
  rows where spec/04 is stricter and wins: V02 falls back to V01 or V10 --
  the same subject, or a detail -- and never to the generated V03, for a
  real photo is never replaced by art on its own; V12 has no fallback type
  at all (the artifact is omitted), for a document is never replaced by a
  photo. One source per row; the test names the source of every row.

* ``optional`` -- whether a book may go without the type at all. A required
  type is made, or replaced through one of its fallbacks, or the book says
  so and blocks; an optional one may be missing, visibly. The flags
  arrived with the template library (PR-23) and the layout planning
  (PR-25), as the earlier rounds of this table anticipated; for the eight
  decorations the handoff's own ``fallback`` column says the same thing
  ("нет" is required, anything else may be skipped).

The ids and the roles are not repeated here: they stay in ``registry``. A
row for a type the registry does not have, or none for one it has, is
refused when the application starts. Nothing here chooses a fallback and
nothing reads a text: which candidate is used is the planner's decision (L5
and the fixed templates), made inside these permissions.
"""

from __future__ import annotations

from dataclasses import dataclass
from fractions import Fraction
from functools import cache
from types import MappingProxyType
from typing import Protocol

from travelbook.catalog import registry
from travelbook.catalog.models import Origin

# The ways of making a component. Each is a capability a build may lack.
PRODUCTIONS = ("photo", "cutout", "montage", "generated", "vector", "template", "text")
# The file formats the catalog names. ``svg`` is the form of a system-made
# vector component: the private storage holds it (``core.storage``), and the
# rows that take it are the diagram sources -- the map V11 and the
# comparison I09 among them -- never a person's upload (spec/06: reject SVG
# uploads; the upload path stores only a decoded photo).
FORMATS = ("jpg", "jpeg", "png", "svg", "pdf")
# The version of this table: it changes when a row changes what a type is.
VERSION = "1"
# The necessity of a type (``Rule.necessity``): whether a book may go
# without it.
REQUIRED = "required"
OPTIONAL = "optional"


class Capabilities(Protocol):
    """What a build can make, as the catalog asks it of a caller: whether a
    way of making a type has a producer there and now. The profile of a
    build is its owner's notion -- nothing of it is imported here; whoever
    registers a file hands the catalog one of these."""

    def can(self, production: str) -> bool:
        """Whether ``production`` (a ``Rule.production``) has a producer."""
        ...


@dataclass(frozen=True, slots=True)
class Rule:
    """One type of the registry, as far as its production is concerned."""

    component_type: str
    production: str
    origins: tuple[str, ...]
    formats: tuple[str, ...]
    fallbacks: tuple[str, ...] = ()
    optional: bool = False

    @property
    def necessity(self) -> str:
        """``required`` or ``optional``: whether a book may go without it."""
        return OPTIONAL if self.optional else REQUIRED

    def allows_origin(self, origin: object) -> bool:
        """Whether a component of this type may come from ``origin``."""
        return origin in self.origins

    def takes(self, suffix: object) -> bool:
        """Whether a file of this suffix is a file of the type."""
        return suffix in self.formats


def _text(component_type: str, *fallbacks: str, optional: bool = False) -> Rule:
    return Rule(component_type, "text", (Origin.TEXT,), (), fallbacks, optional)


def _decoration(component_type: str, optional: bool, *formats: str) -> Rule:
    formats = formats or ("svg",)
    return Rule(component_type, "template", (Origin.DECORATIVE,), formats, (), optional)


_ROWS = (
    Rule("V01", "photo", (Origin.DOCUMENT, Origin.PHOTO_CROP), ("jpg", "jpeg", "png")),
    Rule("V02", "cutout", (Origin.PHOTO_CROP,), ("png",), ("V01", "V10")),
    Rule("V03", "generated", (Origin.GENERATED,), ("png", "svg"), ("V02", "V01")),
    Rule("V04", "generated", (Origin.GENERATED,), ("png", "svg"), ("V01",)),
    Rule("V05", "generated", (Origin.GENERATED,), ("png",), optional=True),
    Rule(
        "V06",
        "montage",
        (Origin.DOCUMENT, Origin.PHOTO_CROP, Origin.GENERATED),
        ("png", "svg"),
        optional=True,
    ),
    Rule(
        "V07",
        "photo",
        (Origin.DOCUMENT, Origin.PHOTO_CROP, Origin.GENERATED),
        ("jpg", "jpeg", "png"),
        ("V01",),
    ),
    Rule("V08", "generated", (Origin.GENERATED,), ("png", "svg"), ("V01", "T07")),
    Rule("V09", "generated", (Origin.GENERATED,), ("png", "svg"), ("V08", "T07")),
    Rule("V10", "photo", (Origin.PHOTO_CROP,), ("jpg", "jpeg", "png"), ("V01",)),
    Rule("V11", "vector", (Origin.DIAGRAM,), ("svg", "pdf"), optional=True),
    Rule(
        "V12",
        "photo",
        (Origin.DOCUMENT, Origin.PHOTO_CROP),
        ("png", "jpg", "jpeg"),
        optional=True,
    ),
    Rule("I01", "vector", (Origin.DIAGRAM,), ("svg",), ("T05",)),
    Rule("I02", "vector", (Origin.DIAGRAM,), ("svg",), ("T05",)),
    Rule("I03", "vector", (Origin.DIAGRAM,), ("svg",), ("T05",)),
    Rule("I04", "vector", (Origin.DIAGRAM,), ("svg",), ("T05", "T09")),
    Rule("I05", "vector", (Origin.DIAGRAM,), ("svg",), ("T04",)),
    Rule("I06", "vector", (Origin.DIAGRAM,), ("svg",), optional=True),
    Rule("I07", "vector", (Origin.DIAGRAM,), ("svg",), ("T05",)),
    Rule("I08", "vector", (Origin.DIAGRAM,), ("svg",), ("T07",)),
    Rule("I09", "vector", (Origin.DIAGRAM,), ("svg", "pdf"), ("T05",)),
    _text("T01"),
    _text("T02", optional=True),
    _text("T03"),
    _text("T04", "T03"),
    _text("T05"),
    _text("T06", "T05"),
    _text("T07"),
    _text("T08", "T07"),
    _text("T09", optional=True),
    _text("T10", "T01"),
    _decoration("D01", True),
    _decoration("D02", True),
    _decoration("D03", False),
    _decoration("D04", False),
    _decoration("D05", True),
    _decoration("D06", True),
    _decoration("D07", True, "svg", "png"),
    _decoration("D08", True),
)


@cache
def _load() -> dict[str, Rule]:
    known = registry.entries()
    rows: dict[str, Rule] = {}
    for rule in _ROWS:
        if rule.component_type in rows:
            raise ValueError(f"the production rules name {rule.component_type} twice")
        rows[rule.component_type] = rule
    if set(rows) != set(known):
        missing = sorted(set(known) - set(rows))
        extra = sorted(set(rows) - set(known))
        raise ValueError(
            "the production rules and the registry do not name the same types: "
            f"missing {missing}, unknown {extra}"
        )
    for component_type, rule in rows.items():
        where = f"production rule {component_type}"
        if rule.production not in PRODUCTIONS:
            raise ValueError(f"{where}: {rule.production!r} is no way of making a component")
        if (
            not rule.origins
            or len(set(rule.origins)) != len(rule.origins)
            or not set(rule.origins) <= set(Origin.values)
        ):
            raise ValueError(f"{where}: the origins are none, twice, or no origin of a component")
        if len(set(rule.formats)) != len(rule.formats) or not set(rule.formats) <= set(FORMATS):
            raise ValueError(f"{where}: a format is twice or is not one the catalog knows")
        text = rule.production == "text"
        if text != (rule.origins == (Origin.TEXT,)) or text != (not rule.formats):
            raise ValueError(f"{where}: text is made as text and takes no file, and only text is")
        if len(set(rule.fallbacks)) != len(rule.fallbacks):
            raise ValueError(f"{where}: a fallback is named twice")
        for other in rule.fallbacks:
            if other not in known:
                raise ValueError(f"{where}: the fallback {other} is not a type of the registry")
            if other == component_type:
                raise ValueError(f"{where}: a type does not take its own place")
            if other.startswith("D"):
                raise ValueError(f"{where}: a decoration takes the place of nothing")
            if text and not other.startswith("T"):
                raise ValueError(f"{where}: a text is replaced by text")
    # A frame for every type made of photos, checked with the rows (PR-20).
    _check_frames(rows)
    return rows


def load() -> dict[str, Rule]:
    """The rules, checked; ``ValueError`` names what is wrong. Called when the
    application starts: a release whose rules do not fit the registry does
    not start."""
    return dict(_load())


def rules() -> MappingProxyType:
    """The production rules, read-only; by the id of the type."""
    return MappingProxyType(_load())


def rule(component_type: object) -> Rule | None:
    """The rule of a type, or None when the registry has none."""
    return _load().get(component_type) if isinstance(component_type, str) else None


def allows_origin(component_type: object, origin: object) -> bool:
    """Whether a component of ``component_type`` may come from ``origin``."""
    found = rule(component_type)
    return found is not None and found.allows_origin(origin)


# --- PR-20: the frame a photo type takes ------------------------------------------


# The print resolution the files of a book are made for (spec/04: a 300 ppi
# target), and what it means in pixels: for the page of spec/00 (180 × 240 mm),
# for its content area (152 × 208 mm inside a margin of 14 mm) and for two
# facing pages. A file of a type is never larger than the longest side its
# place can have.
PRINT_PPI = 300
PAGE_MM = (180, 240)
CONTENT_MM = (152, 208)
PAGE_LONG_SIDE = round(PAGE_MM[1] * PRINT_PPI / 25.4)
CONTENT_LONG_SIDE = round(CONTENT_MM[0] * PRINT_PPI / 25.4)
SPREAD_LONG_SIDE = round(2 * PAGE_MM[0] * PRINT_PPI / 25.4)
# The least a place takes in print, across its shorter side: under it the
# slot prints smaller than an inch, and no slot of the templates (PR-23) is
# one. The registry says nothing of a minimum; this is the code's own least,
# like the longest side above is the code's own most.
MIN_PLACE_MM = 25


@dataclass(frozen=True, slots=True)
class Frame:
    """What a file of a photo type may be: its proportion and its size.

    A transcription, like the rows above, of the ``format_geometry`` column of
    the registry: which proportions a file of the type may have (None when a
    file keeps the proportion of the picture itself) and -- which the registry
    leaves to code -- the most pixels its longest side may have.
    """

    component_type: str
    narrowest: float | None
    widest: float | None
    longest_side: int

    @property
    def natural(self) -> bool:
        """The file has the proportion of the picture: none is asked for."""
        return self.narrowest is None

    def takes(self, size) -> bool:
        """Whether a place of ``size`` (width and height in pixels) has a
        proportion the type takes. A place is taken when it is one pixel of its
        height away from the range: widths in pixels are whole numbers."""
        if self.natural:
            return True
        width, height = size
        below = Fraction(self.narrowest) * Fraction(max(1, height - 1), height)
        above = Fraction(self.widest) * Fraction(height + 1, height)
        return below <= Fraction(width, height) <= above


_FRAMES = (
    Frame("V01", None, None, PAGE_LONG_SIDE),
    Frame("V02", None, None, PAGE_LONG_SIDE),
    Frame("V06", 1.5, 4.0, CONTENT_LONG_SIDE),
    Frame("V07", 2.0, 4.0, SPREAD_LONG_SIDE),
    Frame("V10", 1.0, 1.5, PAGE_LONG_SIDE),
    Frame("V12", None, None, PAGE_LONG_SIDE),
)
# The ways of making a component that make a file out of photos.
PHOTO_PRODUCTIONS = ("photo", "cutout", "montage")


def _check_frames(rows: dict[str, Rule]) -> dict[str, Frame]:
    """The frames, checked against the rows; ``ValueError`` names what is
    wrong. Every type made of photos has a frame, and no other type has."""
    frames: dict[str, Frame] = {}
    for frame in _FRAMES:
        if frame.component_type in frames:
            raise ValueError(f"the frames name {frame.component_type} twice")
        where = f"frame {frame.component_type}"
        natural = frame.narrowest is None
        if natural != (frame.widest is None):
            raise ValueError(f"{where}: a frame has both ends of its range, or neither")
        if not natural and not 0 < frame.narrowest <= frame.widest:
            raise ValueError(f"{where}: the range of proportions is not from small to large")
        if type(frame.longest_side) is not int or frame.longest_side < 1:
            raise ValueError(f"{where}: the longest side is a whole number of pixels")
        frames[frame.component_type] = frame
    made = {
        component_type
        for component_type, rule in rows.items()
        if rule.production in PHOTO_PRODUCTIONS
    }
    if set(frames) != made:
        missing = sorted(made - set(frames))
        extra = sorted(set(frames) - made)
        raise ValueError(
            "the frames and the production rules do not name the same photo types: "
            f"missing {missing}, not made of photos {extra}"
        )
    return frames


@cache
def _load_frames() -> dict[str, Frame]:
    return _check_frames(_load())


def frames() -> MappingProxyType:
    """The frames of the photo types, read-only; by the id of the type."""
    return MappingProxyType(_load_frames())


def frame(component_type: object) -> Frame | None:
    """The frame of a photo type, or None when the registry has none."""
    return _load_frames().get(component_type) if isinstance(component_type, str) else None


__all__ = [
    "CONTENT_LONG_SIDE",
    "CONTENT_MM",
    "FORMATS",
    "MIN_PLACE_MM",
    "OPTIONAL",
    "PRODUCTIONS",
    "REQUIRED",
    "VERSION",
    "Capabilities",
    "Frame",
    "Rule",
    "allows_origin",
    "frame",
    "frames",
    "load",
    "rule",
    "rules",
]
