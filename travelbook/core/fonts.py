"""The pinned fonts of the deployment, loaded without Pillow's search.

`ImageFont.truetype` searches the system's font directories BY FILE NAME when
the path it is given is missing, and its search runs on any `OSError` of a
path: under a root without the pinned files it answers a system font of the
same name, and a file that is there but unreadable can be answered by one
too. The pinned font is a promise about what is drawn -- the letters of every
language a trip is written in. The loader here checks the file before Pillow
is called, checks the face it got against the file it was asked for, and
answers None otherwise: the caller shows an honest absence instead of
another font's letters.
"""

import os

from django.conf import settings
from PIL import ImageFont


def pinned_face(relative: str, size: int, *, layout_engine=None) -> ImageFont.FreeTypeFont | None:
    """The face of the pinned file ``relative`` under
    ``TRAVELBOOK_FONT_ROOT``, at ``size``; None when the file is not there,
    cannot be read, does not last until the check below, or is not the file
    the face was loaded from. The file is checked before ``ImageFont.truetype``
    is called, and the face afterwards: Pillow's loader searches the system's
    font directories by file name on any failure of the path, and a system
    font of the pinned name is not the pinned font."""
    path = settings.TRAVELBOOK_FONT_ROOT / relative
    if not path.is_file():
        return None
    try:
        face = ImageFont.truetype(str(path), size, layout_engine=layout_engine)
        if not os.path.samefile(face.path, path):
            # The loader went looking elsewhere and came back with a system
            # font of the pinned name: an absence is told instead.
            return None
    except OSError:
        # There, but unreadable or corrupt -- or gone between the load and the
        # check, under a deploy that replaces the fonts: an honest absence,
        # for the same reason.
        return None
    return face
