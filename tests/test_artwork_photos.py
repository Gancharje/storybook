"""The photo types made from a picture: what each file is, measured on the
file itself.

Nothing here knows a record: a picture comes in as bytes of a synthetic photo
(``tests/tools/photos.py``) and a file comes out, with what was measured of
it. Every producer is run on a real input and the output is asserted on its
own pixels -- its size, its proportion, the subject inside the frame, the
metadata it does not carry, and a hash that is the hash of its bytes.

What the tests come back to:

* a file is never the file that came in: it is re-encoded and stripped;
* a file holds the picture it was asked for and nothing else -- a panorama is
  cut from one picture, an artifact is a crop of the upload, a montage shows
  each photo whole in its own cell;
* a protected subject is never cut out: the frame moves to hold it, and when
  it cannot, nothing is cut and the whole picture is left to be contained;
* what has no producer here (a place of the wrong proportion, a detail without
  pixels of its own) is refused, never squeezed in.
"""

import dataclasses
import io
import itertools
import math

import pytest
from PIL import Image
from PIL import __version__ as PIL_VERSION

from tests.tools import photos as P
from travelbook.artwork import images, photos
from travelbook.catalog import rules

SIZE = (640, 427)
CUP = images.Region(0.40, 0.30, 0.62, 0.72, "object:cup", protected=True)


def decoded(data: bytes) -> images.Decoded:
    return images.decode(data)


def inside(box, frame) -> bool:
    return box[0] >= frame[0] and box[1] >= frame[1] and box[2] <= frame[2] and box[3] <= frame[3]


# --- V01: the photo ---------------------------------------------------------------


def test_a_photo_is_the_picture_itself_made_new_without_metadata():
    source = P.photo(size=SIZE, seed=1)
    made = photos.photo(decoded(source))

    # Not the file that came in: re-encoded, and stripped of what it carried.
    assert made.data != source and made.suffix == "jpg"
    assert images.metadata(source) == {
        "exif": {270: P.LABEL, 271: "Synthetic", 305: "tests/tools/photos.py"},
        "dpi": (72, 72),
    }
    assert images.metadata(made.data) == {}
    with Image.open(io.BytesIO(made.data)) as read:
        assert set(read.info) <= {"jfif", "jfif_density", "jfif_unit", "jfif_version"}

    # Nothing was cut and nothing was enlarged: the picture at its own size,
    # and the same picture to the eye.
    assert (made.width, made.height) == SIZE
    shown = P.opened(made.data)
    assert P.close(P.mean(shown, (40, 50, 120, 130)), P.RED, 10)
    assert P.close(P.mean(shown, (270, 140, 380, 290)), P.GREEN, 10)

    # The hash is the hash of the bytes, and what was measured is recorded.
    assert made.content_hash == P.sha256(made.data) and made.byte_size == len(made.data)
    assert made.geometry == {
        "fit": "contain",
        "crop": None,
        "focal": [0.5, 0.5],
        "subjects": [],
        "target": [rules.PAGE_LONG_SIDE, rules.PAGE_LONG_SIDE],
        "scale": 1.0,
        "below_target": True,
        "encoder": f"pillow/{PIL_VERSION}",
        "source": [640, 427],
        "color": "untagged",
    }


def test_a_photo_is_brought_down_to_its_place_and_never_above_the_page():
    picture = decoded(P.photo(size=(2400, 1600), seed=2))
    made = photos.photo(picture, (900, 600))
    assert (made.width, made.height) == (900, 600)
    assert (made.geometry["scale"], made.geometry["below_target"]) == (0.375, False)

    # A place above the page is brought down to the longest side of the type,
    # and a picture larger than that place is brought down with it.
    large = decoded(P.photo(size=(3600, 2400), seed=22))
    above = photos.photo(large, (6000, 4000))
    assert (above.width, above.height) == (rules.PAGE_LONG_SIDE, 1890)
    assert above.geometry["target"] == [rules.PAGE_LONG_SIDE, 1890]
    assert above.geometry["below_target"] is False

    # A picture smaller than its place stays at its own size: nothing is made up.
    small = photos.photo(decoded(P.photo(size=(300, 200), seed=3)), (900, 600))
    assert (small.width, small.height) == (300, 200) and small.geometry["below_target"] is True


@pytest.mark.parametrize(
    ("orientation", "turn"),
    [
        (2, Image.Transpose.FLIP_LEFT_RIGHT),
        (3, Image.Transpose.ROTATE_180),
        (4, Image.Transpose.FLIP_TOP_BOTTOM),
        (5, Image.Transpose.TRANSPOSE),
        (6, Image.Transpose.ROTATE_270),
        (7, Image.Transpose.TRANSVERSE),
        (8, Image.Transpose.ROTATE_90),
    ],
)
def test_the_picture_is_turned_the_way_its_exif_says_and_nothing_else_changes(orientation, turn):
    turned = P.photo(size=(640, 427), seed=4, orientation=orientation, fmt="PNG")
    picture = decoded(turned)
    # What the file declares, turned: the size the record of the photo names,
    # and the picture the boxes of its objects were found in.
    upright = P.picture(size=(640, 427), seed=4).transpose(turn)
    assert picture.image.size == upright.size == (picture.size.width, picture.size.height)
    assert picture.image.tobytes() == upright.tobytes()

    # The file made from it is the picture already turned, with nothing in its EXIF.
    made = photos.photo(picture, fmt="png")
    assert made.data == images.encode(upright, "png")
    assert P.opened(made.data).getexif() == {}
    assert made.geometry["source"] == [upright.width, upright.height]


@pytest.mark.parametrize("fmt", ["JPEG", "PNG", "WEBP"])
def test_whatever_a_file_carries_the_file_made_from_it_carries_nothing(fmt):
    source = P.photo(size=(120, 80), seed=5, fmt=fmt, icc=P.linear_profile())
    assert images.metadata(source)
    made = photos.photo(decoded(source))
    assert images.metadata(made.data) == {}
    assert made.geometry["color"] == "sRGB"


def test_a_picture_with_transparency_keeps_it_and_its_file_is_a_png():
    source = P.photo(size=(200, 120), seed=6, fmt="PNG", transparent=(40, 20, 160, 100))
    made = photos.photo(decoded(source))
    assert made.suffix == "png"
    shown = P.opened(made.data)
    assert shown.mode == "RGBA" and shown.getchannel("A").getextrema() == (0, 255)
    assert shown.getpixel((5, 5))[3] == 0 and shown.getpixel((100, 60))[3] == 255


def test_a_picture_in_any_mode_is_brought_to_rgb_l_or_rgba():
    # Sixteen bits of gray: the high byte is the shade.
    sixteen = io.BytesIO()
    image = Image.new("I;16", (4, 1))
    image.putdata([0, 32768, 65535, 32768])
    image.save(sixteen, "PNG")
    assert list(decoded(sixteen.getvalue()).image.get_flattened_data()) == [0, 128, 255, 128]

    # A palette with transparency keeps it.
    palette = io.BytesIO()
    P.picture(size=(60, 40), seed=7).convert("P", palette=Image.Palette.ADAPTIVE).save(
        palette, "PNG", transparency=0
    )
    shown = decoded(palette.getvalue()).image
    assert shown.mode == "RGBA" and shown.getchannel("A").getextrema() == (0, 255)

    gray = P.photo(size=(60, 40), seed=8, mode="L")
    assert decoded(gray).image.mode == "L" and decoded(gray).color == "untagged"

    cmyk = io.BytesIO()
    P.picture(size=(60, 40), seed=9).convert("CMYK").save(cmyk, "JPEG")
    assert decoded(cmyk.getvalue()).image.mode == "RGB"


def test_color_is_read_through_the_profile_a_picture_carries():
    tagged = P.photo(size=(120, 80), seed=10, fmt="PNG", icc=P.linear_profile())
    plain = P.photo(size=(120, 80), seed=10, fmt="PNG")
    picture = decoded(tagged)
    # A display with a straight curve is not meant to be shown as stored: the
    # pixels are converted, and the file made from them says sRGB.
    assert picture.color == "sRGB"
    assert picture.image.getpixel((5, 3)) != decoded(plain).image.getpixel((5, 3))
    assert decoded(plain).image.getpixel((5, 3)) == P.opened(plain).getpixel((5, 3))

    with pytest.raises(images.Refused, match="color profile that cannot be converted"):
        decoded(P.photo(size=(60, 40), seed=11, fmt="PNG", icc=b"not a profile"))


def test_what_does_not_decode_or_is_too_large_is_refused():
    picture = P.photo(size=(120, 80), seed=12)
    gif = io.BytesIO()
    Image.new("RGB", (8, 8)).save(gif, "GIF")
    cases = {
        b"not an image": "does not decode",
        b"%PDF-1.4": "does not decode",
        picture[:400]: "does not decode",
        gif.getvalue(): "not a JPEG, a PNG or a WebP picture",
    }
    for data, message in cases.items():
        with pytest.raises(images.Refused, match=message):
            decoded(data)
    # More pixels than this build reads: refused before anything is decoded.
    with pytest.raises(images.Refused, match="more pixels than this build reads"):
        images.decode(picture, max_pixels=100)


def test_whatever_the_decoder_raises_the_file_is_refused(monkeypatch):
    """There is no listed kind of damage a file may count on: anything the
    decoder raises refuses it, and the error is the refusal's cause -- the
    server running out of room excepted, which is not the file's doing."""
    real = Image.open

    def broken(*args, **kwargs):
        raise RuntimeError("an error the decoder has no name for")

    monkeypatch.setattr(Image, "open", broken)
    with pytest.raises(images.Refused, match="does not decode") as caught:
        decoded(P.photo(size=(120, 80), seed=12))
    assert type(caught.value.__cause__) is RuntimeError
    monkeypatch.setattr(Image, "open", real)

    def spent(*args, **kwargs):
        raise MemoryError()

    monkeypatch.setattr(Image, "open", spent)
    with pytest.raises(MemoryError):
        decoded(P.photo(size=(120, 80), seed=12))
    monkeypatch.setattr(Image, "open", real)


def test_an_mpo_is_read_as_the_photo_it_carries_first():
    """A JPEG with an embedded second picture (an MPO, as a phone writes one,
    and as the intake of PR-04 accepts) is the photo, not a refusal."""
    first = P.picture(size=(120, 80), seed=12, background=(150, 40, 40))
    second = P.picture(size=(120, 80), seed=13, background=(40, 40, 150))
    mpo = io.BytesIO()
    first.save(mpo, "MPO", save_all=True, append_images=[second])
    with Image.open(mpo) as said:
        assert said.format == "MPO" and getattr(said, "n_frames", 1) == 2

    picture = decoded(mpo.getvalue())
    assert picture.size == images.Size(120, 80)
    assert P.close(P.mean(picture.image), P.mean(first), 8)

    # The file made from it is the photo it carries first, made new.
    made = photos.photo(picture)
    assert made.suffix == "jpg" and made.width == 120
    assert P.close(P.mean(P.opened(made.data)), P.mean(first), 8)
    assert not P.close(P.mean(P.opened(made.data)), P.mean(second), 8)


def test_the_same_picture_and_the_same_versions_give_the_same_file(monkeypatch):
    source = P.photo(size=SIZE, seed=13)
    one, two = photos.photo(decoded(source)), photos.photo(decoded(source))
    assert one.data == two.data and one.content_hash == two.content_hash
    other = photos.photo(decoded(P.photo(size=SIZE, seed=14)))
    assert other.content_hash != one.content_hash

    # The version of the encoder is part of what a hash means, and so are its
    # settings: another quality is another file.
    assert one.geometry["encoder"] == photos.ENCODER == f"pillow/{PIL_VERSION}"
    monkeypatch.setattr(images, "JPEG_QUALITY", 60)
    again = photos.photo(decoded(source))
    assert again.content_hash != one.content_hash and again.byte_size < one.byte_size


def test_a_file_is_resampled_once_or_never(monkeypatch):
    """One resize to the target: no file is resampled twice on its way out.
    (The reduced read of a JPEG's decoder is its own decoding, before any
    resample -- and this module resamples with Pillow alone.)"""
    real = Image.Image.resize
    calls: list[tuple[int, int]] = []

    def counted(image, size, *args, **kwargs):
        calls.append(size)
        return real(image, size, *args, **kwargs)

    monkeypatch.setattr(Image.Image, "resize", counted)

    photos.photo(decoded(P.photo(size=(2400, 1600), seed=41)), (900, 600))
    assert len(calls) == 1
    calls.clear()
    photos.wide(decoded(P.photo(size=(2400, 1200), seed=42)), (1600, 400), focus=(0.5, 0.5))
    assert len(calls) == 1
    calls.clear()
    photos.inset(decoded(P.photo(size=(1500, 1000), seed=43)), CUP, (450, 300))
    assert len(calls) == 1
    calls.clear()
    # Nothing is enlarged: a frame with pixels enough for its place is not
    # resampled at all.
    photos.artifact(decoded(P.photo(size=(1500, 1000), seed=44)), CUP, (900, 900))
    assert calls == []
    photos.montage(tiles(), (1800, 600))
    assert len(calls) == 3  # one per tile, once each
    calls.clear()
    photos.photo(decoded(P.photo(size=(300, 200), seed=45)), (900, 600))
    assert calls == []


# --- V07: the panorama ------------------------------------------------------------


def test_a_panorama_is_cut_from_one_picture_to_the_asked_proportion():
    picture = decoded(P.photo(size=(1500, 1000), seed=15))
    made = photos.wide(picture, (1800, 600), focus=(0.5, 0.5), fmt="png")
    assert (made.width, made.height) == (1500, 500) and made.geometry["fit"] == "exact"
    assert made.geometry["crop"] == [0, 250, 1500, 750]
    # Every pixel is a pixel of that picture: the band that was kept, and only it.
    assert P.opened(made.data).tobytes() == picture.image.crop((0, 250, 1500, 750)).tobytes()
    assert P.close(P.mean(P.opened(made.data), (660, 110, 880, 440)), P.GREEN, 8)

    # A focal point moves the frame, as far as the picture allows: along a
    # picture wider than the proportion asked for.
    assert photos.wide(picture, (1500, 500), focus=(0.5, 0.9)).geometry["crop"] == [
        0,
        500,
        1500,
        1000,
    ]
    panorama = decoded(P.photo(size=(5000, 1000), seed=16))

    def cut(focus):
        return photos.wide(panorama, (1800, 450), focus=focus).geometry["crop"]

    assert cut((0.2, 0.5)) == [0, 0, 4000, 1000]
    assert cut((0.5, 0.5)) == [500, 0, 4500, 1000]
    assert cut((0.8, 0.5)) == [1000, 0, 5000, 1000]
    assert cut((0.95, 0.5)) == [1000, 0, 5000, 1000]


def test_a_panorama_with_no_subject_and_no_focal_point_is_not_cut():
    """Nothing says where to cut, so nothing is cut (spec/04): the whole
    picture is left, to be contained in its place on the background of the
    template -- never a blind cut from the middle."""
    picture = decoded(P.photo(size=(5000, 1000), seed=15))
    made = photos.wide(picture, (1800, 600), fmt="png")
    assert made.geometry["fit"] == "contain" and made.geometry["crop"] is None
    assert made.geometry["subjects"] == [] and "not_cut" not in made.geometry
    # The file is the whole picture, brought down to fit its place.
    assert (made.width, made.height) == (1800, 360)
    assert P.close(P.mean(P.opened(made.data)), P.mean(picture.image), 8)
    # A picture of the place's own proportion is kept whole with nothing to
    # contain: the file is the picture at the size of its place.
    even = decoded(P.photo(size=(3000, 1000), seed=17))
    plain = photos.wide(even, (1800, 600), fmt="png")
    assert plain.geometry["fit"] == "exact" and (plain.width, plain.height) == (1800, 600)
    assert (
        P.opened(plain.data).tobytes()
        == even.image.resize((1800, 600), images.RESAMPLING).tobytes()
    )


def test_a_panorama_is_never_made_of_another_picture():
    first = decoded(P.photo(size=(1500, 1000), seed=17, background=(150, 40, 40)))
    second = decoded(P.photo(size=(1500, 1000), seed=18, background=(40, 40, 150)))
    made = photos.wide(first, (1500, 500), focus=(0.5, 0.5), fmt="png")
    shown = P.opened(made.data)
    assert shown.tobytes() == first.image.crop((0, 250, 1500, 750)).tobytes()
    assert not P.close(P.mean(shown), P.mean(second.image), 40)


def test_a_panorama_that_would_lose_a_protected_subject_keeps_the_whole_picture():
    # A picture wider than the 4:1 asked for; a subject at the left edge that
    # spans more than a 4:1 frame has room for.
    picture = decoded(P.photo(size=(5000, 1000), seed=19))
    stall = images.Region(0.0, 0.2, 0.9, 0.8, "object:stall", protected=True)
    made = photos.wide(picture, (2000, 500), hold=[stall], fmt="png")
    assert made.geometry["fit"] == "contain" and made.geometry["crop"] is None
    assert made.geometry["not_cut"] == ["object:stall"]
    assert made.geometry["subjects"] == [
        {"ref": "object:stall", "protected": True, "box": [0.0, 0.2, 0.9, 0.8]}
    ]
    assert made.geometry["focal"] == [0.45, 0.5]
    # The whole picture, brought to its place: the subject is in the file.
    assert (made.width, made.height) == (2000, 400)
    assert P.close(
        P.mean(P.opened(made.data), (0, 80, 1800, 320)),
        P.mean(picture.image, (0, 200, 4500, 800)),
        8,
    )

    # One that fits is kept, at either edge and whatever the focal point: the
    # frame stays where the focal point put it and moves no further than it
    # must to hold the subject.
    size = images.Size(5000, 1000)
    right = (0.85, 0.2, 0.95, 0.8)
    left = (0.0, 0.2, 0.1, 0.8)
    cases = (
        (right, {None: [1000, 0, 5000, 1000], (0.5, 0.5): [750, 0, 4750, 1000]}),
        (right, {(0.99, 0.5): [1000, 0, 5000, 1000], (0.01, 0.5): [750, 0, 4750, 1000]}),
        (left, {None: [0, 0, 4000, 1000], (0.5, 0.5): [0, 0, 4000, 1000]}),
        (left, {(0.99, 0.5): [0, 0, 4000, 1000], (0.01, 0.5): [0, 0, 4000, 1000]}),
    )
    for box, frames in cases:
        sign = images.Region(*box, "object:sign", protected=True)
        pixels = images.pixels(sign, size)
        for focus, frame in frames.items():
            held = photos.wide(picture, (2000, 500), focus=focus, hold=[sign])
            crop = held.geometry["crop"]
            assert crop == frame and held.geometry["fit"] == "exact"
            assert inside(pixels, crop)
            assert held.geometry["subjects"] == [
                {
                    "ref": "object:sign",
                    "protected": True,
                    "box": [
                        round((pixels[0] - crop[0]) / 4000, 6),
                        0.2,
                        round((pixels[2] - crop[0]) / 4000, 6),
                        0.8,
                    ],
                }
            ]


def test_a_place_outside_what_a_type_takes_is_refused():
    picture = decoded(P.photo(size=(800, 600), seed=20))
    with pytest.raises(
        images.Refused, match=r"V07 is made from 2 to 4 times as wide as high; this place is 1"
    ):
        photos.wide(picture, (800, 800))
    with pytest.raises(images.Refused, match=r"V10 is made from 1 to 1[.]5 times"):
        photos.inset(picture, CUP, (800, 300))
    with pytest.raises(images.Refused, match=r"V06 is made from 1[.]5 to 4 times"):
        photos.montage([(picture, "asset:p01")], (800, 800))
    # A place one pixel off what the type takes is taken: widths are whole numbers.
    assert photos.place_of("V06", (1795, 1197))[1] == images.Size(1795, 1197)
    assert photos.place_of("V06", (1795, 449))[1] == images.Size(1795, 449)
    # No place given: the largest one the type takes, or the question back --
    # a type of some proportions only is never made for "a square".
    assert photos.place_of("V01", None)[1] == images.Size(2835, 2835)
    assert photos.place_of("V10", None)[1] == images.Size(2835, 2835)
    with pytest.raises(images.Refused, match="V07 is made for its place"):
        photos.wide(picture, None)


def test_a_place_below_what_print_takes_is_refused():
    """A place the rules' minimum leaves under is refused before anything is
    asked of the picture: nothing is made for a corner of a corner."""
    picture = decoded(P.photo(size=(120, 80), seed=12))
    with pytest.raises(images.Refused, match=r"prints 3[.]4 mm across"):
        photos.photo(picture, (60, 40))
    with pytest.raises(images.Refused, match="at least 25 mm"):
        photos.inset(picture, CUP, (1, 1))
    # The least that prints is taken.
    made = photos.photo(picture, (450, 300))
    assert (made.width, made.height) == (120, 80)


# --- V10: the detail --------------------------------------------------------------


def test_a_detail_is_the_frame_around_its_object():
    picture = decoded(P.photo(size=(1500, 1000), seed=21))
    made = photos.inset(picture, CUP, (900, 600), fmt="png")
    # The proportion that was asked for, to within a pixel, and nothing enlarged.
    assert (made.width, made.height) == (756, 504)
    assert abs(made.width * 600 - made.height * 900) <= 900
    assert made.geometry["crop"] == [387, 258, 1143, 762]
    assert P.opened(made.data).tobytes() == picture.image.crop((387, 258, 1143, 762)).tobytes()

    # The object is in the middle of its frame, with room around it.
    x0, y0, x1, y1 = made.geometry["subjects"][0]["box"]
    assert 0 < x0 < 0.35 and 0 < y0 < 0.35 and 0.65 < x1 < 1 and 0.65 < y1 < 1
    assert abs((x0 + x1) / 2 - 0.5) <= 0.01 and abs((y0 + y1) / 2 - 0.5) <= 0.01
    assert P.close(P.mean(P.opened(made.data), (330, 220, 420, 290)), P.GREEN, 8)
    # A detail usually has fewer pixels than its place: it is made at its own
    # size, and the file says so.
    assert (made.geometry["scale"], made.geometry["below_target"]) == (1.0, True)

    # Another protected subject makes the frame grow to hold it too; a frame
    # larger than its place is brought down to it.
    red = images.Region(0.05, 0.10, 0.22, 0.40, "object:red", protected=True)
    grown = photos.inset(picture, CUP, (900, 600), hold=[red], fmt="png")
    assert grown.geometry["fit"] == "exact" and grown.geometry["crop"] == [0, 38, 1116, 782]
    assert (grown.width, grown.height) == (900, 600) and grown.geometry["below_target"] is False
    assert [subject["ref"] for subject in grown.geometry["subjects"]] == [
        "object:cup",
        "object:red",
    ]
    for subject in grown.geometry["subjects"]:
        assert min(subject["box"]) >= 0 and max(subject["box"]) <= 1


def test_a_detail_that_cannot_hold_its_subject_keeps_the_whole_picture():
    # A subject wider than any square frame inside a 2:1 picture.
    picture = decoded(P.photo(size=(1000, 500), seed=22))
    stall = images.Region(0.0, 0.2, 0.8, 0.8, "object:stall", protected=True)
    made = photos.inset(picture, stall, (800, 800), fmt="png")
    assert made.geometry["fit"] == "contain" and made.geometry["crop"] is None
    assert made.geometry["not_cut"] == ["object:stall"]
    assert (made.width, made.height) == (800, 400)
    kept = picture.image.resize((800, 400), images.RESAMPLING)
    assert P.opened(made.data).tobytes() == kept.tobytes()


def test_a_detail_needs_pixels_of_its_own_and_is_never_enlarged():
    picture = decoded(P.photo(size=(600, 400), seed=23))
    speck = images.Region(0.30, 0.30, 0.70, 0.70, "object:speck", protected=True)
    # Under half of its place in a direction: not made -- the catalog asks for
    # "sufficient resolution", and nothing is enlarged to make believe.
    with pytest.raises(images.Refused, match="the detail has not enough pixels for its place"):
        photos.inset(picture, speck, (1200, 800))
    # Enough to be made and not enough for its place: made at its own size,
    # and the file says so.
    made = photos.inset(picture, speck, (450, 300))
    assert (made.width, made.height) == (288, 192)
    assert (made.geometry["scale"], made.geometry["below_target"]) == (1.0, True)


# --- V12: the artifact ------------------------------------------------------------


def test_an_artifact_is_a_crop_of_what_was_uploaded_and_nothing_else():
    picture = decoded(P.photo(size=(1500, 1000), seed=24))
    ticket = images.Region(0.74, 0.10, 0.94, 0.60, "object:ticket", protected=True)
    made = photos.artifact(picture, ticket, (900, 900), fmt="png")
    assert made.geometry["crop"] == [1080, 50, 1440, 650]
    assert (made.width, made.height) == (360, 600)  # the proportion of the thing itself
    assert P.opened(made.data).tobytes() == picture.image.crop((1080, 50, 1440, 650)).tobytes()
    assert made.geometry["subjects"][0]["box"] == pytest.approx(
        [1 / 12, 1 / 12, 11 / 12, 11 / 12], abs=1e-6
    )

    # No right to show it on record: said so, where a review can see it. A
    # right that is refused makes nothing.
    assert made.geometry["rights"] == "not_recorded"
    assert photos.artifact(picture, ticket, rights=True).geometry["rights"] == "recorded"
    with pytest.raises(images.Refused, match="the right to show this artifact is not given"):
        photos.artifact(picture, ticket, rights=False)

    # No object named: the picture itself is the document.
    whole = photos.artifact(picture, None, (900, 900))
    assert whole.geometry["crop"] is None and (whole.width, whole.height) == (900, 600)
    # A document is saved as a PNG, by default: lossless.
    assert whole.suffix == "png"
    assert photos.artifact(picture, ticket).suffix == "png"


# --- V06: the montage -------------------------------------------------------------


def tiles():
    return [
        (decoded(P.photo(size=(800, 533), seed=25, background=(150, 40, 40))), "asset:p01"),
        (decoded(P.photo(size=(600, 800), seed=26, background=(40, 150, 40))), "asset:p02"),
        (decoded(P.photo(size=(900, 600), seed=27, background=(40, 40, 150))), "asset:p03"),
    ]


def test_a_montage_shows_every_photo_whole_in_its_own_cell_with_a_gap_between():
    sources = tiles()
    made = photos.montage(sources, (1800, 600))
    # The place asked for, brought down to the width of the content area.
    assert (made.width, made.height) == (rules.CONTENT_LONG_SIDE, 598) and made.suffix == "png"
    shown = P.opened(made.data)
    assert shown.mode == "RGB" and images.metadata(made.data) == {}
    rows, gap, facts = made.geometry["rows"], made.geometry["gap"], made.geometry["tiles"]
    assert rows == [3] and gap == 22 and made.geometry["fit"] == "exact"
    assert [fact["ref"] for fact in facts] == ["asset:p01", "asset:p02", "asset:p03"]

    for fact, (picture, _ref) in zip(facts, sources, strict=True):
        left, top, width, height = fact["cell"]
        x, y, w, h = fact["box"]
        shown_box = (x, y, x + w, y + h)
        source_w, source_h = picture.image.size
        # The photo is inside its cell, whole: it keeps its own proportion and
        # is not enlarged beyond the limit.
        assert left <= x and x + w <= left + width and top <= y and y + h <= top + height
        assert abs(w * source_h - h * source_w) <= 2 * max(source_w, source_h)
        assert fact["scale"] <= photos.TILE_GROWTH and fact["source"] == [source_w, source_h]
        # Its color is its own: the mean of what is shown is the mean of the
        # photo (to within what resampling a texture does to it).
        assert P.close(P.mean(shown, shown_box), P.mean(picture.image), 15)

    # The cells tile the place and leave exactly the gap between them, and the
    # gap is background from top to bottom: the photos read as separate photos.
    assert facts[0]["cell"][0] == 0 and facts[-1]["cell"][0] + facts[-1]["cell"][2] == made.width
    for first, second in itertools.pairwise(facts):
        between = first["cell"][0] + first["cell"][2]
        assert second["cell"][0] - between == gap
        for y in range(0, made.height, 37):
            assert shown.getpixel((between + gap // 2, y)) == (255, 255, 255)
    # Around each photo, inside its cell, there is background too: nothing of
    # another photo is anywhere near it.
    means = []
    for fact in facts:
        x, y, w, h = fact["box"]
        means.append(P.mean(shown, (x, y, x + w, y + h)))
        left, top, width, height = fact["cell"]
        margin = min(x - left, top + height - (y + h))
        if margin > 3:
            assert P.mean(shown, (x, y - margin // 2, x + w, y - 1)) == (255, 255, 255)
    for index, mean in enumerate(means):
        for other in means[index + 1 :]:
            assert max(abs(a - b) for a, b in zip(mean, other, strict=True)) > 20


def test_a_montage_draws_one_tile_at_a_time():
    """The tiles may arrive one at a time (a generator): each is drawn onto
    the canvas and let go before the next is decoded -- a header of twelve
    keeps one photo's pixels in the worker, not twelve's."""
    sources = tiles()[:2]
    order: list[str] = []

    def arriving():
        for index, source in enumerate(sources):
            order.append(f"decode {index}")
            yield source
            order.append(f"drew {index}")

    made = photos.montage(arriving(), (1800, 600), count=2)
    assert (made.width, made.height) == (1795, 598)
    assert order == ["decode 0", "drew 0", "decode 1", "drew 1"]
    # The same tiles as one sequence give the same file.
    assert photos.montage(sources, (1800, 600), count=2).data == made.data


def test_a_montage_needs_its_place_its_range_and_its_count():
    sources = tiles()
    with pytest.raises(images.Refused, match="a montage is made for its place"):
        photos.montage(sources)
    with pytest.raises(images.Refused, match=r"V06 is made from 1[.]5 to 4 times"):
        photos.montage(sources, (800, 800))
    with pytest.raises(images.Refused, match="from 1 to 12 photos"):
        photos.montage([], (1800, 600))
    with pytest.raises(images.Refused, match="from 1 to 12 photos"):
        photos.montage(sources * 5, (1800, 600))
    # One photo is a header too. One with too few pixels for its cell is not
    # enlarged beyond the limit: it stays smaller, in the middle of its cell.
    small = decoded(P.photo(size=(60, 40), seed=28))
    made = photos.montage([(small, "asset:p09")], (600, 400))
    assert (made.width, made.height) == (600, 400)
    assert made.geometry["tiles"][0] == {
        "ref": "asset:p09",
        "cell": [0, 0, 600, 400],
        "box": [240, 160, 120, 80],
        "scale": 2.0,
        "source": [60, 40],
    }
    assert made.geometry["below_target"] is True
    # A tile brought above its own size by less than the limit is below target
    # all the same: any scale-up, by however little, is one.
    modest = decoded(P.photo(size=(300, 120), seed=29))
    grown = photos.montage([(modest, "asset:p10")], (600, 400))
    assert grown.geometry["tiles"][0]["scale"] == 2.0
    assert (grown.geometry["tiles"][0]["box"][2:]) == [600, 240]
    assert grown.geometry["below_target"] is True


def test_the_grid_is_fixed_by_the_count_and_the_proportion_and_leaves_no_cell_empty():
    cases = {
        (1, 3): (1,),
        (2, 1.5): (2,),
        (3, 1.5): (2, 1),
        (4, 1.5): (2, 2),
        (5, 1.5): (3, 2),
        (5, 3): (3, 2),
        (6, 4): (3, 3),
        (7, 4): (4, 3),
        (9, 1.5): (3, 3, 3),
        (10, 1.5): (4, 3, 3),
        (12, 1.5): (4, 4, 4),
        (12, 4): (6, 6),
    }
    for (count, aspect), rows in cases.items():
        assert photos.grid(count, aspect) == rows, (count, aspect)
    for count in range(1, 13):
        for aspect in (1.5, 2.75, 4):
            rows = photos.grid(count, aspect)
            assert sum(rows) == count and 1 <= len(rows) <= 3
            assert list(rows) == sorted(rows, reverse=True)
    for count in (0, 13, -1, 2.0):
        with pytest.raises(ValueError, match="from 1 to 12 photos"):
            photos.grid(count, 3)


# --- The frame --------------------------------------------------------------------


def test_a_frame_is_moved_to_hold_a_protected_subject_and_gives_the_cut_up_when_it_cannot():
    # A picture wider than the 4:1 asked for: the frame is four times the
    # height of it, free to move from left to right.
    size = images.Size(6000, 1000)
    stall = images.Region(0.0, 0.2, 0.1, 0.8, "object:stall", protected=True)
    sign = images.Region(0.85, 0.2, 0.95, 0.8, "object:sign", protected=True)

    # One that fits: the frame goes to it, from wherever the focal point was.
    for focus in (None, (0.9, 0.5)):
        framing = images.trim(size, 4, focus=focus, hold=[stall])
        assert (framing.mode, framing.crop) == (images.CROP, (0, 0, 4000, 1000))
        assert framing.fit == "exact" and framing.reason == ()
    # Both, too far apart for one frame at this proportion: nothing is cut.
    framing = images.trim(size, 4, hold=[stall, sign])
    assert (framing.mode, framing.crop, framing.fit) == (images.CONTAIN, None, "contain")
    assert [region.name for region in framing.reason] == ["object:stall", "object:sign"]
    assert [region.name for region in framing.kept] == ["object:stall", "object:sign"]
    assert framing.facts(size) == {
        "fit": "contain",
        "crop": None,
        "focal": [0.475, 0.5],
        "subjects": [
            {"ref": "object:stall", "protected": True, "box": [0.0, 0.2, 0.1, 0.8]},
            {"ref": "object:sign", "protected": True, "box": [0.85, 0.2, 0.95, 0.8]},
        ],
        "not_cut": ["object:stall", "object:sign"],
    }
    # A region nobody protected is cut when it does not fit, and named.
    loose = images.Region(0.85, 0.2, 0.95, 0.8, "object:sign")
    framing = images.trim(size, 4, keep=[loose])
    assert framing.crop == (1000, 0, 5000, 1000)
    assert [region.name for region in framing.cut] == ["object:sign"]
    assert framing.facts(size)["subjects"] == [
        {"ref": "object:sign", "protected": False, "box": None}
    ]
    # The proportion of the picture itself: nothing to cut.
    assert images.trim(images.Size(3000, 1000), 3).mode == images.WHOLE


def test_no_protected_subject_is_ever_cut_whatever_the_box_and_the_proportion():
    """A box at the edge of an awkward aspect, and every other: the frame
    either holds the subject or gives the cut up."""
    size = images.Size(1200, 700)
    for aspect in (1, 1.5, 2, 2.5, 3, 4, 0.75):
        for x0 in (0.0, 0.13, 0.5):
            for width in (0.05, 0.2, 0.45):
                for y0 in (0.0, 0.3, 0.6):
                    subject = images.Region(x0, y0, x0 + width, y0 + 0.3, "object:x", True)
                    for framing in (
                        images.trim(size, aspect, hold=[subject]),
                        images.detail(size, subject, aspect, hold=[subject]),
                    ):
                        if framing.mode == images.CONTAIN:
                            assert framing.crop is None and framing.cut == ()
                            continue
                        assert inside(images.pixels(subject, size), framing.crop), (
                            aspect,
                            subject,
                            framing,
                        )
                        assert framing.cut == ()


def test_a_detail_frame_gives_up_its_margin_before_its_subject():
    size = images.Size(1000, 500)
    # At the corner: the frame stays inside the picture and holds the subject.
    corner = images.Region(0.0, 0.0, 0.4, 0.6, "object:corner", protected=True)
    framing = images.detail(size, corner, 1.0)
    assert (framing.mode, framing.crop) == (images.CROP, (0, 0, 440, 440))
    assert inside(images.pixels(corner, size), framing.crop)
    # Too big for its margin: the margin goes, the subject stays.
    edge = images.Region(0.0, 0.0, 0.46, 0.92, "object:edge", protected=True)
    assert images.detail(size, edge, 1.0).crop == (0, 0, 460, 460)
    # Without a proportion the frame has the subject's own.
    assert images.detail(size, corner, None, margin=0).crop == (0, 0, 400, 300)
    # Protected subjects too far apart: the frame holds both or gives the cut up.
    far = images.Region(0.9, 0.4, 1.0, 0.9, "object:far", protected=True)
    both = images.detail(size, corner, 1.0, hold=[far])
    assert (both.mode, both.crop) == (images.CONTAIN, None)
    assert [region.name for region in both.reason] == ["object:corner", "object:far"]


def test_what_makes_no_sense_is_refused():
    with pytest.raises(ValueError, match="xmin must be smaller than xmax"):
        images.Region(0.6, 0.0, 0.4, 1.0)
    with pytest.raises(ValueError, match="from 0 to 1"):
        images.Region(-0.1, 0.0, 0.4, 1.0)
    size = images.Size(100, 100)
    for nonsense in (0, -2, math.inf, math.nan, "wide", None):
        with pytest.raises(ValueError, match="a proportion is a number above zero"):
            images.ratio(nonsense)
    with pytest.raises(ValueError, match="a focal point"):
        images.trim(size, 1, focus=(1.5, 0.5))
    with pytest.raises(ValueError, match="a margin"):
        images.detail(size, CUP, 1, margin=1.5)
    with pytest.raises(ValueError, match="a size is two whole numbers"):
        images.Size(0, 10)
    with pytest.raises(ValueError, match="no such format"):
        images.encode(Image.new("RGB", (4, 4)), "gif")
    with pytest.raises(images.Refused, match="a JPEG has no transparency"):
        images.encode(Image.new("RGBA", (4, 4)), "jpg")


# --- What the registry says of a photo type ---------------------------------------


def test_every_type_made_of_photos_has_a_frame_and_no_other_type_has():
    frames = rules.frames()
    assert {
        component_type: (frame.narrowest, frame.widest, frame.longest_side)
        for component_type, frame in frames.items()
    } == {
        "V01": (None, None, 2835),
        "V02": (None, None, 2835),
        "V06": (1.5, 4.0, 1795),
        "V07": (2.0, 4.0, 4252),
        "V10": (1.0, 1.5, 2835),
        "V12": (None, None, 2835),
    }
    # The page at 300 ppi, its content area, and two facing pages (spec/00, spec/04).
    assert rules.PRINT_PPI == 300 and rules.PAGE_MM == (180, 240) and rules.CONTENT_MM == (152, 208)
    assert rules.PAGE_LONG_SIDE == 2835 and rules.CONTENT_LONG_SIDE == 1795
    assert rules.SPREAD_LONG_SIDE == 4252
    assert rules.frame("V03") is None and rules.frame("X99") is None and rules.frame(None) is None
    assert frames["V01"].natural and not frames["V06"].natural


def test_frames_that_do_not_fit_the_rules_do_not_start(monkeypatch):
    original = rules._FRAMES

    def complaint(frames) -> str:
        monkeypatch.setattr(rules, "_FRAMES", frames)
        rules._load.cache_clear()
        rules._load_frames.cache_clear()
        with pytest.raises(ValueError) as caught:
            rules.load()
        return str(caught.value)

    one = next(frame for frame in original if frame.component_type == "V01")
    without = tuple(frame for frame in original if frame.component_type != "V01")
    assert "missing ['V01']" in complaint(without)
    assert "not made of photos ['V03']" in complaint(
        (*without, dataclasses.replace(one, component_type="V03"))
    )
    assert "both ends of its range, or neither" in complaint(
        (*without, dataclasses.replace(one, widest=2.0))
    )
    assert "not from small to large" in complaint(
        (*without, dataclasses.replace(one, narrowest=3.0, widest=2.0))
    )
    assert "twice" in complaint((*original, original[0]))

    monkeypatch.setattr(rules, "_FRAMES", original)
    rules._load.cache_clear()
    rules._load_frames.cache_clear()
    assert set(rules.frames()) == {"V01", "V02", "V06", "V07", "V10", "V12"}
