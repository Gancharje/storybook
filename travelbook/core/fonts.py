"""The pinned fonts of the deployment, loaded without Pillow's search.

`ImageFont.truetype` searches the system's font directories BY FILE NAME when
the path it is given is missing: under a root without the pinned files it
answers a system font of the same name, and the pinned font is a promise
about what is drawn -- the letters of every language a trip is written in.
The loader here checks the file before Pillow is called, and answers None
when the file is not there or cannot be read: the caller shows an honest
absence instead of another font's letters.
"""

from django.conf import settings
from PIL import ImageFont


def pinned_face(relative: str, size: int, *, layout_engine=None) -> ImageFont.FreeTypeFont | None:
    """The face of the pinned file ``relative`` under
    ``TRAVELBOOK_FONT_ROOT``, at ``size``; None when the file is not there or
    cannot be read. The file is checked before ``ImageFont.truetype`` is
    called: Pillow's loader searches the system's font directories by file
    name when the path is missing, and a system font of the pinned name is
    not the pinned font."""
    path = settings.TRAVELBOOK_FONT_ROOT / relative
    if not path.is_file():
        return None
    try:
        return ImageFont.truetype(str(path), size, layout_engine=layout_engine)
    except OSError:
        # There, but unreadable or corrupt: an honest absence, for the same
        # reason.
        return None
