"""A photo as bytes (``trips.images``): what is accepted, what is refused for,
and what is made from what is accepted. Nothing here opens the database or the
storage: every picture is drawn by ``tests/tools/make_photos.py``.
"""

import io
import json
import struct
import warnings
import zlib

import PIL
import pytest
from PIL import Image, ImageChops, ImageFile, ImageOps, ImageSequence, ImageStat

from tests.tools import make_photos as m
from travelbook.trips import images

MAX_PIXELS = 50_000_000
# The names of the files of the storage: a JPEG original is ``jpg``.
SUFFIX = {"jpeg": "jpg", "png": "png", "webp": "webp"}
# What the files carry and a copy must have lost.
MARKS = (m.CAMERA, m.MODEL, m.TAKEN, m.COMMENT.decode(), m.XMP.decode(), *m.TEXTS.values())


def drawn(data: bytes, max_pixels=MAX_PIXELS) -> images.Photo:
    return images.normalize(data, max_pixels=max_pixels)


def opened(data: bytes) -> Image.Image:
    with Image.open(io.BytesIO(data)) as picture:
        picture.load()
        return picture


def block(picture: Image.Image, x0: float, y0: float, x1: float, y1: float) -> tuple[int, ...]:
    """The average colour of a part of a picture, given in fractions of its size."""
    width, height = picture.size
    box = picture.crop(
        (round(x0 * width), round(y0 * height), round(x1 * width), round(y1 * height))
    )
    return box.convert("RGB").resize((1, 1), Image.Resampling.BOX).getpixel((0, 0))


def near(colour, expected, tolerance=30) -> bool:
    return all(abs(a - b) <= tolerance for a, b in zip(colour, expected, strict=True))


def dark(picture: Image.Image, x: float, y: float) -> bool:
    """Whether the pixel at a fractional position of the picture is dark."""
    width, height = picture.size
    pixel = picture.convert("RGB").getpixel(
        (min(int(x * width), width - 1), min(int(y * height), height - 1))
    )
    return max(pixel) < 70


def carried(data: bytes) -> list[str]:
    return [mark for mark in MARKS if mark.encode() in data]


# --- The committed pictures --------------------------------------------------------

# What a lossy file may differ, per channel on average, from the drawing it
# was made of on another platform.
LOSSY = {"JPEG": 3.0, "WEBP": 3.0}


def shown(data: bytes) -> list[tuple[str, tuple[int, int], str, Image.Image]]:
    """Format, size, mode and the pixels of every frame of a picture file."""
    with Image.open(io.BytesIO(data)) as picture:
        frames = []
        for frame in ImageSequence.Iterator(picture):
            frame.load()
            frames.append((picture.format, frame.size, frame.mode, frame.copy()))
        return frames


def shows_the_same(committed: bytes, drawn: bytes) -> bool:
    """Whether two files show one picture: the same format, frames and mode;
    the same pixels for a lossless file, nearly the same for a lossy one.

    A PNG is not the same bytes on every platform (its compression differs),
    so what the committed file shows is what is compared with the drawing.
    """
    left, right = shown(committed), shown(drawn)
    if len(left) != len(right):
        return False
    for (form, size, mode, first), (other, other_size, other_mode, second) in zip(
        left, right, strict=True
    ):
        if (form, size, mode) != (other, other_size, other_mode):
            return False
        if form not in LOSSY:
            if first.tobytes() != second.tobytes():
                return False
        elif (
            max(
                ImageStat.Stat(
                    ImageChops.difference(first.convert("RGB"), second.convert("RGB"))
                ).mean
            )
            > LOSSY[form]
        ):
            return False
    return True


def test_the_committed_pictures_are_what_the_script_draws():
    """Nothing under the directory is a photograph: every file is the picture
    the script draws, and the manifest names the bytes that are committed."""
    manifest = json.loads((m.FIXTURES / m.MANIFEST).read_text(encoding="utf-8"))
    pictures = m.fixtures()
    assert manifest["generator"] == "tests/tools/make_photos.py"
    assert manifest["pillow"] == PIL.__version__
    kept = sorted(
        path.name
        for path in m.FIXTURES.iterdir()
        if path.is_file() and path.name not in (m.MANIFEST, "README.md")
    )
    assert kept == sorted(pictures)
    assert manifest["files"] == {name: m.sha256(m.fixture(name)) for name in pictures}
    for name, data in pictures.items():
        committed = m.fixture(name)
        assert committed == data or shows_the_same(committed, data), name


def test_two_numbers_make_two_different_files():
    digests = {m.sha256(m.photo(number)[1]) for number in range(1, 201)}
    assert len(digests) == 200


PICTURES = {
    "landscape.jpg": ("jpeg", 960, 640),
    "portrait.png": ("png", 600, 900),
    "wide.jpg": ("jpeg", 2400, 600),
    "tiny.png": ("png", 1, 1),
    "rotated.jpg": ("jpeg", 640, 960),
    "rotated.png": ("png", 640, 960),
    "rotated.webp": ("webp", 640, 960),
    "blocks.png": ("png", 960, 640),
    "with_exif.jpg": ("jpeg", 960, 640),
    "with_exif.png": ("png", 320, 240),
    "with_exif.webp": ("webp", 320, 240),
    "alpha.webp": ("webp", 320, 240),
    "alpha.png": ("png", 320, 240),
    "palette.png": ("png", 320, 240),
    "gray.png": ("png", 320, 240),
    "sixteen_bit.png": ("png", 64, 48),
    "cmyk.jpg": ("jpeg", 320, 240),
    "animated.webp": ("webp", 320, 240),
    "animated.png": ("png", 320, 240),
    "multi_picture.jpg": ("jpeg", 320, 240),
}


@pytest.mark.parametrize(("name", "as_photo"), sorted(PICTURES.items()))
def test_every_committed_picture_is_a_photo_of_its_format(name, as_photo):
    picture = m.fixtures()
    assert set(picture) == set(PICTURES)  # every committed picture is named above
    photo = drawn(picture[name])
    assert (photo.format, photo.width, photo.height) == as_photo
    # Both derived copies are plain JPEG files of the photo as taken.
    for data in (photo.proxy, photo.thumbnail):
        with Image.open(io.BytesIO(data)) as copy:
            assert (copy.format, copy.mode) == ("JPEG", "RGB")
            assert max(copy.size) <= max(photo.width, photo.height)


# --- What the first bytes say -------------------------------------------------------


@pytest.mark.parametrize(
    ("data", "kind"),
    [
        (b"\xff\xd8\xff\xe0" + b"\x00" * 10, "jpeg"),
        (b"\xff\xd8\xff\xdb" + b"\x00" * 10, "jpeg"),
        (b"\x89PNG\r\n\x1a\n" + b"\x00" * 10, "png"),
        (b"RIFF\x24\x00\x00\x00WEBPVP8 " + b"\x00" * 8, "webp"),
        (b"RIFF\x24\x00\x00\x00WAVEfmt " + b"\x00" * 8, None),
        (b"RIFF", None),
        (b"", None),
        (b"\x00" * 64, None),
    ],
)
def test_the_first_bytes_say_what_a_file_is(data, kind):
    assert images.sniff(data) == kind


NOT_PHOTOS = {
    "svg": m.svg(),
    "gif": m.gif(),
    "bmp": m.bmp(),
    "tiff": m.tiff(),
    "zip": m.zip_archive(),
    "pdf": m.pdf(),
    "heic": m.heic(),
    "html": m.html(),
    "empty": b"",
    "zeros": b"\x00" * 1024,
    "riff of another kind": b"RIFF\x00\x00\x00\x00WAVE",
}


@pytest.mark.parametrize("data", list(NOT_PHOTOS.values()), ids=list(NOT_PHOTOS))
def test_what_is_not_a_jpeg_a_png_or_a_webp_is_not_a_photo(data):
    with pytest.raises(images.Refused) as caught:
        drawn(data)
    assert (caught.value.code, caught.value.message) == (
        "not_a_photo",
        images.EMPTY if not data else images.NOT_A_PHOTO,
    )


DAMAGED = {
    "truncated jpeg": m.truncated(m.fixtures()["landscape.jpg"]),
    "jpeg missing its end": m.truncated(m.fixtures()["landscape.jpg"], 0.99),
    "truncated png": m.truncated(m.fixtures()["blocks.png"]),
    "png with a wrong checksum": m.damaged(m.fixtures()["blocks.png"]),
    "truncated webp": m.truncated(m.fixtures()["alpha.webp"]),
    "signature without a picture": m.claimed_signature(),
    "three bytes": b"\xff\xd8\xff",
    "png signature alone": b"\x89PNG\r\n\x1a\n",
}


@pytest.mark.parametrize("data", list(DAMAGED.values()), ids=list(DAMAGED))
def test_a_file_that_is_damaged_is_refused_as_damaged(data):
    with pytest.raises(images.Refused) as caught:
        drawn(data)
    assert (caught.value.code, caught.value.message) == ("corrupt", images.CORRUPT)


def test_a_png_whose_checksum_is_wrong_is_whole_in_length():
    """The damaged file differs from the picture by one byte: it is not caught
    by its length."""
    whole, broken = m.fixtures()["blocks.png"], m.damaged(m.fixtures()["blocks.png"])
    assert len(whole) == len(broken)
    assert drawn(whole).width == 960


@pytest.mark.parametrize(
    ("data", "max_pixels", "message"),
    [
        (m.bomb(), MAX_PIXELS, images.TOO_MANY_PIXELS_OF_DECODER),
        (m.bomb(10000, 10000), MAX_PIXELS, "This photo has 100 megapixels; the limit is 50."),
        (
            m.fixtures()["landscape.jpg"],
            500_000,
            "This photo has 0.6144 megapixels; the limit is 0.5.",
        ),
        (
            m.fixtures()["landscape.jpg"],
            960 * 639,
            "This photo has 0.6144 megapixels; the limit is 0.61344.",
        ),
    ],
)
def test_a_picture_over_the_pixel_limit_is_refused_before_a_pixel_is_decoded(
    data, max_pixels, message
):
    with pytest.raises(images.Refused) as caught, warnings.catch_warnings(record=True) as seen:
        warnings.simplefilter("always")
        drawn(data, max_pixels)
    assert (caught.value.code, caught.value.message) == ("too_many_pixels", message)
    # The decoder's own warning about a picture near its own limit says
    # nothing the refusal did not: the limit applied is the one given.
    assert [warning.category for warning in seen] == []


def test_at_the_limit_a_picture_is_taken():
    photo = drawn(m.fixtures()["landscape.jpg"], max_pixels=960 * 640)
    assert (photo.width, photo.height) == (960, 640)


def test_the_decoder_keeps_its_own_guards():
    """The module changes nothing of the decoder that outlives a call: a
    truncated file stays an error there, and its bomb limit stays its own."""
    limit = Image.MAX_IMAGE_PIXELS
    for name in ("landscape.jpg", "blocks.png", "alpha.webp", "with_exif.png"):
        drawn(m.fixture(name))
    assert ImageFile.LOAD_TRUNCATED_IMAGES is False
    assert Image.MAX_IMAGE_PIXELS == limit == 89_478_485


# --- Orientation --------------------------------------------------------------------

A, B, C, D = (
    m.BLOCKS["top-left"],
    m.BLOCKS["top-right"],
    m.BLOCKS["bottom-left"],
    m.BLOCKS["bottom-right"],
)
# The four blocks of ``quadrants`` as they stand after each EXIF orientation,
# for a picture stored 200 wide and 100 tall: the rows of the picture as taken,
# each row left to right. Written by hand from what an orientation says —
# where the 0th row and the 0th column of the stored picture are in the
# displayed one — and not from how any library names its turns.
AS_TAKEN = {
    1: ((A, A, B, B), (C, C, D, D)),
    2: ((B, B, A, A), (D, D, C, C)),
    3: ((D, D, C, C), (B, B, A, A)),
    4: ((C, C, D, D), (A, A, B, B)),
    5: ((A, C), (A, C), (B, D), (B, D)),
    6: ((C, A), (C, A), (D, B), (D, B)),
    7: ((D, B), (D, B), (C, A), (C, A)),
    8: ((B, D), (B, D), (A, C), (A, C)),
}


@pytest.mark.parametrize("format", ["JPEG", "PNG", "WEBP"])
@pytest.mark.parametrize("orientation", range(1, 9))
def test_every_exif_orientation_is_applied_before_anything_is_made(format, orientation):
    photo = drawn(m.oriented(format, orientation))
    rows = AS_TAKEN[orientation]
    # Stored 200 by 100; taken upright (5 to 8) it is 100 by 200.
    assert (photo.width, photo.height) == ((200, 100) if orientation <= 4 else (100, 200))
    for data in (photo.proxy, photo.thumbnail):
        picture = opened(data)
        assert picture.size == (photo.width, photo.height)
        for y, row in enumerate(rows):
            for x, expected in enumerate(row):
                colour = block(
                    picture, x / len(row), y / len(rows), (x + 1) / len(row), (y + 1) / len(rows)
                )
                assert near(colour, expected, 40), (format, orientation, x, y, colour)


@pytest.mark.parametrize(
    ("name", "format"), [("rotated.jpg", "jpeg"), ("rotated.png", "png"), ("rotated.webp", "webp")]
)
def test_a_rotated_picture_comes_out_the_way_it_was_taken(name, format):
    """Stored on its side — 960 by 640, the dark square in the top-left block —
    and taken upright, 640 by 960. The top row of the stored picture is the
    right side of the photo, so the square is at the top right."""
    photo = drawn(m.fixture(name))
    assert (photo.format, photo.width, photo.height) == (format, 640, 960)
    for data in (photo.proxy, photo.thumbnail):
        picture = opened(data)
        assert picture.size == ((213, 320) if data is photo.thumbnail else (640, 960))
        # Stored [top-left, top-right / bottom-left, bottom-right] turned a
        # quarter to the right: [bottom-left, top-left / bottom-right, top-right].
        for x0, y0, expected in ((0.0, 0.0, C), (0.5, 0.0, A), (0.0, 0.5, D), (0.5, 0.5, B)):
            where = block(picture, x0 + 0.05, y0 + 0.05, x0 + 0.45, y0 + 0.45)
            assert near(where, expected, 30), (x0, y0, where)
        # The box of the dark square in normalized coordinates of the photo as
        # taken. Stored it lies at x 200..279 and y 120..199, so taken it lies
        # at x 440..519 of 640 and y 200..279 of 960: inside the top-right
        # block — the bounds a model gives for it fall where the square is.
        xs = [
            x / picture.width
            for x in range(picture.width)
            if dark(picture, x / picture.width, 0.25)
        ]
        ys = [
            y / picture.height
            for y in range(picture.height)
            if dark(picture, 0.75, y / picture.height)
        ]
        assert xs and ys
        assert 0.68 <= min(xs) <= 0.70 and 0.80 <= max(xs) <= 0.82, (min(xs), max(xs))
        assert 0.20 <= min(ys) <= 0.22 and 0.28 <= max(ys) <= 0.30, (min(ys), max(ys))
        for x, y in ((0.25, 0.25), (0.25, 0.75), (0.75, 0.75)):  # nothing dark in the other blocks
            assert not dark(picture, x, y)


def test_megapixels_are_written_to_be_read():
    assert images.megapixels(50_000_000) == "50"
    assert images.megapixels(1_500_000) == "1.5"
    assert images.megapixels(614_400) == "0.6144"


# --- What is made from a photo ------------------------------------------------------


def segments(data: bytes) -> list[int]:
    """The markers of every segment of a JPEG file, up to its picture."""
    assert data[:2] == b"\xff\xd8"
    position, found = 2, []
    while position < len(data):
        assert data[position] == 0xFF, position
        marker = data[position + 1]
        found.append(marker)
        if marker == 0xDA:  # start of scan: the picture follows to the end
            return found
        position += 2 + struct.unpack(">H", data[position + 2 : position + 4])[0]
    return found


# A JFIF header, the tables, the frame and the scan: a file with nothing else.
ONLY_A_PICTURE = {0xC0, 0xC1, 0xC2, 0xC4, 0xDB, 0xDD, 0xE0, 0xDA}


@pytest.mark.parametrize(
    "name",
    [
        "landscape.jpg",
        "with_exif.jpg",
        "with_exif.png",
        "with_exif.webp",
        "rotated.jpg",
        "rotated.png",
        "rotated.webp",
        "portrait.png",
        "wide.jpg",
        "alpha.webp",
    ],
)
def test_nothing_derived_from_a_photo_carries_what_the_file_carried(name):
    data = m.fixture(name)
    photo = drawn(data)
    for copy in (photo.proxy, photo.thumbnail):
        assert carried(copy) == [], name
        with Image.open(io.BytesIO(copy)) as picture:
            assert not dict(picture.getexif())
            # What the JPEG encoder writes of its own: the JFIF header.
            assert set(picture.info) <= {"jfif", "jfif_density", "jfif_unit", "jfif_version"}
        # No APPn segment with n > 0 — EXIF, ICC, XMP, a thumbnail — and no comment.
        assert set(segments(copy)) <= ONLY_A_PICTURE, segments(copy)


def test_the_original_keeps_what_it_carries_and_the_copy_does_not():
    data = m.fixture("with_exif.jpg")
    assert carried(data) == [m.CAMERA, m.MODEL, m.TAKEN, m.COMMENT.decode()]
    with Image.open(io.BytesIO(data)) as picture:
        exif = picture.getexif()
        assert (exif.get(0x010F), exif.get(0x9003)) == (m.CAMERA, m.TAKEN)
        assert dict(exif.get_ifd(0x8825))[2] == m.LATITUDE
        assert picture.info["comment"] == m.COMMENT
    with Image.open(io.BytesIO(drawn(data).proxy)) as copy:
        assert not dict(copy.getexif()) and "comment" not in copy.info


def test_the_copies_are_bounded_and_never_made_larger():
    wide = drawn(m.fixture("wide.jpg"))
    assert (wide.width, wide.height) == (2400, 600)
    assert opened(wide.proxy).size == (2048, 512)
    assert opened(wide.thumbnail).size == (320, 80)
    small = drawn(m.fixture("landscape.jpg"))
    assert opened(small.proxy).size == (960, 640)
    assert opened(small.thumbnail).size == (320, 213)
    tiny = drawn(m.fixture("tiny.png"))
    assert opened(tiny.proxy).size == opened(tiny.thumbnail).size == (1, 1)
    portrait = drawn(m.fixture("portrait.png"))
    assert opened(portrait.thumbnail).size == (213, 320)


@pytest.mark.parametrize("name", ["alpha.webp", "alpha.png"])
def test_what_was_transparent_lies_on_white(name):
    picture = opened(drawn(m.fixture(name)).proxy)
    assert near(block(picture, 0.02, 0.25, 0.1, 0.75), (255, 255, 255), 6)
    assert not near(block(picture, 0.9, 0.25, 0.98, 0.75), (255, 255, 255), 40)


@pytest.mark.parametrize("name", ["sixteen_bit.png", "gray.png", "cmyk.jpg"])
def test_every_colour_mode_becomes_plain_colour_of_the_same_picture(name):
    data = m.fixture(name)
    photo = drawn(data)
    copy = opened(photo.proxy)
    assert (copy.mode, copy.size) == ("RGB", (photo.width, photo.height))
    with Image.open(io.BytesIO(data)) as picture:
        reference = picture.convert("RGB")
    for x, y in ((0.1, 0.1), (0.5, 0.5), (0.9, 0.9), (0.3, 0.7)):
        seen = block(copy, x, y, x + 0.03, y + 0.03)
        assert near(seen, block(reference, x, y, x + 0.03, y + 0.03), 40), (name, x, y, seen)


@pytest.mark.parametrize(
    ("name", "format"),
    [("animated.webp", "WEBP"), ("animated.png", "PNG"), ("multi_picture.jpg", "MPO")],
)
def test_of_several_pictures_in_one_file_the_first_is_the_photo(name, format):
    data = m.fixture(name)
    with Image.open(io.BytesIO(data)) as picture:
        assert (picture.format, picture.n_frames) == (format, 2 if format == "MPO" else 3)
        frames = []
        for index in range(picture.n_frames):
            picture.seek(index)
            frames.append(block(picture.convert("RGB"), 0.2, 0.2, 0.8, 0.8))
    assert len({tuple(frame) for frame in frames}) == len(frames)  # the frames differ
    seen = block(opened(drawn(data).proxy), 0.2, 0.2, 0.8, 0.8)
    distances = [sum(abs(a - b) for a, b in zip(seen, frame, strict=True)) for frame in frames]
    assert distances.index(min(distances)) == 0, (seen, frames)


# --- What the decoder raises --------------------------------------------------------


@pytest.mark.parametrize(
    "failure",
    [
        OSError("decoder"),
        ValueError("decoder"),
        SyntaxError("decoder"),
        struct.error("decoder"),
        zlib.error("decoder"),
        NotImplementedError("decoder"),
    ],
    ids=[
        "OSError",
        "ValueError",
        "SyntaxError",
        "struct.error",
        "zlib.error",
        "NotImplementedError",
    ],
)
def test_what_the_decoder_raises_on_bytes_it_was_given_is_the_doing_of_the_file(
    monkeypatch, failure
):
    def explode(_picture):
        raise failure

    monkeypatch.setattr(ImageOps, "exif_transpose", explode)
    with pytest.raises(images.Refused) as caught:
        drawn(m.fixture("blocks.png"))
    assert (caught.value.code, caught.value.message) == ("corrupt", images.CORRUPT)


def test_the_decoders_own_bomb_guard_is_the_same_refusal(monkeypatch):
    def explode(_picture):
        raise Image.DecompressionBombError("decoder")

    monkeypatch.setattr(ImageOps, "exif_transpose", explode)
    with pytest.raises(images.Refused) as caught:
        drawn(m.fixture("blocks.png"))
    assert (caught.value.code, caught.value.message) == (
        "too_many_pixels",
        images.TOO_MANY_PIXELS_OF_DECODER,
    )


def test_running_out_of_room_is_not_blamed_on_the_file(monkeypatch):
    def explode(_picture):
        raise MemoryError("decoder")

    monkeypatch.setattr(ImageOps, "exif_transpose", explode)
    with pytest.raises(MemoryError):
        drawn(m.fixture("blocks.png"))


def test_a_refusal_names_its_reason():
    refused = images.Refused("corrupt", images.CORRUPT)
    assert (refused.code, refused.message, str(refused)) == ("corrupt", images.CORRUPT, "corrupt")


def test_the_storage_suffixes_are_the_forms_the_storage_holds():
    from travelbook.core import storage

    assert set(images.SUFFIXES.values()) <= set(storage.SUFFIX_TYPES)
