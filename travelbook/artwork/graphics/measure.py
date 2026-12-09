"""The real advance width of a string, measured as the PDF draws it.

The style draws Lato (regular and bold; ADR-0004), and the PDF is drawn
with ReportLab (spec/04), so the width a label occupies is the advance
width of the string in the pinned Lato files, read through ReportLab's
own ``TTFont`` objects and scaled by the font size, carried with a
safety margin of 2 %. The two faces are built once per process from the
font root of ``tools/fetch_fonts.py``: ``TRAVELBOOK_FONT_ROOT`` through
the Django settings, else ``.fonts`` in the repository.

The measure holds its OWN font objects and never touches ReportLab's
process-wide registry: whatever else registered (or will register) the
names ``Lato-Regular`` or ``Lato-Bold``, the measure reads the pinned
files of ADR-0004.

ReportLab measures and draws without kerning by default, so what is
measured is what is drawn by construction; if PR-28 ever draws with
kerning, it must measure with the same pairs.

When the font files are not there, the measure answers ``None`` and the
caller falls back to the per-character bound ``LETTER_MAX`` of ``base`` --
an average that under-measures wide letters; the fit checks refuse what
does not fit, so the fallback stays on the safe side. A character the face
does not carry, and a font file that cannot be read, are typed refusals,
never a silent bound.
"""

from __future__ import annotations

from pathlib import Path

from travelbook.artwork.graphics.base import LETTER_MAX, Refusal

# The measured advance carries this much safety margin.
_SAFETY = 1.02

# The pinned files of ADR-0004 (below the font root's ``lato/``), per
# weight: the face name is the file's stem.
_FILES = {"regular": "Lato-Regular", "bold": "Lato-Bold"}

# ``{weight: the measure's own ReportLab TTFont object or None}``, built
# once per process. ``None`` means the files are missing and the caller
# falls back to the per-character bound.
_FONTS: dict[str, object | None] = {}


def _root():
    """The font root of ``tools/fetch_fonts.py``, through the settings,
    made absolute: a drive-relative value in the environment (``C:fonts``)
    resolves against the drive's working directory, and ReportLab receives
    an absolute path either way."""
    from django.conf import settings

    return Path(settings.TRAVELBOOK_FONT_ROOT).resolve()


def _face(weight: str):
    """The measure's own ReportLab ``TTFont`` of the weight, built from the
    pinned file (an absolute path: ReportLab's system-font search for a
    relative, missing name is never entered); ``None`` when the file is
    absent. A file that cannot be read raises."""
    from reportlab.pdfbase.ttfonts import TTFont

    path = _root() / "lato" / f"{_FILES[weight]}.ttf"
    if not path.exists():
        return None
    try:
        return TTFont(_FILES[weight], str(path))
    except Refusal:
        raise
    except Exception as error:
        raise Refusal(
            "unreadable_source",
            f"the pinned font file {path.name} cannot be read by this build",
        ) from error


def _face_of(weight: str):
    if weight not in _FONTS:
        _FONTS[weight] = _face(weight)
    return _FONTS[weight]


def string_width(text: str, size: float, *, bold: bool = False) -> float | None:
    """The advance width of ``text`` at ``size`` millimetres in the pinned
    Lato, with the safety margin; ``None`` when the font files are absent.
    A character the face does not carry is a refusal, never a silent
    bound of the whole string."""
    face = _face_of("bold" if bold else "regular")
    if face is None:
        return None
    for char in text:
        if ord(char) not in face.face.charToGlyph:
            raise Refusal(
                "payload",
                f"the pinned Lato carries no glyph for {char!r} "
                f"(U+{ord(char):04X}); the text is not drawn",
            )
    return face.stringWidth(text, size) * _SAFETY


def text_width(text: str, size: float, *, bold: bool = False) -> float:
    """The width the package assumes for ``text``: the measured advance when
    the pinned font is available, the per-character bound ``LETTER_MAX``
    otherwise."""
    measured = string_width(text, size, bold=bold)
    if measured is not None:
        return measured
    return len(text) * LETTER_MAX * size


__all__ = ["string_width", "text_width"]
