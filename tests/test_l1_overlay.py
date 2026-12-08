"""The bbox QA overlay of L1: what is drawn over the proxy of a photo, and the
management command that writes it into the private storage of the trip.

The photos are synthetic images made here. A test checks pixels, not taste:
the line of a box is where the analysis put it -- solid for a candidate the
analysis was sure of, broken for one it was not -- the photo under it is not
changed, and a candidate without a box gets nothing. The command names a
picture by its key and never by a path.
"""

import io
import shutil
import uuid
from pathlib import Path

import pytest
from django.conf import settings
from django.core.management import CommandError, call_command
from django.test import override_settings
from PIL import Image, ImageDraw, ImageFont

from tests import handoff
from tests.l1 import MODEL, Gateway, Photos, Task, for_photo, outside, png
from travelbook.core.errors import ApiError
from travelbook.core.storage import LocalStorage
from travelbook.knowledge import l1, l1_job, overlay
from travelbook.knowledge.overlay import COLOURS, INK, MARGIN, PAPER

# The command's setup analyses photos through the handler: outside a
# transaction, as the handler demands.
pytestmark = outside

PHOTO = (118, 136, 96)
SURE = overlay.Candidate("чашка", "visible", (0.1, 0.2, 0.5, 0.8))
UNSURE = overlay.Candidate("ложка", "uncertain", (0.6, 0.1, 0.9, 0.9))


def opened(data: bytes) -> Image.Image:
    with Image.open(io.BytesIO(data)) as picture:
        picture.load()
        return picture


# --- The picture -----------------------------------------------------------------


def test_a_box_the_analysis_was_sure_of_is_a_solid_line_where_the_box_is():
    picture = opened(overlay.draw(png(), [SURE]))
    band = overlay.band_height(1)
    assert picture.size == (640, 480 + band)
    x0, y0, x1, y1 = overlay.pixels(SURE.bbox, (640, 480))
    assert (x0, y0, x1, y1) == (64, 96, 319, 383)
    # The line: at the corners, between them on every side.
    assert picture.getpixel((x0, y0 + band)) == COLOURS[0]
    assert picture.getpixel((150, y0 + band)) == COLOURS[0]
    assert picture.getpixel((x1, y1 + band)) == COLOURS[0]
    assert picture.getpixel((x1, 300 + band)) == COLOURS[0]
    assert picture.getpixel((150, y1 + band)) == COLOURS[0]
    assert picture.getpixel((x0, 300 + band)) == COLOURS[0]
    # The photo is the photo: inside the box, outside it, right above the line.
    assert picture.getpixel((200, 300 + band)) == PHOTO
    assert picture.getpixel((20, 20 + band)) == PHOTO
    assert picture.getpixel((x0, y0 - 1 + band)) == PHOTO
    # The line is ``LINE`` pixels wide; below it the photo continues.
    assert picture.getpixel((150, y0 + overlay.LINE - 1 + band)) == COLOURS[0]
    assert picture.getpixel((150, y0 + overlay.LINE + band)) == PHOTO


def test_a_box_the_analysis_was_not_sure_of_is_a_broken_line():
    picture = opened(overlay.draw(png(), [SURE, UNSURE]))
    band = overlay.band_height(2)
    x0, y0, _x1, y1 = overlay.pixels(UNSURE.bbox, (640, 480))
    dash, gap = overlay.DASH, overlay.GAP
    # The top edge: the first dash is under the square with the number, the
    # next one is there and the gap after it is the photo.
    assert picture.getpixel((x0 + overlay.TAG + 2, y0 + band)) == COLOURS[1]
    assert picture.getpixel((x0 + dash + gap + dash + 1, y0 + band)) == PHOTO
    # The bottom edge, drawn from the left corner: a dash, then a gap.
    assert picture.getpixel((x0 + 2, y1 - 2 + band)) == COLOURS[1]
    assert picture.getpixel((x0 + dash + 3, y1 - 2 + band)) == PHOTO
    # The left edge, below the square with the number: a dash, then a gap.
    assert picture.getpixel((x0, y0 + 240 + band)) == COLOURS[1]
    assert picture.getpixel((x0, y0 + 250 + band)) == PHOTO
    # The photo inside the box is not touched.
    assert picture.getpixel((480, 300 + band)) == PHOTO


def test_the_list_above_the_photo_is_written_and_keeps_a_margin():
    """A label as long as a label may be is cut where it no longer fits: the
    list never runs over the edge of the picture."""
    long = overlay.Candidate("щ" * 200, "visible", (0.0, 0.0, 0.1, 0.1))
    picture = opened(overlay.draw(png(), [SURE, UNSURE, long]))
    band = overlay.band_height(3)
    assert picture.size == (640, 480 + band)
    assert picture.crop((0, 0, 640, band)).getcolors(640 * band) != [(640 * band, PAPER)]
    for y in range(band):
        assert picture.getpixel((0, y)) == PAPER
        assert picture.getpixel((639, y)) == PAPER


def test_a_picture_larger_than_the_longest_side_is_made_smaller():
    picture = opened(overlay.draw(png(3200, 1600), [SURE]))
    band = overlay.band_height(1)
    assert picture.size == (1600, 800 + band)
    # The box is where it was on the photo, on the smaller picture.
    x0, y0, x1, y1 = overlay.pixels(SURE.bbox, (1600, 800))
    assert (x0, y0, x1, y1) == (160, 160, 799, 639)
    assert picture.getpixel((400, y0 + band)) == COLOURS[0]
    assert picture.getpixel((x1, 400 + band)) == COLOURS[0]
    near = picture.getpixel((400, 500 + band))
    assert all(abs(channel - was) <= 2 for channel, was in zip(near, PHOTO, strict=True))


def test_a_picture_that_says_how_it_is_to_be_turned_is_drawn_turned():
    """The box is relative to the picture the model was shown; an overlay that
    did not turn with it would draw the box on its side."""
    buffer = io.BytesIO()
    exif = Image.Exif()
    exif[0x0112] = 6  # the right edge of the stored picture is its top
    Image.new("RGB", (200, 100), PHOTO).save(buffer, format="JPEG", exif=exif, quality=95)
    picture = opened(overlay.draw(buffer.getvalue(), []))
    assert picture.size == (100, 200 + overlay.band_height(0))


def test_transparency_is_flattened_onto_white():
    buffer = io.BytesIO()
    sheet = Image.new("RGBA", (64, 48), (0, 0, 0, 0))
    sheet.paste((200, 0, 0, 255), (16, 12, 48, 36))
    sheet.save(buffer, format="PNG")
    band = overlay.band_height(0)
    picture = opened(overlay.draw(buffer.getvalue(), []))
    assert picture.mode == "RGB"
    assert picture.getpixel((2, 2 + band)) == (255, 255, 255)
    assert picture.getpixel((32, 24 + band)) == (200, 0, 0)


@pytest.mark.parametrize(
    ("bbox", "size", "expected"),
    [
        ((0.0, 0.0, 1.0, 1.0), (640, 480), (0, 0, 639, 479)),
        ((0.25, 0.5, 0.75, 1.0), (200, 40), (50, 20, 149, 39)),
        ((-0.2, -0.2, 1.7, 1.7), (100, 50), (0, 0, 99, 49)),
        ((0.2, 0.25, 0.2001, 0.2501), (10, 8), (2, 2, 2, 2)),
    ],
    ids=["whole", "part", "outside", "thinner-than-a-pixel"],
)
def test_the_corners_of_a_box_are_pixels_inside_the_picture(bbox, size, expected):
    assert overlay.pixels(bbox, size) == expected


def test_a_label_is_written_on_one_line():
    assert overlay.one_line("  белая\nчашка\tна столе ") == "белая чашка на столе"
    assert overlay.legend([SURE, UNSURE]) == [
        "1 чашка (visible) 0.1 0.2 0.5 0.8",
        "2 ложка (uncertain) 0.6 0.1 0.9 0.9",
    ]


def test_without_the_pinned_fonts_the_legend_says_so_instead_of_drawing_boxes(
    tmp_path, monkeypatch
):
    """The fallback of the font writes a box for every letter it cannot show:
    the labels are withheld instead, the picture says why on the first line,
    and the boxes and their numbers are drawn as with the fonts."""
    from travelbook.core import fonts as font_loader

    monkeypatch.setattr(font_loader.settings, "TRAVELBOOK_FONT_ROOT", tmp_path)
    picture = opened(overlay.draw(png(), [SURE, UNSURE]))
    band = overlay.band_height(2)
    # The note is written on the first line of the band.
    assert any(picture.getpixel((x, 12)) != PAPER for x in range(MARGIN, MARGIN + 300))
    # No label is written on the second line of the band.
    assert all(
        picture.getpixel((x, 5 + overlay.LINE_HEIGHT + 8)) == PAPER
        for x in range(MARGIN, 639 - MARGIN)
    )
    # The boxes and their numbers are drawn as with the fonts: the square of
    # the first box holds more than its own colour -- the number on it.
    x0, y0, x1, y1 = overlay.pixels(SURE.bbox, (640, 480))
    assert picture.getpixel((x0, y0 + band)) == COLOURS[0]
    square = {
        picture.getpixel((x, y))
        for y in range(y0 + band + 3, min(y1 + band, y0 + band + 20))
        for x in range(x0 + 6, min(x1, x0 + overlay.TAG))
    }
    assert square != {COLOURS[0]}


def test_the_legend_is_drawn_with_the_pinned_font_of_the_font_root(tmp_path, monkeypatch):
    """The machine does not decide which face draws the labels: the test
    builds its own font root with the pinned files copied there, and the
    label's ink is the pinned face's -- not what the default face puts in
    the place of the letters it cannot show, where a Cyrillic word is a row
    of boxes of one width. It skips where the pinned fonts are not fetched
    (the reason is named in the evidence README)."""
    from travelbook.core import fonts as font_loader

    source = Path(font_loader.settings.TRAVELBOOK_FONT_ROOT) / "lato" / "Lato-Regular.ttf"
    if not source.is_file():
        pytest.skip("the pinned fonts are not fetched here (tools/fetch_fonts.py)")
    root = tmp_path / "fonts"
    (root / "lato").mkdir(parents=True)
    shutil.copy(source, root / "lato" / "Lato-Regular.ttf")
    monkeypatch.setattr(font_loader.settings, "TRAVELBOOK_FONT_ROOT", root)

    pinned = overlay.font()
    assert pinned is not None
    fallback = ImageFont.load_default(size=overlay.FONT_SIZE)

    def ink_and_width(label, face):
        picture = Image.new("RGB", (400, 60), PAPER)
        pen = ImageDraw.Draw(picture)
        pen.text((MARGIN, 10), label, INK, face)
        ink = [(x, y) for y in range(60) for x in range(400) if picture.getpixel((x, y)) != PAPER]
        return ink, max(x for x, _ in ink) - min(x for x, _ in ink)

    label = "чашка кофе"
    pinned_ink, _ = ink_and_width(label, pinned)
    fallback_ink, fallback_width = ink_and_width(label, fallback)
    assert pinned_ink != fallback_ink
    # The pinned face draws the word in letters of different widths, while
    # the fallback puts a box of one width in the place of every letter: the
    # word's ink runs wider and narrower than a row of those boxes would.
    _, pinned_word = ink_and_width("чашка", pinned)
    _, pinned_stem = ink_and_width("iiii", pinned)
    assert abs(pinned_word - pinned_stem) > fallback_width / len(label)

    # And through the picture itself: every line of the list holds the
    # pinned ink.
    picture = opened(overlay.draw(png(), [SURE, UNSURE]))
    for line in range(2):
        assert any(
            picture.getpixel((x, 5 + line * overlay.LINE_HEIGHT + 8)) != PAPER
            for x in range(MARGIN, 639 - MARGIN)
        ), line


# --- What the command writes -----------------------------------------------------


@pytest.fixture
def photos(monkeypatch):
    """The active photos of the test, and the stand-in for the assets service."""
    book = Photos()
    book.install(monkeypatch)
    return book


def analysed(world, trip, photos, private_media) -> list[dict]:
    """Two photos of the trip, each analysed through the real job with the
    example of the fixtures: it locates the cup and not the spoon."""
    handoff.context(world, trip)
    assets = [photos.add(trip, ident, root=private_media) for ident in ("p01", "p02")]
    gateway = Gateway(
        *(for_photo(handoff.example("l1"), f"asset:{ident}") for ident in ("p01", "p02"))
    )
    for asset in assets:
        l1_job.make_handler(gateway, model_id=MODEL)(Task(trip, f"asset:{asset['id']}"))
    return assets


def overlay_command(*arguments, model=MODEL) -> tuple[str, str]:
    """``manage.py l1_overlay`` with its output and its errors."""
    out, err = io.StringIO(), io.StringIO()
    call_command("l1_overlay", *arguments, model=model, stdout=out, stderr=err)
    return out.getvalue(), err.getvalue()


def photos_of(output: str) -> list[str]:
    """The photos a run of the command says it drew, in order."""
    return [line.split(" ")[0] for line in output.splitlines() if not line.startswith("    ")]


def stored(private_media, key: str) -> Image.Image:
    with LocalStorage(private_media).open(key) as handle:
        return opened(handle.read())


def test_the_command_writes_an_overlay_per_analysed_photo_and_names_it_by_its_key(
    world, trip, photos, private_media
):
    analysed(world, trip, photos, private_media)

    out, err = overlay_command(str(trip.id))

    assert err == ""
    lines = out.splitlines()
    assert photos_of(out) == ["asset:p01", "asset:p02"]
    key = lines[0].split(" ")[1]
    assert key.startswith(f"{trip.id}/derivative/") and key.endswith(".png")
    assert stored(private_media, key).size == (640, 480 + overlay.band_height(1))
    # What the number stands for: the cup and its box -- per photo one line for
    # the picture and one for the box it has.
    assert lines[1] == "    1 чашка кофе (visible) 0.2 0.25 0.7 0.8"
    assert len(lines) == 4
    # A private file is named by its key; where it lies is not written here.
    assert str(private_media) not in out


def test_a_second_run_writes_the_same_picture_again_and_leaves_no_new_file(
    world, trip, photos, private_media
):
    """The key of an overlay is the analysis's own, not a new one per run: the
    command run twice reports the same keys and replaces its files, and the
    storage does not grow with every run of a diagnostic command."""
    analysed(world, trip, photos, private_media)

    def keys_of(output: str) -> list[str]:
        return [line.split(" ")[1] for line in output.splitlines() if not line.startswith("    ")]

    first, _ = overlay_command(str(trip.id))
    second, _ = overlay_command(str(trip.id))
    assert keys_of(second) == keys_of(first)
    assert all(key.startswith(f"{trip.id}/derivative/") for key in keys_of(first))
    # Two proxies and two overlays: the second run replaced, not added.
    files = [path for path in Path(private_media).rglob("*") if path.is_file()]
    assert len(files) == 4
    for key in keys_of(first):
        assert stored(private_media, key).size == (640, 480 + overlay.band_height(1))


def test_only_the_photos_named_are_drawn_in_the_order_they_were_named(
    world, trip, photos, private_media
):
    analysed(world, trip, photos, private_media)

    out, _ = overlay_command(
        str(trip.id), "--asset", "p02", "--asset", "asset:p01", "--asset", "p02"
    )

    assert photos_of(out) == ["asset:p02", "asset:p01"]


def test_a_photo_without_an_accepted_analysis_is_refused_by_name(
    world, trip, photos, private_media
):
    [_first, second] = analysed(world, trip, photos, private_media)
    photos.remove(trip, second)

    with pytest.raises(CommandError, match=r"asset:p02 has no accepted analysis in this trip\."):
        overlay_command(str(trip.id), "--asset", "p02")
    with pytest.raises(CommandError, match=r"'object:cup' is not the reference of a photo\."):
        overlay_command(str(trip.id), "--asset", "object:cup")
    # A photo that is not active any more is not drawn, and nothing is refused.
    assert photos_of(overlay_command(str(trip.id))[0]) == ["asset:p01"]


def test_a_trip_without_an_accepted_analysis_is_an_error(world, trip, photos, private_media):
    handoff.context(world, trip)
    photos.add(trip, "p01", root=private_media)
    with pytest.raises(CommandError, match=r"No analysis was found for a trip with this id\."):
        overlay_command(str(uuid.uuid4()))
    with pytest.raises(CommandError, match=r"No analysis was found for a trip with this id\."):
        overlay_command(str(trip.id))  # analysed: nothing yet
    with pytest.raises(CommandError, match=r"No analysis was found for a trip with this id\."):
        overlay_command("not-an-id")

    refused = handoff.example("l1")
    refused["objects"][0]["bbox_xyxy"] = [0.8, 0.2, 0.1, 0.7]  # N01
    with pytest.raises(ApiError):
        l1_job.make_handler(Gateway(refused), model_id=MODEL)(Task(trip, "asset:p01"))
    # Every attempt failed: there is nothing to draw, and that is not an error.
    assert overlay_command(str(trip.id)) == ("", "")


def test_a_photo_whose_proxy_cannot_be_read_is_reported_without_a_path(
    world, trip, photos, private_media
):
    [first, second] = analysed(world, trip, photos, private_media)
    LocalStorage(private_media).delete(second["proxy_key"])
    # The key of the first photo now lies under another trip: not this trip's file.
    first["proxy_key"] = f"{uuid.uuid4()}/proxy/{uuid.uuid4()}.png"
    out, err = io.StringIO(), io.StringIO()

    with pytest.raises(CommandError, match=r"2 of 2 photos have no overlay\."):
        call_command("l1_overlay", str(trip.id), model=MODEL, stdout=out, stderr=err)

    assert out.getvalue() == ""
    assert err.getvalue().splitlines() == [
        "asset:p01: no overlay (InvalidKey)",
        "asset:p02: no overlay (FileNotFoundError)",
    ]
    assert str(private_media) not in err.getvalue()


def test_a_proxy_that_is_not_a_picture_is_reported_as_such(world, trip, photos, private_media):
    [_first, second] = analysed(world, trip, photos, private_media)
    # The proxy of the second photo is replaced, under its key, by something else.
    Path(private_media).joinpath(*second["proxy_key"].split("/")).write_bytes(b"no picture")
    out, err = io.StringIO(), io.StringIO()

    with pytest.raises(CommandError, match=r"1 of 2 photos have no overlay\."):
        call_command("l1_overlay", str(trip.id), model=MODEL, stdout=out, stderr=err)

    assert photos_of(out.getvalue()) == ["asset:p01"]
    assert "asset:p02: no overlay (UnidentifiedImageError)" in err.getvalue()


def test_only_analyses_under_the_versions_in_force_are_drawn(
    world, trip, photos, private_media, monkeypatch
):
    analysed(world, trip, photos, private_media)
    # Another prompt is deployed: nothing of the old prompt is drawn.
    monkeypatch.setattr(l1, "PROMPT_VERSION", "f" * 64)
    assert overlay_command(str(trip.id)) == ("", "")


def test_the_model_is_the_one_configured_unless_one_is_named(world, trip, photos, private_media):
    analysed(world, trip, photos, private_media)
    assert overlay_command(str(trip.id), model=None) == ("", "")  # the setting's default
    with override_settings(RUNWARE_MODEL_L1=MODEL):
        out, _ = overlay_command(str(trip.id), model=None)
    assert len(out.splitlines()) == 4  # per photo: the key of its picture, and the cup
    with (
        override_settings(RUNWARE_MODEL_L1=" "),
        pytest.raises(CommandError, match=r"no model is configured for L1"),
    ):
        overlay_command(str(trip.id), model=None)
    # A blank id named on the command line is no model either, whatever the
    # setting says.
    with pytest.raises(CommandError, match=r"the model id of the analysis is blank"):
        overlay_command(str(trip.id), model="   ")
