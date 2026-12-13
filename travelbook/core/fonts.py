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

import hashlib
import os

from django.conf import settings
from PIL import ImageFont

# Byte identities of the eight static faces in ADR-0004 and tools/fetch_fonts.py.
PINNED_HASHES = {
    "lato/Lato-Regular.ttf": "d636e4683231f931eda222d588e944d082bfd3bdba02f928bee461c0f185b251",
    "lato/Lato-Bold.ttf": "8a0aace75d33794eece4b28187bfc1df0bbd2888b5d8a56e01788c8d65d16be1",
    "lato/Lato-Italic.ttf": "e399c44efe1387100531d26c7e4800c5d12251b890d6654a3098c7c679cb1786",
    "lato/Lato-BoldItalic.ttf": "62c1b7f0d2e74b45960154c3520efc337b553db0961bfdc950d5618334596cc8",
    "noto/NotoSerif-Regular.ttf": "c8f669ceb2c9c60ccf55198b305e08a997ffca79a38cc7eeb551e643cbe66505",  # noqa: E501
    "noto/NotoSerif-Bold.ttf": "3b2086a869bcded2aeb4416fc281ceec9d6ce3c06756cda19f8f763636204e7d",
    "noto/NotoSerif-Italic.ttf": "0ea81d6b54fc8aa5dff0fd6ebe7cfa431e9e6cf747a8d4aa33581fa0aaccffea",
    "noto/NotoSerif-BoldItalic.ttf": "4fb8737145b4a503d548af4b517afdfc532e44a96ac15378257e825741334eec",  # noqa: E501
}
MAX_FONT_BYTES = 32 * 1024 * 1024


def pinned_bytes(relative: str) -> bytes | None:
    expected = PINNED_HASHES.get(relative)
    if expected is None:
        return None
    try:
        with (settings.TRAVELBOOK_FONT_ROOT / relative).open("rb") as handle:
            data = handle.read(MAX_FONT_BYTES + 1)
    except OSError:
        return None
    if len(data) > MAX_FONT_BYTES or hashlib.sha256(data).hexdigest() != expected:
        return None
    return data


def pinned_face(relative: str, size: int, *, layout_engine=None) -> ImageFont.FreeTypeFont | None:
    """The face of the pinned file ``relative`` under
    ``TRAVELBOOK_FONT_ROOT``, at ``size``; None when the file is not there,
    cannot be read, does not last until the check below, or is not the file
    the face was loaded from. The file is checked before ``ImageFont.truetype``
    is called, and the face afterwards: Pillow's loader searches the system's
    font directories by file name on any failure of the path, and a system
    font of the pinned name is not the pinned font."""
    path = settings.TRAVELBOOK_FONT_ROOT / relative
    if pinned_bytes(relative) is None:
        return None
    try:
        face = ImageFont.truetype(str(path), size, layout_engine=layout_engine)
        if not os.path.samefile(face.path, path) or pinned_bytes(relative) is None:
            # The loader went looking elsewhere and came back with a system
            # font of the pinned name: an absence is told instead.
            return None
    except OSError:
        # There, but unreadable or corrupt -- or gone between the load and the
        # check, under a deploy that replaces the fonts: an honest absence,
        # for the same reason.
        return None
    return face
