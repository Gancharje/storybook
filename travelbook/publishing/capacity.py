"""What a text slot holds: measured with the pinned fonts, in millimetres.

Whether a text fits a slot is not guessed: the width of every word is measured
through Pillow's ``ImageFont`` against the pinned font files of the repository
(ADR-0004; ``tools/fetch_fonts.py``), and the lines a slot holds follow from
its own rect and its style's leading. One point is 25.4/72 mm. Every
measurement runs at one fixed scale (``SCALE`` pixels per point) and is
divided back down, so the numbers depend on nothing but the bytes of the font
and the numbers asked for: the same inputs give the same numbers, on this
machine and in CI.

A font file that is missing or cannot be read is an error (``FontMissing``),
never a fallback to a default font: a book measured in a substitute face would
break its lines somewhere else, silently.

The interface, in millimetres throughout:

* ``capacity(spec, script)`` -- a ``Capacity``: how many lines the slot
  holds, and an estimate of the characters that is. The estimate is
  arithmetic, one average advance per script (``ADVANCES``), so it needs no
  font file; what actually fits is what ``fits`` measures;
* ``fits(spec, text)`` -- ``(True, None)`` or ``(False, reason)``, the reason
  one of ``word_too_wide`` (a single word cannot sit on any line) or
  ``too_many_lines`` (the wrapped text needs more lines than the slot holds);
* ``wrap(spec, text)`` -- the lines the greedy wrapper makes, for tests and
  for the renderer's first guess.

``alignment`` is carried (left, center, right, justify) and kept out of the
numbers: the width budget of a line is the slot's width under every one of
them. Paragraphs are measured as they will print: a newline starts a new
line and a blank line stays a line, so an ``l5_write`` text of paragraphs
costs what it costs. Other whitespace runs as one space.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

from PIL import ImageFont

MM_PER_PT = 25.4 / 72
# Measurements are taken at this many pixels per point and divided back down.
SCALE = 16
ALIGNMENTS = ("left", "center", "right", "justify")
# The average advance of one character of running prose, in millimetres per
# point of type size, by script. Both numbers come from the suite's own
# boundary: the pinned test slot (eight lines of 60 mm at 10 pt Lato with a
# 14 pt leading) holds 279 characters of the measured calibration sentence
# and forty words -- 239 characters with their separating spaces -- of a
# five-letter Cyrillic word, while the forty-first word does not fit. 480 mm
# of line over those characters, divided by the 10 pt of the size, is the
# advance. The numbers are an estimate for planning prose, not a
# measurement: they were taken from one face at one size, they scale with
# the size of the type and not with the face, and ``fits`` with the real
# fonts decides what prints (the renderer of PR-28 replaces the estimate
# with its own measurement).
LATIN_ADVANCE_MM_PER_PT = 480.0 / 279 / 10.0
CYRILLIC_ADVANCE_MM_PER_PT = 480.0 / 239 / 10.0
ADVANCES = {"latin": LATIN_ADVANCE_MM_PER_PT, "cyrillic": CYRILLIC_ADVANCE_MM_PER_PT}


class FontMissing(Exception):
    """A pinned font file is missing or cannot be read; there is no fallback."""

    def __init__(self, relative: str, root: Path, why: str = "is missing"):
        self.relative = relative
        self.root = root
        self.why = why
        super().__init__(
            f"the pinned font file {relative!r} {why} under {root} "
            "(set TRAVELBOOK_FONT_ROOT or run tools/fetch_fonts.py)"
        )


@dataclass(frozen=True, slots=True)
class TextSpec:
    """One text slot as the measurer sees it: rect, font, size, leading."""

    width_mm: float
    height_mm: float
    font_file: str
    size_pt: float
    leading_pt: float
    alignment: str = "left"

    def __post_init__(self) -> None:
        if not self.width_mm > 0 or not self.height_mm > 0:
            raise ValueError("a text slot has a positive width and height in millimetres")
        if not self.size_pt > 0 or not self.leading_pt > 0:
            raise ValueError("a text is set in a positive size and leading")
        if self.alignment not in ALIGNMENTS:
            raise ValueError(f"{self.alignment!r} is no alignment: one of {ALIGNMENTS}")


@dataclass(frozen=True, slots=True)
class Capacity:
    """What a slot holds: lines, an estimated character count, the widest line.

    ``characters`` is an estimate for prose at the script's average advance,
    never a measurement of a given text; ``fits`` decides what fits.
    """

    lines: int
    characters: int
    longest_line_mm: float


def font_root() -> Path:
    """The root of the pinned fonts: the setting ``TRAVELBOOK_FONT_ROOT``
    (the environment reaches it through the settings), else ``.fonts`` in
    the repository when Django is not configured."""
    try:
        from django.conf import settings
        from django.core.exceptions import ImproperlyConfigured

        return Path(settings.TRAVELBOOK_FONT_ROOT)
    except (ImportError, ImproperlyConfigured, AttributeError):
        env = os.environ.get("TRAVELBOOK_FONT_ROOT")
        if env:
            return Path(env)
        return Path(__file__).resolve().parents[2] / ".fonts"


@lru_cache(maxsize=64)
def _font(font_file: str, size_px: int, root: str) -> ImageFont.FreeTypeFont:
    path = Path(root) / font_file
    if not path.is_file():
        raise FontMissing(font_file, Path(root))
    # BASIC, explicitly: the numbers must not depend on whether the wheel
    # ships the Raqm shaper. A file that is there but not a font is the same
    # refusal as one that is not there: a substitute face is never read.
    try:
        return ImageFont.truetype(str(path), size=size_px, layout_engine=ImageFont.Layout.BASIC)
    except (OSError, ValueError) as error:
        raise FontMissing(font_file, Path(root), "cannot be read") from error


def _width_mm(text: str, font_file: str, size_pt: float, root: str) -> float:
    font = _font(font_file, round(size_pt * SCALE), root)
    return font.getlength(text) / SCALE * MM_PER_PT


def _wrap_at(spec: TextSpec, text: str, root: str) -> tuple[str, ...]:
    lines: list[str] = []
    for paragraph in text.split("\n"):
        if not paragraph.strip():
            lines.append("")
            continue
        current = ""
        for word in paragraph.split():
            candidate = word if not current else f"{current} {word}"
            if _width_mm(candidate, spec.font_file, spec.size_pt, root) <= spec.width_mm + 1e-9:
                current = candidate
                continue
            if current:
                lines.append(current)
            current = word
        if current:
            lines.append(current)
    return tuple(lines)


def wrap(spec: TextSpec, text: str) -> tuple[str, ...]:
    """The lines the greedy wrapper makes: whole words, filled in order, per
    paragraph. A newline starts a new line and a blank line stays a line, so
    a text of paragraphs costs what it will cost in print. A word wider than
    any line is emitted alone: ``fits`` is the gate, this is the layout."""
    return _wrap_at(spec, text, str(font_root()))


def capacity(spec: TextSpec, *, script: str) -> Capacity:
    """How many lines the slot holds, and what that is in characters.

    The characters are an estimate that takes the language into account:
    the slot's lines at the average advance of the script (``ADVANCES``),
    not a measurement of a given text. A Cyrillic text planned against it
    does not overflow the slot; what actually fits is what ``fits``
    measures with the real fonts, and the renderer replaces this estimate
    with its own measurement."""
    advance = ADVANCES.get(script)
    if advance is None:
        raise ValueError(f"{script!r} is no script: one of {sorted(ADVANCES)}")
    line_mm = spec.leading_pt * MM_PER_PT
    lines = int((spec.height_mm + 1e-9) // line_mm)
    per_character_mm = advance * spec.size_pt
    characters = int(lines * spec.width_mm / per_character_mm + 1e-9) if lines else 0
    return Capacity(lines=lines, characters=characters, longest_line_mm=spec.width_mm)


def fits(spec: TextSpec, text: str) -> tuple[bool, str | None]:
    """``(True, None)`` when the text sits in the slot, else ``(False,
    reason)``. An empty or blank text fits and is measured nowhere."""
    if not text.strip():
        return True, None
    root = str(font_root())
    lines = _wrap_at(spec, text, root)
    widest = max(_width_mm(line, spec.font_file, spec.size_pt, root) for line in lines)
    if widest > spec.width_mm + 1e-9:
        return False, "word_too_wide"
    line_mm = spec.leading_pt * MM_PER_PT
    if len(lines) > int((spec.height_mm + 1e-9) // line_mm):
        return False, "too_many_lines"
    return True, None


__all__ = [
    "ADVANCES",
    "ALIGNMENTS",
    "CYRILLIC_ADVANCE_MM_PER_PT",
    "LATIN_ADVANCE_MM_PER_PT",
    "MM_PER_PT",
    "SCALE",
    "Capacity",
    "FontMissing",
    "TextSpec",
    "capacity",
    "fits",
    "font_root",
    "wrap",
]
