"""The system checks of the artwork: the pinned fonts of the measure.

The renderers measure their text in the pinned fonts of ADR-0004, and a
production image without them would draw every label by the per-character
fallback bound. Under the production settings the check errors when the
measure cannot be had for either weight, so ``manage.py check`` in the
docker job (which carries the fonts) proves that the image measures with
the real faces.
"""

from django.conf import settings
from django.core.checks import Error, register


def font_measure(app_configs, **kwargs):
    """Errors under the production settings when the pinned fonts are
    missing or unreadable, for either weight."""
    if getattr(settings, "SETTINGS_PROFILE", "") != "production":
        return []
    from travelbook.artwork.graphics import measure

    measure._FONTS.clear()
    try:
        measured = all(
            measure.string_width("a", 10.0, bold=bold) is not None for bold in (False, True)
        )
    except measure.Refusal:
        measured = False
    finally:
        measure._FONTS.clear()
    if measured:
        return []
    return [
        Error(
            "the pinned fonts are missing or unreadable: the renderers would "
            "measure text by the per-character fallback bound "
            "(TRAVELBOOK_FONT_ROOT)",
            id="artwork.E001",
        )
    ]


register(font_measure)
