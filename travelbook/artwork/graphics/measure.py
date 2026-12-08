"""The real advance width of a string, measured in the pinned fonts.

The style draws Lato (regular and bold; ADR-0004), so the width a label
will actually occupy is the sum of the advances of its characters in the
pinned Lato files, scaled by the font size and carried with a safety
margin of 2 %. The tables are read through fonttools -- a pinned
dependency -- from the font root of ``tools/fetch_fonts.py``: the
environment variable ``TRAVELBOOK_FONT_ROOT``, else ``.fonts`` in the
repository.

When the font files are not there (or fonttools is not installed), the
measure answers ``None`` and the caller falls back to the per-character
bound ``LETTER_MAX`` of ``base`` -- an average, which under-measures wide
letters; the fallback is the safe direction only together with the fit
checks that refuse what does not fit.
"""

from __future__ import annotations

import os
from pathlib import Path

from travelbook.artwork.graphics.base import LETTER_MAX

# The measured advance carries this much safety margin.
_SAFETY = 1.02

# The pinned files of ADR-0004, below the font root, per weight.
_FILES = {
    False: ("lato", "Lato-Regular.ttf"),
    True: ("lato", "Lato-Bold.ttf"),
}

# ``{weight: (units per em, cmap, hmtx) or None}``, loaded once. ``None``
# means the files or fonttools are missing and the caller falls back.
_FONTS: dict[bool, tuple[float, dict[int, str], object] | None] = {}


def _font(bold: bool) -> tuple[float, dict[int, str], object] | None:
    weight = "bold" if bold else "regular"
    if weight not in _FONTS:
        _FONTS[weight] = _load(*_FILES[bold])
    return _FONTS[weight]


def _load(directory: str, name: str) -> tuple[float, dict[int, str], object] | None:
    default = Path(__file__).resolve().parents[3] / ".fonts"
    root = Path(os.environ.get("TRAVELBOOK_FONT_ROOT") or default)
    path = root / directory / name
    if not path.exists():
        return None
    try:
        from fontTools.ttLib import TTFont
    except ImportError:  # fonttools is a development pin: the fallback bound
        return None
    font = TTFont(str(path), fontNumber=0, lazy=True)
    return (font["head"].unitsPerEm, font.getBestCmap(), font["hmtx"])


def string_width(text: str, size: float, *, bold: bool = False) -> float | None:
    """The advance width of ``text`` at ``size`` millimetres in the pinned
    Lato, with the safety margin; ``None`` without the font files, or when
    the text holds a character the font does not carry."""
    font = _font(bold)
    if font is None:
        return None
    upm, cmap, hmtx = font
    total = 0
    for char in text:
        glyph = cmap.get(ord(char))
        if glyph is None:
            return None
        total += hmtx[glyph][0]
    return total / upm * size * _SAFETY


def text_width(text: str, size: float, *, bold: bool = False) -> float:
    """The width the package assumes for ``text``: the measured advance when
    the pinned font is available, the per-character bound ``LETTER_MAX``
    otherwise."""
    measured = string_width(text, size, bold=bold)
    if measured is not None:
        return measured
    return len(text) * LETTER_MAX * size


__all__ = ["string_width", "text_width"]
