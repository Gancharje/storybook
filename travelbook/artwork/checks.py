"""The system checks of the artwork: the pinned fonts of the measure.

The renderers measure their text in the pinned fonts of ADR-0004, and a
production image without them would draw every label by the per-character
fallback bound. Under the production settings the check errors when the
measure cannot be had, so ``manage.py check`` in the docker job (which
carries the fonts) proves that the image measures with the real faces.
"""

from django.conf import settings
from django.core.checks import Error, register


def font_measure(app_configs, **kwargs):
    """Errors under the production settings when the pinned fonts are
    missing or unreadable."""
    if not settings.SETTINGS_MODULE.endswith(".production"):
        return []
    from travelbook.artwork.graphics import measure

    try:
        measured = measure.string_width("a", 10.0) is not None
    except measure.Refusal:
        measured = False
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
