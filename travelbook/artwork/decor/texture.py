"""The one raster of the package: the paper grain of D07, drawn here.

The grain is arithmetic, not photography: a linear congruential generator
with a fixed seed fills a small grayscale tile, two thresholds pick paper and
its shadows, Pillow writes the PNG -- and the same arithmetic writes the same
bytes every time. The tile is embedded into the SVG as a ``data:`` URI by the
document writer; nothing is fetched and no third-party texture is used.
"""

from __future__ import annotations

import base64
from io import BytesIO

from PIL import Image

# The tile is small on purpose, and it is never stretched over a slot: it
# covers a fixed piece of paper at the print scale the contract names for D07
# (``масштаб печати``, 300 pixels to the inch), and the drawing tiles it. The
# grain therefore keeps its size on paper whatever the slot is.
_SIDE = 96
PPI = 300
TILE_MM = _SIDE * 25.4 / PPI
# LCG constants of a classic textbook generator; the seed is part of the look.
_A, _C, _M, _SEED = 1_103_515_245, 12_345, 2**31, 20_260_107
_DARK = 0.22  # share of pixels that become grain
_PAPER = (247, 244, 238)
_GRAIN = (214, 207, 194)


def grain_png_bytes() -> bytes:
    """The tile as PNG bytes; the same bytes on every call."""
    state = _SEED
    image = Image.new("RGB", (_SIDE, _SIDE), _PAPER)
    pixels = image.load()
    for y in range(_SIDE):
        for x in range(_SIDE):
            state = (_A * state + _C) % _M
            if (state / _M) < _DARK:
                state = (_A * state + _C) % _M
                shade = 0.5 + (state / _M) * 0.5
                pixels[x, y] = (
                    round(_GRAIN[0] * shade + _PAPER[0] * (1 - shade)),
                    round(_GRAIN[1] * shade + _PAPER[1] * (1 - shade)),
                    round(_GRAIN[2] * shade + _PAPER[2] * (1 - shade)),
                )
    buffer = BytesIO()
    image.save(buffer, format="PNG")
    return buffer.getvalue()


def grain_data_uri() -> str:
    """The tile as a ``data:`` URI for the document writer."""
    encoded = base64.b64encode(grain_png_bytes()).decode("ascii")
    return f"data:image/png;base64,{encoded}"


__all__ = ["PPI", "TILE_MM", "grain_data_uri", "grain_png_bytes"]
