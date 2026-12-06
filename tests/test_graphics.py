"""What a request of I01–I09 or V11 draws, and what it refuses to.

For every family a schema-valid request renders an SVG that parses back,
carries only the texts and numbers of the request, and is safe by
construction: no script, no foreignObject, no external reference, no event
attribute, unique ids. Every invariant of the contract is refused with its
own code: units that cannot be compared, a missing unit or period, an unknown
icon, a favorite that is nobody's explicit preference, a callout anchored to
another subject, too many process steps, a route that is not confirmed, and
a palette named without its pixels. Nothing is inferred: a description that
says "about three hundred kilometres" draws no number, and the same request
and slot draw the same bytes twice.
"""

import io
import re
import struct
import xml.etree.ElementTree as ET
import zlib
from types import SimpleNamespace

import pytest
from PIL import Image

from tests.test_decor import SLOT, assert_safe
from travelbook.artwork.graphics import Refusal, Slot, render
from travelbook.artwork.graphics.base import Graphic
from travelbook.artwork.graphics.icons import ICONS
from travelbook.artwork.graphics.quantity import text as quantity_text


def req(component_type: str, payload: dict, *, producer: str = "L3", subject: str = "claim:c1"):
    """A request as the renderers read it: type, payload, producer, subject."""
    return SimpleNamespace(
        type=component_type, payload=payload, producer=producer, subject_ref=subject
    )


# -- valid requests, one per family -----------------------------------------

# (payload, the texts that must be drawn, how the request is made). Wrapped
# lines are what the drawing holds, so a long label is expected in its pieces.
CASES = {
    "I01": (
        {
            "claim_ref": "claim:c1",
            "label": "Впечатление: тепло",
            "numeric_value": None,
            "scale_min": None,
            "scale_max": None,
            "unit": None,
        },
        ("Впечатление:", "тепло"),
        {},
    ),
    "I02": (
        {"claim_ref": "claim:c1", "icon_key": "sun", "label": "Солнечно"},
        ("Солнечно",),
        {},
    ),
    "I03": (
        {"claim_ref": "claim:c1", "label": "Любимое место!"},
        ("Любимое место!",),
        {},
    ),
    "I04": (
        {"claim_ref": "claim:c2", "value": 412.5, "unit": "km", "label": "Дорога"},
        ("Дорога", "412.5 km"),
        {},
    ),
    "I05": (
        {"subject_ref": "asset:a1", "claim_ref": "claim:c3", "text": "Здесь был наш костёр"},
        ("Здесь был", "наш костёр"),
        {"subject": "asset:a1"},
    ),
    "I07": (
        {
            "unit": "km",
            "period": "Дни 1–7",
            "items": [
                {"label": "Пешком", "value": 42, "claim_ref": "claim:c4a"},
                {"label": "Машиной", "value": 210, "claim_ref": "claim:c4b"},
                {"label": "Поездом", "value": 160, "claim_ref": "claim:c4c"},
            ],
        },
        ("Дни 1–7", "km", "Пешком", "42", "Машиной", "210", "Поездом", "160"),
        {},
    ),
    "I08": (
        {
            "steps": [
                {"label": "Собрали рюкзак", "claim_ref": "claim:s1"},
                {"label": "Пришли к реке", "claim_ref": "claim:s2"},
                {"label": "Поставили палатку", "claim_ref": "claim:s3"},
            ],
        },
        ("1", "Собрали", "рюкзак"),
        {"producer": "L4"},
    ),
    "I09": (
        {
            "basis": "Цена за ночь",
            "unit": "EUR",
            "items": [
                {"label": "Хостел", "value": 18, "claim_ref": "claim:c5a"},
                {"label": "Гестхаус", "value": 34, "claim_ref": "claim:c5b"},
            ],
        },
        ("Цена за ночь", "EUR", "Хостел", "18", "Гестхаус", "34"),
        {},
    ),
    "V11": (
        {
            "nodes": [
                {"id": "n1", "label": "Прага", "source_refs": ["claim:n1"]},
                {"id": "n2", "label": "Вена", "source_refs": ["claim:n2"]},
                {"id": "n3", "label": "Будапешт", "source_refs": ["claim:n3"]},
            ],
            "edges": [
                {"a": "n1", "b": "n2", "relation": "поезд", "source_refs": ["claim:e1"]},
                {"a": "n2", "b": "n3", "relation": "автобус", "source_refs": ["claim:e2"]},
            ],
            "schematic": True,
        },
        ("Прага", "Вена", "Будапешт", "поезд", "автобус"),
        {},
    ),
}


@pytest.mark.parametrize("component_type", sorted(CASES))
def test_a_valid_request_renders_only_what_it_was_given(component_type):
    payload, expected_texts, kwargs = CASES[component_type]
    slot = SLOT if component_type != "I05" else Slot(60.0, 30.0, "asset:a1")
    made = render(req(component_type, payload, **kwargs), slot)
    assert isinstance(made, Graphic)
    assert (made.width_mm, made.height_mm) == (slot.width_mm, slot.height_mm)
    assert_safe(made)
    for text in expected_texts:
        assert text in made.texts, f"{text!r} is not drawn: {made.texts}"


@pytest.mark.parametrize("component_type", sorted(CASES))
def test_two_renders_are_byte_identical(component_type):
    payload, _expected, kwargs = CASES[component_type]
    slot = SLOT if component_type != "I05" else Slot(60.0, 30.0, "asset:a1")
    first = render(req(component_type, payload, **kwargs), slot)
    second = render(req(component_type, payload, **kwargs), slot)
    assert first.svg == second.svg


def test_the_rating_draws_the_exact_scale_not_a_conversion():
    payload = {
        "claim_ref": "claim:c1",
        "label": "Дорога",
        "numeric_value": 8,
        "scale_min": 1,
        "scale_max": 10,
        "unit": "из 10",
    }
    made = render(req("I01", payload), SLOT)
    assert made.texts == ("Дорога", "8 из 10", "1", "10")
    assert "8/10" not in made.svg and "of 10" not in made.svg


def test_the_qualitative_rating_draws_no_number_at_all():
    payload = {
        "claim_ref": "claim:c1",
        "label": "Впечатление: тепло",
        "numeric_value": None,
        "scale_min": None,
        "scale_max": None,
        "unit": None,
    }
    made = render(req("I01", payload), SLOT)
    assert not any(char.isdigit() for text in made.texts for char in text)
    assert not any(char.isdigit() for text in _text_nodes(made) for char in text)


def test_a_number_is_written_exactly():
    payload = {"claim_ref": "claim:c2", "value": 412.5, "unit": "km", "label": "Дорога"}
    made = render(req("I04", payload), SLOT)
    assert "412.5 km" in made.texts
    whole = render(req("I04", {**payload, "value": 7}), SLOT)
    assert "7 km" in whole.texts


def test_the_callout_is_anchored_to_the_subject_of_its_slot():
    payload = {"subject_ref": "asset:a1", "claim_ref": "claim:c3", "text": "Костёр"}
    slot = Slot(50.0, 30.0, "asset:a1")
    made = render(req("I05", payload, subject="asset:a1"), slot)
    assert_safe(made)
    assert "Костёр" in made.texts
    for value in _numbers_of_first_path(made):  # the leader stays inside the slot
        assert 0 <= value <= 50


def test_the_chart_draws_every_value_of_its_period():
    payload = CASES["I07"][0]
    made = render(req("I07", payload), SLOT)
    assert made.texts == CASES["I07"][1]
    assert made.sources == ("claim:c4a", "claim:c4b", "claim:c4c")


def test_the_process_numbers_its_confirmed_steps():
    made = render(req("I08", CASES["I08"][0], producer="L4"), SLOT)
    assert "1" in made.texts and "2" in made.texts and "3" in made.texts
    assert "Собрали" in made.texts and "рюкзак" in made.texts
    assert made.sources == ("claim:s1", "claim:s2", "claim:s3")


def test_the_comparison_is_a_table_of_what_was_given():
    made = render(req("I09", CASES["I09"][0]), SLOT)
    assert made.texts == CASES["I09"][1]
    assert made.sources == ("claim:c5a", "claim:c5b")


def test_a_qualitative_comparison_is_allowed_and_labeled():
    payload = {
        "basis": "Нужна ли виза",
        "unit": None,
        "items": [
            {"label": "Грузия", "value": "no", "claim_ref": "claim:c6a"},
            {"label": "Япония", "value": "yes", "claim_ref": "claim:c6b"},
        ],
    }
    made = render(req("I09", payload), SLOT)
    assert "Нужна ли виза" in made.texts and "Грузия" in made.texts
    assert not any(char.isdigit() for text in made.texts for char in text)


def test_a_boolean_comparison_cell_is_refused():
    # The contract allows a boolean in a cell of I09 and no wording of this
    # build draws one (a contract gap, recorded in docs/decisions.md): the
    # renderer refuses rather than write English words onto the page.
    payload = {
        "basis": "Нужна ли виза",
        "unit": None,
        "items": [
            {"label": "Грузия", "value": True, "claim_ref": "claim:c6a"},
            {"label": "Япония", "value": False, "claim_ref": "claim:c6b"},
        ],
    }
    with pytest.raises(Refusal) as raised:
        render(req("I09", payload), SLOT)
    assert raised.value.code == "payload"


# -- what is written, exactly and cleanly -------------------------------------


def test_a_number_is_written_without_an_exponent():
    assert quantity_text(1e-05) == "0.00001"
    assert quantity_text(1e16) == "10000000000000000"
    assert quantity_text(1.5e-07) == "0.00000015"
    assert quantity_text(-0.5) == "-0.5"
    assert quantity_text(412.5) == "412.5"
    for value in (1e-05, 1e16, 412.5, 0.1, 7):
        assert float(quantity_text(value)) == value


def test_a_character_no_xml_text_node_carries_is_refused():
    # A C0 control other than tab, newline and carriage return, a lone
    # surrogate, U+FFFE: refused, so the document always parses.
    for broken in ("a\x0bb", "a\x00b", "a\x01b", "a\ud800b", "a\ufffeb"):
        payload = {"claim_ref": "claim:c1", "icon_key": "sun", "label": f"До{broken}рога"}
        with pytest.raises(Refusal) as raised:
            render(req("I02", payload), SLOT)
        assert raised.value.code == "payload"


def test_the_line_breaks_of_a_label_stay_allowed():
    payload = {"claim_ref": "claim:c1", "icon_key": "sun", "label": "Доро\nга"}
    made = render(req("I02", payload), SLOT)
    assert_safe(made)
    assert "Доро" in made.texts and "га" in made.texts


def test_an_image_is_embedded_as_a_png_of_this_package_only():
    from travelbook.artwork.graphics.svg import Document

    doc = Document(10.0, 10.0)
    with pytest.raises(ValueError):
        doc.image_png(0, 0, 10.0, 10.0, "data:image/svg+xml;base64,PHN2Zy8+")


def test_the_map_draws_the_confirmed_nodes_and_their_relations():
    made = render(req("V11", CASES["V11"][0]), SLOT)
    assert made.texts == CASES["V11"][1]
    assert made.sources == ("claim:n1", "claim:n2", "claim:n3", "claim:e1", "claim:e2")
    assert_safe(made)


def test_every_icon_of_the_vocabulary_renders():
    slot = Slot(30.0, 30.0)
    for name in ICONS:
        made = render(
            req("I02", {"claim_ref": "claim:c1", "icon_key": name, "label": name}),
            slot,
        )
        assert_safe(made)


def test_the_palette_is_measured_from_the_pixels():
    sources = {"asset:a1": _png_bytes()}
    made = render(
        req("I06", {"asset_ids": ["asset:a1"], "count": 4}, producer="L1"),
        Slot(60.0, 20.0),
        sources=sources,
    )
    assert_safe(made)
    assert made.sources == ("asset:a1",)
    assert made.texts == ()  # a palette draws colors, never names them
    assert 'fill="#' in made.svg


def test_the_palette_of_the_same_image_is_the_same_twice():
    slot = Slot(60.0, 20.0)
    sources = {"asset:a1": _png_bytes(), "asset:a2": _png_bytes((30, 90, 160))}
    payload = {"asset_ids": ["asset:a1", "asset:a2"], "count": 6}
    request = req("I06", payload, producer="L1")
    first = render(request, slot, sources=sources)
    second = render(request, slot, sources=sources)
    assert first.svg == second.svg
    swatches = [line for line in first.svg.splitlines() if 'fill="#' in line]
    assert len(swatches) >= 3


def test_a_palette_with_bytes_for_only_some_of_its_assets_is_refused():
    # All of the named assets, or nothing: a palette of the subset would
    # quietly show colors the request never asked for.
    payload = {"asset_ids": ["asset:a1", "asset:a2"], "count": 4}
    sources = {"asset:a1": _png_bytes()}  # asset:a2 is named and not given
    with pytest.raises(Refusal) as raised:
        render(req("I06", payload, producer="L1"), Slot(60.0, 20.0), sources=sources)
    assert raised.value.code == "missing_sources"
    assert "asset:a2" in raised.value.message


def test_a_source_that_declares_more_pixels_than_this_build_decodes_is_refused():
    # A well-formed PNG whose header alone declares more pixels than the
    # decompression limit of Pillow; the bytes stay tiny.
    with pytest.raises(Refusal) as raised:
        render(
            req("I06", {"asset_ids": ["asset:a1"], "count": 3}, producer="L1"),
            Slot(60.0, 20.0),
            sources={"asset:a1": _oversized_header()},
        )
    assert raised.value.code == "unreadable_source"


# -- refusals, one per invariant ---------------------------------------------


def test_units_that_cannot_be_compared_are_refused():
    payload = {
        "basis": "Расстояние",
        "unit": "km",
        "items": [
            {"label": "Туда", "value": 120, "claim_ref": "claim:c7a", "unit": "km"},
            {"label": "Обратно", "value": 75, "claim_ref": "claim:c7b", "unit": "mi"},
        ],
    }
    with pytest.raises(Refusal) as raised:
        render(req("I09", payload), SLOT)
    assert raised.value.code == "incomparable_units"


def test_a_chart_with_another_units_axis_is_refused():
    payload = {
        "unit": "km",
        "period": "Дни 1–7",
        "items": [
            {"label": "Пешком", "value": 4, "claim_ref": "claim:c4a"},
            {"label": "Мили", "value": 3, "claim_ref": "claim:c4b", "unit": "mi"},
        ],
    }
    with pytest.raises(Refusal) as raised:
        render(req("I07", payload), SLOT)
    assert raised.value.code == "incomparable_units"


def test_numbers_without_a_shared_unit_are_refused():
    payload = {
        "basis": "Расстояние",
        "unit": None,
        "items": [
            {"label": "Туда", "value": 120, "claim_ref": "claim:c7a"},
            {"label": "Обратно", "value": 75, "claim_ref": "claim:c7b"},
        ],
    }
    with pytest.raises(Refusal) as raised:
        render(req("I09", payload), SLOT)
    assert raised.value.code == "missing_unit"


def test_a_number_without_a_unit_is_refused():
    payload = {"claim_ref": "claim:c2", "value": 5, "unit": "", "label": "Дни"}
    with pytest.raises(Refusal) as raised:
        render(req("I04", payload), SLOT)
    assert raised.value.code == "missing_unit"


def test_a_rating_value_without_a_unit_is_refused():
    payload = {
        "claim_ref": "claim:c1",
        "label": "Дорога",
        "numeric_value": 8,
        "scale_min": 1,
        "scale_max": 10,
        "unit": None,
    }
    with pytest.raises(Refusal) as raised:
        render(req("I01", payload), SLOT)
    assert raised.value.code == "missing_unit"


def test_a_chart_without_its_period_is_refused():
    payload = {**CASES["I07"][0], "period": ""}
    with pytest.raises(Refusal) as raised:
        render(req("I07", payload), SLOT)
    assert raised.value.code == "missing_period"


def test_an_unknown_icon_is_refused():
    payload = {"claim_ref": "claim:c1", "icon_key": "dragon", "label": "Дракон"}
    with pytest.raises(Refusal) as raised:
        render(req("I02", payload), SLOT)
    assert raised.value.code == "unknown_icon"


def test_a_favorite_that_is_not_an_explicit_preference_is_refused():
    payload = {"claim_ref": "claim:c1", "label": "Любимое место!"}
    with pytest.raises(Refusal) as raised:
        render(req("I03", payload, producer="L1"), SLOT)  # inferred from a photo choice
    assert raised.value.code == "not_explicit_preference"


def test_a_favorite_is_refused_for_every_producer_but_l3():
    # One rule in both places: the renderer demands a request of L3 (an
    # explicit preference exists only after the person chose), the same rule
    # the availability of ``artwork`` applies before the drawing.
    payload = {"claim_ref": "claim:c1", "label": "Любимое место!"}
    for producer in ("L1", "L2", "L4", "L5", "host"):
        with pytest.raises(Refusal) as raised:
            render(req("I03", payload, producer=producer), SLOT)
        assert raised.value.code == "not_explicit_preference"


def test_a_callout_anchored_to_another_subject_is_refused():
    payload = CASES["I05"][0]
    slot = Slot(50.0, 30.0, "asset:a2")  # the slot belongs to another subject
    with pytest.raises(Refusal) as raised:
        render(req("I05", payload, subject="asset:a1"), slot)
    assert raised.value.code == "anchor_subject"


def test_a_callout_whose_request_disagrees_is_refused():
    slot = Slot(50.0, 30.0, "asset:a1")
    with pytest.raises(Refusal) as raised:
        render(req("I05", CASES["I05"][0], subject="asset:a9"), slot)
    assert raised.value.code == "anchor_subject"


def test_more_process_steps_than_the_maximum_are_refused():
    payload = {
        "steps": [
            {"label": f"Шаг {index}", "claim_ref": f"claim:s{index}"} for index in range(1, 8)
        ],
    }
    with pytest.raises(Refusal) as raised:
        render(req("I08", payload), SLOT)
    assert raised.value.code == "too_many_steps"


def test_an_edge_to_a_node_the_request_does_not_carry_is_refused():
    payload = {
        **CASES["V11"][0],
        "edges": [{"a": "n1", "b": "nowhere", "relation": "поезд", "source_refs": ["claim:e1"]}],
    }
    with pytest.raises(Refusal) as raised:
        render(req("V11", payload), SLOT)
    assert raised.value.code == "no_route"


def test_a_map_that_does_not_declare_itself_schematic_is_refused():
    with pytest.raises(Refusal) as raised:
        render(req("V11", {**CASES["V11"][0], "schematic": False}), SLOT)
    assert raised.value.code == "not_schematic"


def test_a_palette_without_its_pixels_is_refused():
    payload = {"asset_ids": ["asset:a1"], "count": 4}
    with pytest.raises(Refusal) as raised:
        render(req("I06", payload, producer="L1"), Slot(60.0, 20.0))
    assert raised.value.code == "missing_sources"


def test_a_decoration_id_that_is_not_one_of_the_eight_is_refused():
    from travelbook.artwork.decor import decor, placement

    with pytest.raises(Refusal) as raised:
        decor("D09")
    assert raised.value.code == "unknown_decor"
    with pytest.raises(Refusal) as raised:
        placement("D99", SLOT, 10, None)
    assert raised.value.code == "unknown_decor"


def test_a_payload_that_does_not_hold_the_contract_is_refused():
    payload = {"claim_ref": "claim:c2", "value": 5, "unit": "km"}  # the label is missing
    with pytest.raises(Refusal) as raised:
        render(req("I04", payload), SLOT)
    assert raised.value.code == "payload"


def test_a_type_no_renderer_draws_is_refused():
    with pytest.raises(Refusal) as raised:
        render(req("T07", {}), SLOT)
    assert raised.value.code == "unknown_type"


# -- no inference ------------------------------------------------------------


def test_no_number_is_inferred_from_a_description():
    payload = {
        "claim_ref": "claim:c1",
        "label": "about three hundred kilometres",
        "numeric_value": None,
        "scale_min": None,
        "scale_max": None,
        "unit": None,
    }
    made = render(req("I01", payload), SLOT)
    for text in (*made.texts, *_text_nodes(made)):
        assert not any(char.isdigit() for char in text)


def test_a_label_is_drawn_verbatim_not_read():
    # markup, quotes and a number-like phrase pass through as text only
    payload = {
        "claim_ref": "claim:c1",
        "icon_key": "cloud",
        "label": '<b>& "300 km"</b> onclick=',
    }
    made = render(req("I02", payload), SLOT)
    assert_safe(made)
    assert '<b>& "300 km"</b> onclick=' in " ".join(made.texts)
    assert "<b>" not in made.svg.replace("&lt;b&gt;", "")


# -- helpers -----------------------------------------------------------------


def _png_bytes(color=(200, 60, 30)) -> bytes:
    image = Image.new("RGB", (24, 24), color)
    for x in range(8):
        image.putpixel((x, 0), (30, 120, 90))
    buffer = io.BytesIO()
    image.save(buffer, format="PNG")
    return buffer.getvalue()


def _oversized_header() -> bytes:
    """A well-formed PNG whose header declares more pixels than this build
    decodes (Pillow's decompression limit); the bytes stay tiny."""

    def chunk(kind: bytes, data: bytes) -> bytes:
        return (
            struct.pack(">I", len(data))
            + kind
            + data
            + struct.pack(">I", zlib.crc32(kind + data) & 0xFFFFFFFF)
        )

    ihdr = struct.pack(">IIBBBBB", 22000, 20000, 8, 2, 0, 0, 0)
    idat = zlib.compress(b"\x00" + b"\x00" * (22000 * 3))
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr) + chunk(b"IDAT", idat) + chunk(b"IEND", b"")


def _text_nodes(graphic: Graphic) -> list[str]:
    root = ET.fromstring(graphic.svg.encode("utf-8"))
    return [element.text or "" for element in root.iter("{http://www.w3.org/2000/svg}text")]


def _numbers_of_first_path(graphic: Graphic) -> list[float]:
    match = re.search(r'<path[^>]*d="([^"]+)"', graphic.svg)
    assert match, "the callout draws a leader path"
    return [abs(float(value)) for value in re.findall(r"-?\d+\.?\d*", match.group(1))]
