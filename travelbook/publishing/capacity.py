"""What a text slot holds: measured with the pinned fonts, in millimetres.

Whether a text fits a slot is not estimated here and not guessed: the width of
every word is measured through Pillow's ``ImageFont`` against the pinned font
files of the repository (ADR-0004; ``tools/fetch_fonts.py``), and the lines a
slot holds follow from its own rect and its style's leading. One point is
25.4/72 mm. Every measurement runs at one fixed scale (``SCALE`` pixels per
point) and is divided back down, so the numbers depend on nothing but the
bytes of the font and the numbers asked for: the same inputs give the same
numbers, on this machine and in CI.

A font file that is missing is an error (``FontMissing``), never a fallback to
a default font: a book measured in a substitute face would break its lines
somewhere else, silently.

The interface, in millimetres throughout:

* ``capacity(spec)`` -- a ``Capacity``: how many lines the slot holds, how
  many characters that is at a measured average advance, and the widest line
  that fits;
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
# A fixed mixed Cyrillic/Latin/digit sentence: the average advance of its
# characters turns a line's width into a character count, deterministically.
CALIBRATION = (
    "Съешь же ещё этих мягких французских булок, да выпей чаю -- "
    "the quick brown fox jumps over the lazy dog 0123456789"
)


class FontMissing(Exception):
    """A pinned font file is not at the font root; there is no fallback."""

    def __init__(self, relative: str, root: Path):
        self.relative = relative
        self.root = root
        super().__init__(
            f"the pinned font file {relative!r} is missing under {root} "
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
    """What a slot holds: lines, characters at a measured average, the widest line."""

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
    # ships the Raqm shaper.
    return ImageFont.truetype(str(path), size=size_px, layout_engine=ImageFont.Layout.BASIC)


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


def capacity(spec: TextSpec) -> Capacity:
    """How many lines the slot holds and what that is in characters, measured."""
    root = str(font_root())
    line_mm = spec.leading_pt * MM_PER_PT
    lines = int((spec.height_mm + 1e-9) // line_mm)
    average_mm = _width_mm(CALIBRATION, spec.font_file, spec.size_pt, root) / len(CALIBRATION)
    characters = int(lines * spec.width_mm // average_mm) if lines else 0
    return Capacity(lines=lines, characters=characters, longest_line_mm=spec.width_mm)


def fits(spec: TextSpec, text: str) -> tuple[bool, str | None]:
    """``(True, None)`` when the text sits in the slot, else ``(False, reason)``."""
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
    "ALIGNMENTS",
    "CALIBRATION",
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
