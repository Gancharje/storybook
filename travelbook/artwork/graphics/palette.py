"""A palette that is measured, never felt.

The colors of a palette graphic come out of the pixels of the source assets
the call carries: every image is decoded, squashed to a fixed square, the
squares are stacked and quantized once -- fixed method (median cut), fixed
tile size, no dithering -- and the resulting colors are ordered by how often
they occur, ties broken by the color itself. Nothing is random, nothing is
looked up in a table of "mood" colors: the same bytes give the same palette,
always.

The renderer reads no storage: the caller (the materializer of a later pull
request) hands the bytes of the named assets in. A palette named without its
bytes is refused, and bytes that decode to nothing are refused too.
"""

from __future__ import annotations

from collections.abc import Sequence
from io import BytesIO

from PIL import Image, UnidentifiedImageError

# Each source is squashed to this square before measuring: the palette of a
# photo is its palette, not of this or that corner, and the work is bounded.
_SIDE = 64

Color = tuple[int, int, int]


def measured(sources: Sequence[bytes], count: int) -> tuple[Color, ...]:
    """The ``count`` most frequent colors of the images, measured.

    Fewer come back when the images hold fewer distinct colors than asked
    for: what was measured is drawn, nothing is filled in.
    """
    if count < 1:
        raise ValueError("a palette holds at least one color")
    if not sources:
        raise ValueError("a palette is measured from at least one image")
    tiles: list[Image.Image] = []
    try:
        for data in sources:
            with Image.open(BytesIO(data)) as image:
                tiles.append(image.convert("RGB").resize((_SIDE, _SIDE), Image.Resampling.BILINEAR))
    except (
        OSError,
        UnidentifiedImageError,
        ValueError,
        Image.DecompressionBombError,
    ) as error:
        raise ValueError("the bytes of a source are no image this build can decode") from error
    strip = Image.new("RGB", (_SIDE, _SIDE * len(tiles)))
    for index, tile in enumerate(tiles):
        strip.paste(tile, (0, index * _SIDE))
    quantized = strip.quantize(
        colors=count, method=Image.Quantize.MEDIANCUT, dither=Image.Dither.NONE
    )
    found = quantized.convert("RGB").getcolors(_SIDE * _SIDE * len(tiles)) or []
    found.sort(key=lambda item: (-item[0], item[1]))
    return tuple(color for _count, color in found[:count])


def hex_of(color: Color) -> str:
    """The color as it is written into the drawing: ``#rrggbb``."""
    return "#{:02x}{:02x}{:02x}".format(*color)


__all__ = ["Color", "hex_of", "measured"]
