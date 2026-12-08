"""The real advance width of a string, measured as the PDF draws it.

The style draws Lato (regular and bold; ADR-0004), and the PDF is drawn
with ReportLab (spec/04), so the width a label occupies is ReportLab's own
string width of the string in the pinned Lato files, scaled by the font
size and carried with a safety margin of 2 %. The two faces are registered
once per process through ``reportlab.pdfbase.pdfmetrics`` from the font
root of ``tools/fetch_fonts.py``: ``TRAVELBOOK_FONT_ROOT`` through the
Django settings, else ``.fonts`` in the repository.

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

# The registered face names of the pinned files of ADR-0004 (below the font
# root, per weight): ``lato/<name>.ttf``.
_FILES = {"regular": "Lato-Regular", "bold": "Lato-Bold"}

# ``{weight: the registered ReportLab face name or None}``, set once per
# process. ``None`` means the files are missing and the caller falls back
# to the per-character bound.
_FONTS: dict[str, str | None] = {}


def _root():
    """The font root of ``tools/fetch_fonts.py``, through the settings."""
    from django.conf import settings

    return Path(settings.TRAVELBOOK_FONT_ROOT)


def _face(weight: str) -> str | None:
    """The registered ReportLab face of the weight, or ``None`` when the
    pinned file is absent. A file that cannot be read raises."""
    name = _FILES[weight]
    path = _root() / "lato" / f"{name}.ttf"
    if not path.exists():
        return None
    try:
        from reportlab.pdfbase import pdfmetrics
        from reportlab.pdfbase.ttfonts import TTFont as ReportLabTTF

        face = ReportLabTTF(name, str(path))
        pdfmetrics.registerFont(face)
    except Refusal:
        raise
    except Exception as error:
        raise Refusal(
            "unreadable_source",
            f"the pinned font file {name}.ttf cannot be read by this build",
        ) from error
    return name


def _registered(weight: str) -> str | None:
    if weight not in _FONTS:
        _FONTS[weight] = _face(weight)
    return _FONTS[weight]


def string_width(text: str, size: float, *, bold: bool = False) -> float | None:
    """The advance width of ``text`` at ``size`` millimetres in the pinned
    Lato, with the safety margin; ``None`` when the font files are absent.
    A character the face does not carry is a refusal, never a silent
    bound of the whole string."""
    weight = "bold" if bold else "regular"
    face_name = _registered(weight)
    if face_name is None:
        return None
    from reportlab.pdfbase import pdfmetrics

    face = pdfmetrics.getFont(face_name)
    for char in text:
        if ord(char) not in face.face.charToGlyph:
            raise Refusal(
                "payload",
                f"the pinned Lato carries no glyph for {char!r} "
                f"(U+{ord(char):04X}); the text is not drawn",
            )
    return pdfmetrics.stringWidth(text, face_name, size) * _SAFETY


def text_width(text: str, size: float, *, bold: bool = False) -> float:
    """The width the package assumes for ``text``: the measured advance when
    the pinned font is available, the per-character bound ``LETTER_MAX``
    otherwise."""
    measured = string_width(text, size, bold=bold)
    if measured is not None:
        return measured
    return len(text) * LETTER_MAX * size


__all__ = ["string_width", "text_width"]
