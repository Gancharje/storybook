"""What the template-owned decorations D01–D08 are and how they are placed.

Each decoration carries its id, its license line -- drawn for this project,
no third-party art --, its fixed z-order and its clip rule. A placement at
any other layer is refused, a clip outside the slot or without area is
refused, an id that is not one of the eight is refused, and no decoration
draws a text: the stamp (D05) carries decorative lettering that is lettering
of no language, so it imitates no official mark. A decoration is rendered
through the one entry point with its contract payload: style key and
template id, of which this build owns one style. Every SVG is parsed back
here and scanned: only the elements of a fixed whitelist, no script, no
foreignObject, no external reference, unique ids.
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
from travelbook.artwork.graphics import render
from travelbook.artwork.graphics.base import Graphic, Refusal, Slot

SLOT = Slot(60.0, 40.0, "topic:t1")
IDS = ("D01", "D02", "D03", "D04", "D05", "D06", "D07", "D08")


@pytest.mark.parametrize("decor_id", IDS)
def test_each_decoration_places_at_its_fixed_layer(decor_id):
    item = decor(decor_id)
    made = placement(item, SLOT, item.z_order, None)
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
    # No text anywhere: in particular the stamp (D05) carries decorative
    # lettering that is not lettering of any language, so it imitates no
    # official inscription and no fake document mark.
    for decor_id in IDS:
        made = placement(decor(decor_id), SLOT, decor(decor_id).z_order, None)
        assert made.texts == ()
        root = strict.parse(made.svg)
        assert list(root.iter("{http://www.w3.org/2000/svg}text")) == []
        assert list(root.iter("{http://www.w3.org/2000/svg}tspan")) == []


def test_the_stamp_is_decorative_lettering_and_no_document():
    made = placement(decor("D05"), SLOT, decor("D05").z_order, None)
    root = strict.parse(made.svg)
    # circles and the strokes of the inscription band only: no rect of a
    # border, no dashes of a perforated ticket edge, no machine zone, and no
    # text -- the lettering is of no language, so no document is faked.
    tags = {element.tag.split("}")[-1] for element in root.iter()}
    assert tags <= {"svg", "defs", "circle", "line"}
    lines = list(root.iter("{http://www.w3.org/2000/svg}line"))
    assert len(lines) == 36  # the band of the inscription, around the ring
    assert list(root.iter("{http://www.w3.org/2000/svg}text")) == []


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
    item = decor("D06")
    first = placement(item, SLOT, item.z_order, None)
    second = placement(item, SLOT, item.z_order, None)
    assert first.svg == second.svg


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
            elif "http" in value and key != f"{SVG_NS}xmlns" and key != "xmlns:xlink":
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
