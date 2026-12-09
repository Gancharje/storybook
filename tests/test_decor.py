"""What the template-owned decorations D01–D08 are and how they are placed.

Each decoration carries its id, its license line -- drawn for this project,
no third-party art --, its fixed z-order and its clip rule. A placement at
any other layer is refused, a clip outside the slot or without area is
refused, an id that is not one of the eight is refused, and no decoration
draws a text: the stamp (D05) draws its template's word and nothing without
it, and it is never dated. A decoration is rendered through the one entry
point with its contract payload: style key and template id, of which this
build owns one style. Every SVG is parsed back here and scanned: only the
elements of a fixed whitelist, no script, no foreignObject, no external
reference, unique ids.
"""

import io
import math
import re
from types import SimpleNamespace

import pytest
from PIL import Image

from tests import svg as strict
from travelbook.artwork.decor import Decor, decor, placement
from travelbook.artwork.decor.placement import STYLE_KEY
from travelbook.artwork.decor.texture import TILE_MM, grain_png_bytes
from travelbook.artwork.graphics import measure, render
from travelbook.artwork.graphics.base import Graphic, Refusal, Slot
from travelbook.artwork.graphics.svg import Document

SLOT = Slot(60.0, 40.0, "topic:t1")
IDS = ("D01", "D02", "D03", "D04", "D05", "D06", "D07", "D08")


@pytest.mark.parametrize("decor_id", IDS)
def test_each_decoration_places_at_its_fixed_layer(decor_id):
    item = decor(decor_id)
    inscription = "Прага" if decor_id == "D05" else None  # the stamp draws its word
    made = placement(item, SLOT, item.z_order, None, inscription=inscription)
    assert isinstance(made, Graphic)
    assert made.decor == decor_id
    assert made.z == item.z_order
    assert (made.width_mm, made.height_mm) == (SLOT.width_mm, SLOT.height_mm)
    assert_safe(made)


def test_z_orders_are_fixed_and_unique():
    orders = {decor(decor_id).z_order for decor_id in IDS}
    assert len(orders) == len(IDS)
    assert decor("D07").z_order < decor("D03").z_order < decor("D06").z_order


def test_every_decoration_names_its_license():
    for decor_id in IDS:
        item = decor(decor_id)
        assert isinstance(item, Decor)
        assert "TravelBook" in item.license
        assert "no third-party art" in item.license


@pytest.mark.parametrize("decor_id", ["D09", "D00", "d03", "D3", "", "frame", None, 3])
def test_an_id_that_is_not_one_of_the_eight_is_refused(decor_id):
    with pytest.raises(Refusal) as raised:
        decor(decor_id)
    assert raised.value.code == "unknown_decor"


def test_a_placement_at_another_layer_is_refused():
    item = decor("D04")
    with pytest.raises(Refusal) as raised:
        placement(item, SLOT, item.z_order + 1, None)
    assert raised.value.code == "z_order"


def test_a_clip_outside_the_slot_is_refused():
    item = decor("D01")
    with pytest.raises(Refusal) as raised:
        placement(item, SLOT, item.z_order, (SLOT.width_mm - 2.0, 0.0, 4.0, 2.0))
    assert raised.value.code == "clip"


@pytest.mark.parametrize(
    "clip",
    [(10.0, 10.0, 0.0, 10.0), (10.0, 10.0, 20.0, 0.0), (10.0, 10.0, -4.0, 10.0)],
)
def test_a_clip_without_area_is_refused(clip):
    # A clip of no area would make the decoration vanish silently.
    item = decor("D01")
    with pytest.raises(Refusal) as raised:
        placement(item, SLOT, item.z_order, clip)
    assert raised.value.code == "clip"


def test_a_clip_inside_the_slot_is_applied():
    item = decor("D01")
    made = placement(item, SLOT, item.z_order, (10.0, 10.0, 20.0, 10.0))
    assert "clip-path" in made.svg
    assert_safe(made)


def test_a_slot_rule_defaults_the_clip_to_the_slot():
    made = placement(decor("D03"), SLOT, decor("D03").z_order, None)
    assert "clip-path" in made.svg  # the frame is bounded by its slot


def test_a_decoration_draws_no_text():
    # No text anywhere, and the one case that proves the rule: the stamp
    # refuses to draw at all without its inscription, so no decoration
    # reaches a page without the template's word.
    for decor_id in IDS:
        if decor_id == "D05":
            with pytest.raises(Refusal) as raised:
                placement(decor(decor_id), SLOT, decor(decor_id).z_order, None)
            assert raised.value.code == "missing_inscription"
            continue
        made = placement(decor(decor_id), SLOT, decor(decor_id).z_order, None)
        assert made.texts == ()
        root = strict.parse(made.svg)
        assert list(root.iter("{http://www.w3.org/2000/svg}text")) == []
        assert list(root.iter("{http://www.w3.org/2000/svg}tspan")) == []


def test_the_stamp_draws_its_word_inside_one_outline():
    # The word is a real one, long enough that the side margins -- not the
    # slot's height -- limit its size.
    made = placement(decor("D05"), SLOT, decor("D05").z_order, None, inscription="Путешествие")
    root = strict.parse(made.svg)
    # the word and one outline, and nothing else: no ring, no tick band, no
    # centre dot
    tags = {element.tag.split("}")[-1] for element in root.iter()}
    assert tags <= {"svg", "defs", "polygon", "text"}
    outlines = list(root.iter("{http://www.w3.org/2000/svg}polygon"))
    assert len(outlines) == 1
    words = list(root.iter("{http://www.w3.org/2000/svg}text"))
    assert [element.text for element in words] == ["Путешествие"]  # verbatim
    # the word's every corner sits inside the outline: the polygon of the
    # vertices themselves, not their bounding box -- the tilt and the wobble
    # leave corners of a bounding box outside the hand-drawn line
    vertices = [
        tuple(float(value) for value in point.split(","))
        for point in outlines[0].attrib["points"].split()
    ]
    assert len(made.texts) == 1
    word = made.texts[0]
    corners = [
        (word.x, word.y),
        (word.x + word.width, word.y),
        (word.x + word.width, word.y + word.height),
        (word.x, word.y + word.height),
    ]

    def inside(point) -> bool:
        x, y = point
        crossings = 0
        for (x1, y1), (x2, y2) in zip(vertices, vertices[1:] + vertices[:1], strict=False):
            if (y1 > y) != (y2 > y):
                where = x1 + (y - y1) * (x2 - x1) / (y2 - y1)
                if where > x:
                    crossings += 1
        return crossings % 2 == 1

    for corner in corners:
        assert inside(corner), f"the corner {corner} of the word leaves the outline"
    # tilted: the leftmost and rightmost points of the outline are not level
    left = min(vertices)
    right = max(vertices)
    assert left[1] != right[1]
    # the word is limited by the side margins, not by the slot's height
    assert word.height < SLOT.height_mm * 0.32
    assert_safe(made)


def test_the_stamp_word_fits_the_outline_of_a_wider_slot():
    # The rule holds for any slot geometry D05 takes: the wider slot's word
    # steps down until all four corners of its box lie inside the outline's
    # worst-wobbled ellipse (the probe6 test 4 arithmetic).
    from math import cos, radians, sin

    slot = Slot(80.0, 40.0, "topic:t1")
    made = placement(decor("D05"), slot, decor("D05").z_order, None, inscription="Путешествие")
    assert_safe(made)
    word = made.texts[0]
    tilt = radians(-4.0)
    centre = (slot.width_mm * 0.5, slot.height_mm * 0.5)
    radius_x = slot.width_mm * 0.5 - 2.5
    radius_y = slot.height_mm * 0.5 - 2.0
    corners = (
        (word.x, word.y),
        (word.x + word.width, word.y),
        (word.x + word.width, word.y + word.height),
        (word.x, word.y + word.height),
    )
    for corner in corners:
        dx, dy = corner[0] - centre[0], corner[1] - centre[1]
        ex = dx * cos(tilt) + dy * sin(tilt)
        ey = dy * cos(tilt) - dx * sin(tilt)
        assert (ex / (radius_x * 0.945)) ** 2 + (ey / (radius_y * 0.945)) ** 2 <= 1.0, (
            f"the corner {corner} of the word leaves the outline"
        )


def test_the_stamp_draws_by_the_bound_without_the_fonts(monkeypatch):
    # Without the pinned fonts the stamp measures by the per-character
    # bound -- it draws, it does not crash.
    monkeypatch.setattr(measure, "_FONTS", {"regular": None, "bold": None})
    made = placement(decor("D05"), SLOT, decor("D05").z_order, None, inscription="Путешествие")
    assert_safe(made)
    assert "Путешествие" in made.contents


def test_the_stamp_without_the_fonts_refuses_a_card_too_small(monkeypatch):
    monkeypatch.setattr(measure, "_FONTS", {"regular": None, "bold": None})
    slot = Slot(20.0, 12.0, "topic:t1")
    with pytest.raises(Refusal) as raised:
        placement(decor("D05"), slot, decor("D05").z_order, None, inscription="Путешествие")
    assert raised.value.code == "does_not_fit"


def test_a_stamp_without_its_word_is_refused_through_the_entry_point():
    with pytest.raises(Refusal) as raised:
        render(decor_request("D05"), SLOT)
    assert raised.value.code == "missing_inscription"


def test_a_dated_stamp_is_refused():
    with pytest.raises(Refusal) as raised:
        placement(decor("D05"), SLOT, decor("D05").z_order, None, inscription="Прага 2026")
    assert raised.value.code == "payload"


def test_an_inscription_that_does_not_fit_is_refused():
    slot = Slot(20.0, 12.0, "topic:t1")
    with pytest.raises(Refusal) as raised:
        placement(decor("D05"), slot, decor("D05").z_order, None, inscription="ОченьДлинноеСлово")
    assert raised.value.code == "does_not_fit"


def test_the_texture_is_raster_this_package_drew():
    first, second = grain_png_bytes(), grain_png_bytes()
    assert first == second  # deterministic
    image = Image.open(io.BytesIO(first))
    assert image.format == "PNG"
    assert image.size == (96, 96)
    made = placement(decor("D07"), SLOT, decor("D07").z_order, None)
    assert "data:image/png;base64," in made.svg
    assert "http" not in made.svg.replace("http://www.w3.org/", "")  # no external reference
    assert_safe(made)
    # Tiled at the print scale, never stretched: every tile covers the same
    # millimetres of paper, whatever the slot is.
    root = strict.parse(made.svg)
    tiles = list(root.iter("{http://www.w3.org/2000/svg}image"))
    expected = math.ceil(SLOT.width_mm / TILE_MM) * math.ceil(SLOT.height_mm / TILE_MM)
    assert len(tiles) == expected
    for tile in tiles:
        # the document writes coordinates to two decimals of a millimetre
        assert float(tile.attrib["width"]) == pytest.approx(TILE_MM, abs=0.01)
        assert float(tile.attrib["height"]) == pytest.approx(TILE_MM, abs=0.01)


# -- the one entry point, with the contract payload --------------------------


def decor_request(decor_id: str, style_key: object = STYLE_KEY, template_id: object = "A01"):
    return SimpleNamespace(
        type=decor_id, payload={"style_key": style_key, "template_id": template_id}
    )


@pytest.mark.parametrize("decor_id", IDS)
def test_a_decoration_renders_through_the_entry_point_and_names_its_template(decor_id):
    if decor_id == "D05":
        # The contract gives the stamp's payload no field for its word yet
        # (ADR-0050), so a contract-valid request refuses and the type takes
        # its fallback: the page skips the stamp.
        with pytest.raises(Refusal) as raised:
            render(decor_request(decor_id), SLOT)
        assert raised.value.code == "missing_inscription"
        return
    made = render(decor_request(decor_id), SLOT)
    assert made.decor == decor_id
    assert made.template == "A01"
    assert made.z == decor(decor_id).z_order
    assert_safe(made)


def test_a_decoration_payload_that_fails_the_contract_is_refused():
    with pytest.raises(Refusal) as raised:
        render(decor_request("D05", template_id=None), SLOT)  # the id is required
    assert raised.value.code == "payload"


def test_an_unknown_style_is_refused():
    with pytest.raises(Refusal) as raised:
        render(decor_request("D03", style_key="classic"), SLOT)
    assert raised.value.code == "unknown_style"


def test_a_placement_is_deterministic():
    # A clipped placement (the frame is bounded by its slot) carries an id;
    # the same placement twice makes the same bytes.
    item = decor("D03")
    first = placement(item, SLOT, item.z_order, None)
    second = placement(item, SLOT, item.z_order, None)
    assert first.svg == second.svg
    assert 'id="d03-clip-1"' in first.svg


def test_two_frames_of_one_page_carry_their_own_prefix():
    # Two placements of the same decoration on one page: the page hands each
    # its own prefix, so the ids differ -- and each placement alone makes the
    # same bytes, every time.
    frame_a = placement(decor("D03"), SLOT, decor("D03").z_order, None, id_prefix="frame-a")
    frame_b = placement(decor("D03"), SLOT, decor("D03").z_order, None, id_prefix="frame-b")
    assert 'id="frame-a-clip-1"' in frame_a.svg
    assert 'id="frame-b-clip-1"' in frame_b.svg
    assert placement(decor("D03"), SLOT, decor("D03").z_order, None, id_prefix="frame-a") == frame_a
    assert frame_a.svg != frame_b.svg


def test_a_hostile_prefix_is_refused():
    # The prefix is written into ids, so it is a name, validated in the
    # document writer: never markup, whatever the caller hands over.
    with pytest.raises(ValueError):
        Document(10.0, 10.0, 'a" onload="x')
    with pytest.raises(ValueError):
        placement(decor("D03"), SLOT, decor("D03").z_order, None, id_prefix='a" onload="x')


# -- the safety scan, shared with the graphics tests ------------------------

SVG_NS = "{http://www.w3.org/2000/svg}"
XLINK_HREF = "{http://www.w3.org/1999/xlink}href"
ALLOWED_TAGS = frozenset(
    {
        "svg",
        "g",
        "defs",
        "clipPath",
        "rect",
        "circle",
        "ellipse",
        "line",
        "polyline",
        "polygon",
        "path",
        "text",
        "tspan",
        "image",
    }
)


def assert_safe(graphic: Graphic) -> None:
    """The drawing parses as XML and holds nothing it must not hold."""
    root = strict.parse(graphic.svg)
    assert root.tag == f"{SVG_NS}svg"
    problems: list[str] = []
    ids: list[str] = []
    for element in root.iter():
        tag = element.tag.split("}")[-1]
        if tag not in ALLOWED_TAGS:
            problems.append(f"element {tag}")
        for key, value in element.attrib.items():
            bare = key.split("}")[-1]
            if bare.startswith("on"):
                problems.append(f"event attribute {key}")
            if bare == "href":
                if key != XLINK_HREF or tag != "image" or not value.startswith("data:image/"):
                    problems.append(f"reference {key}={value[:40]}")
            elif "http" in value:
                # namespace declarations are dropped by the strict reader, so
                # any http value left is an external reference
                problems.append(f"external value in {key}: {value[:40]}")
            if bare == "id":
                ids.append(value)
    duplicates = {value for value in ids if ids.count(value) > 1}
    assert not duplicates, f"ids are not unique: {duplicates}"
    for named in re.findall(r"url\(#([^)]+)\)", graphic.svg):
        assert named in ids, f"a clip refers to the unknown id {named}"
    for forbidden in ("<script", "foreignObject", "javascript:"):
        assert forbidden not in graphic.svg
    assert not problems, "; ".join(problems)
