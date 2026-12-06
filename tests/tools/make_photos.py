"""Synthetic pictures for the tests: drawn here, with Pillow, and never photographed.

Nothing under ``tests/fixtures/photos`` is a photograph or anybody's data. Every
file is a geometric picture this module draws, and the manifest next to them
holds its SHA-256. Run as a script, it writes the directory anew:

    python -m tests.tools.make_photos

A test reads a committed picture with ``fixture``, and draws more of the same
with ``photo`` for as many distinct files as it needs (a trip of 200 photos).
The same module makes the files a photo must be refused for: damaged,
truncated, of another format, or a decompression bomb. Nothing here is loaded
from outside the repository.
"""

from __future__ import annotations

import hashlib
import json
import struct
import zlib
from collections.abc import Iterator
from io import BytesIO
from pathlib import Path

import PIL
from PIL import Image, ImageDraw, PngImagePlugin

ROOT = Path(__file__).resolve().parents[1]
FIXTURES = ROOT / "fixtures" / "photos"
MANIFEST = "manifest.json"

# Marks that a derived copy must have lost: a camera name, a position, a time,
# a comment and an XMP packet, all invented.
CAMERA = "SyntheticCamera"
MODEL = "TB Fixture 1"
TAKEN = "2024:05:06 07:08:09"
LATITUDE, LONGITUDE = 31.2, 121.4
COMMENT = b"SYNTHETIC FIXTURE COMMENT: not a photograph"
XMP = b"<x:xmpmeta xmlns:x='adobe:ns:meta/'>SYNTHETICXMP not a photograph</x:xmpmeta>"
TEXTS = {"Author": "Synthetic drawing", "Description": "SYNTHETIC TEXT not a photograph"}

# The four blocks of ``quadrants``, each a solid colour that survives JPEG, and
# the dark square in the top-left one.
BLOCKS = {
    "top-left": (200, 30, 30),
    "top-right": (30, 160, 60),
    "bottom-left": (30, 60, 200),
    "bottom-right": (220, 200, 30),
}
MARKER = (12, 12, 12)


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _random(seed: int) -> Iterator[int]:
    """Numbers from a seed, the same ones on every machine."""
    state = (seed * 6364136223846793005 + 1442695040888963407) & 0xFFFFFFFFFFFFFFFF
    while True:
        state = (state * 6364136223846793005 + 1442695040888963407) & 0xFFFFFFFFFFFFFFFF
        yield state >> 11


def _colour(die) -> tuple[int, int, int]:
    return tuple(next(die) % 180 + 40 for _ in range(3))


def _mix(top, bottom, part: float) -> tuple[int, int, int]:
    return tuple(round(a + (b - a) * part) for a, b in zip(top, bottom, strict=True))


def scene(seed: int, size=(960, 640)) -> Image.Image:
    """A geometric picture: a gradient and a few shapes, placed by ``seed``."""
    width, height = size
    die = _random(seed)
    image = Image.new("RGB", size)
    draw = ImageDraw.Draw(image)
    top, bottom = _colour(die), _colour(die)
    for y in range(height):
        draw.line([(0, y), (width, y)], fill=_mix(top, bottom, y / max(height - 1, 1)))
    for _ in range(5 + seed % 6):
        x0, y0 = next(die) % width, next(die) % height
        x1 = x0 + next(die) % max(width // 2, 2) + 1
        y1 = y0 + next(die) % max(height // 2, 2) + 1
        shape = [x0, y0, x1, y1]
        if next(die) % 2:
            draw.rectangle(shape, fill=_colour(die))
        else:
            draw.ellipse(shape, fill=_colour(die))
    # The number of the picture as a row of cells along the bottom edge: two
    # pictures of different numbers never share their pixels.
    cell = max(width // 64, 1)
    for bit in range(32):
        if (seed >> bit) & 1:
            x = bit * 2 * cell
            draw.rectangle([x, height - 2 * cell, x + cell - 1, height - 1], fill=(255, 255, 255))
    return image


def quadrants(size=(960, 640), *, marker=True) -> Image.Image:
    """Four solid blocks and, in the top-left one, a dark square: a picture
    whose geometry is known, so that a test can see where its parts went."""
    width, height = size
    image = Image.new("RGB", size)
    draw = ImageDraw.Draw(image)
    half_width, half_height = width // 2, height // 2
    corners = {
        "top-left": (0, 0),
        "top-right": (half_width, 0),
        "bottom-left": (0, half_height),
        "bottom-right": (half_width, half_height),
    }
    for name, (x0, y0) in corners.items():
        draw.rectangle([x0, y0, x0 + half_width - 1, y0 + half_height - 1], fill=BLOCKS[name])
    if marker:
        side = max(min(width, height) // 8, 2)
        draw.rectangle(
            [
                half_width // 2 - side // 2,
                half_height // 2 - side // 2,
                half_width // 2 + side // 2 - 1,
                half_height // 2 + side // 2 - 1,
            ],
            fill=MARKER,
        )
    return image


def _exif(orientation: int | None = None, *, where=False, taken=False) -> bytes:
    """An EXIF block: an orientation, and optionally a camera, a position and
    a time."""
    exif = Image.Exif()
    if orientation is not None:
        exif[0x0112] = orientation
    if where or taken:
        exif[0x010F] = CAMERA
        exif[0x0110] = MODEL
    if taken:
        exif[0x9003] = TAKEN
        exif[0x0132] = TAKEN
    if where:
        gps = exif.get_ifd(0x8825)
        gps[1] = "N"
        gps[2] = LATITUDE
        gps[3] = "E"
        gps[4] = LONGITUDE
    return exif.tobytes()


def encode(image: Image.Image, format: str, **options) -> bytes:
    buffer = BytesIO()
    image.save(buffer, format, **options)
    return buffer.getvalue()


def with_alpha(image: Image.Image) -> Image.Image:
    """The picture on a transparent left side; the alpha rises in the middle."""
    width, height = image.size
    mask = Image.new("L", image.size, 0)
    draw = ImageDraw.Draw(mask)
    for x in range(width):
        part = min(max((x - width // 4) / (width // 2), 0), 1)
        draw.line([(x, 0), (x, height)], fill=round(255 * part))
    paper = Image.new("RGBA", image.size, (0, 0, 0, 0))
    paper.paste(image, (0, 0), mask)
    return paper


def _with_orientation(orientation) -> dict:
    """The save options of an EXIF orientation; none when there is none."""
    return {"exif": _exif(orientation)} if orientation is not None else {}


def jpeg(seed: int, size=(960, 640), *, orientation=None, quality=92) -> bytes:
    return encode(scene(seed, size), "JPEG", quality=quality, **_with_orientation(orientation))


def png(seed: int, size=(960, 640), *, orientation=None) -> bytes:
    return encode(scene(seed, size), "PNG", **_with_orientation(orientation))


def webp(seed: int, size=(960, 640), *, orientation=None, quality=90) -> bytes:
    return encode(scene(seed, size), "WEBP", quality=quality, **_with_orientation(orientation))


def photo(number: int) -> tuple[str, bytes]:
    """A small picture of this number, and the name it is uploaded under. Two
    numbers make two files with different bytes."""
    return f"photo-{number:03d}.jpg", jpeg(number * 7919, (96, 72))


def oriented(format: str, orientation: int, size=(200, 100)) -> bytes:
    """The four blocks with this EXIF orientation, as JPEG, PNG or WebP."""
    return encode(quadrants(size, marker=False), format, exif=_exif(orientation), quality=95)


def fixtures() -> dict[str, bytes]:
    """Every committed picture, drawn again: ``{file name: bytes}``."""
    exif = _exif(1, where=True, taken=True)
    texts = PngImagePlugin.PngInfo()
    for name, value in TEXTS.items():
        texts.add_text(name, value)
    frames = [scene(number, (320, 240)) for number in (12, 13, 14)]
    sixteen = Image.new("I;16", (64, 48))
    sixteen.putdata([(x * 997 + y * 131) % 65536 for y in range(48) for x in range(64)])
    palette = scene(9, (320, 240)).convert("P", palette=Image.Palette.ADAPTIVE)
    return {
        "landscape.jpg": jpeg(1),
        "portrait.png": png(2, (600, 900)),
        "wide.jpg": jpeg(3, (2400, 600)),
        "tiny.png": encode(scene(4, (1, 1)), "PNG"),
        "rotated.jpg": encode(quadrants(), "JPEG", quality=95, exif=_exif(6)),
        "rotated.png": encode(quadrants(), "PNG", exif=_exif(6)),
        "rotated.webp": encode(quadrants(), "WEBP", quality=95, exif=_exif(6)),
        "blocks.png": encode(quadrants(), "PNG"),
        "with_exif.jpg": encode(scene(5), "JPEG", quality=92, exif=exif, comment=COMMENT),
        "with_exif.png": encode(
            scene(6, (320, 240)), "PNG", exif=_exif(1, where=True, taken=True), pnginfo=texts
        ),
        "with_exif.webp": encode(scene(7, (320, 240)), "WEBP", quality=90, exif=exif, xmp=XMP),
        "alpha.webp": encode(with_alpha(scene(8, (320, 240))), "WEBP", quality=90),
        "alpha.png": encode(with_alpha(scene(15, (320, 240))), "PNG"),
        "palette.png": encode(palette, "PNG", transparency=0),
        "gray.png": encode(scene(10, (320, 240)).convert("L"), "PNG"),
        "sixteen_bit.png": encode(sixteen, "PNG"),
        "cmyk.jpg": encode(scene(11, (320, 240)).convert("CMYK"), "JPEG", quality=92),
        "animated.webp": encode(
            frames[0], "WEBP", save_all=True, append_images=frames[1:], duration=100, loop=0
        ),
        "animated.png": encode(
            frames[0], "PNG", save_all=True, append_images=frames[1:], duration=100, loop=0
        ),
        "multi_picture.jpg": encode(
            scene(16, (320, 240)), "MPO", save_all=True, append_images=[scene(17, (40, 30))]
        ),
    }


# --- Files a photo is refused for -------------------------------------------------


def truncated(data: bytes, keep=0.6) -> bytes:
    """The first part of a file: what a broken upload leaves."""
    return data[: int(len(data) * keep)]


def png_chunks(data: bytes) -> Iterator[tuple[bytes, int, int]]:
    """``(kind, where the body starts, how long it is)`` of every chunk."""
    position = 8
    while position + 8 <= len(data):
        length = struct.unpack(">I", data[position : position + 4])[0]
        yield data[position + 4 : position + 8], position + 8, length
        position += 12 + length


def damaged(data: bytes) -> bytes:
    """A PNG with one byte of its last data chunk changed: whole in length,
    wrong inside, so that its checksum no longer matches."""
    bodies = [(start, length) for kind, start, length in png_chunks(data) if kind == b"IDAT"]
    start, length = bodies[-1]
    changed = bytearray(data)
    changed[start + length // 2] ^= 0xFF
    return bytes(changed)


def svg() -> bytes:
    return b"<svg xmlns='http://www.w3.org/2000/svg' width='10' height='10'></svg>"


def gif() -> bytes:
    return b"GIF89a" + struct.pack("<HH", 1, 1) + b"\x80\x00\x00" + b"\x00" * 6 + b"\x3b"


def bmp() -> bytes:
    return b"BM" + b"\x00" * 60


def tiff() -> bytes:
    return b"II*\x00" + b"\x00" * 40


def zip_archive() -> bytes:
    return b"PK\x03\x04" + b"\x00" * 40


def pdf() -> bytes:
    return b"%PDF-1.4 not a photo"


def heic() -> bytes:
    return struct.pack(">I", 24) + b"ftypheic" + b"\x00" * 8


def html() -> bytes:
    return b"<!doctype html><script>alert('not a photo')</script>"


def claimed_signature() -> bytes:
    """The signature of a JPEG and nothing that follows from it."""
    return b"\xff\xd8\xff" + b"not a JPEG at all" * 40


def bomb(width=100000, height=100000) -> bytes:
    """A PNG header for an enormous picture, with almost no data behind it."""

    def chunk(kind: bytes, body: bytes) -> bytes:
        return (
            struct.pack(">I", len(body)) + kind + body + struct.pack(">I", zlib.crc32(kind + body))
        )

    size = struct.pack(">IIBBBBB", width & 0xFFFFFFFF, height & 0xFFFFFFFF, 8, 2, 0, 0, 0)
    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", size)
        + chunk(b"IDAT", zlib.compress(b"\x00"))
        + chunk(b"IEND", b"")
    )


# --- The directory ----------------------------------------------------------------


README = """# Synthetic pictures

Every file here is drawn by `tests/tools/make_photos.py` with Pillow. None is a
photograph, a scan or anybody's data: they are gradients, blocks and shapes.
`manifest.json` holds the SHA-256 of each file, and a test fails when a file
differs from what the script draws.

To draw them again: `python -m tests.tools.make_photos`
"""


def manifest(pictures: dict[str, bytes]) -> dict:
    return {
        "generator": "tests/tools/make_photos.py",
        "pillow": PIL.__version__,
        "files": {name: sha256(data) for name, data in sorted(pictures.items())},
    }


def write(directory: Path = FIXTURES) -> dict[str, str]:
    """Write the pictures, their manifest and their note; ``{name: SHA-256}``."""
    pictures = fixtures()
    directory.mkdir(parents=True, exist_ok=True)
    for name, data in pictures.items():
        (directory / name).write_bytes(data)
    digests = {name: sha256(data) for name, data in sorted(pictures.items())}
    text = json.dumps(manifest(pictures), indent=2, sort_keys=True) + "\n"
    (directory / MANIFEST).write_text(text, encoding="utf-8", newline="\n")
    (directory / "README.md").write_text(README, encoding="utf-8", newline="\n")
    return digests


def fixture(name: str) -> bytes:
    """A committed picture, as committed."""
    return (FIXTURES / name).read_bytes()


if __name__ == "__main__":
    for name, digest in write().items():
        print(digest, name)
